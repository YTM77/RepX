# server.py
# The RepX backend, built with FastAPI. The web pages (in the "web" folder) only talk to
# this server, the server uses our coaching modules, and the modules use the database:
# web pages -> API -> coaching modules -> database (a layered, client-server design).
# Run "python server.py" and open http://localhost:8000 in the browser.
# For the AI chat coach, set GEMINI_API_KEY first (see chatbot.py).

import os
import subprocess
import sys

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from chatbot import check_gemini, reply
from coach import next_target, overload
from database import (DB_FILE, connect, count_workouts, create_account, get_athlete, get_history, get_log,
                      get_messages, get_plan, get_sets, get_workout_sets, login, save_message, save_plan, save_set,
                      start_workout, update_log)
from onboarding import check_profile, safety_check
from planner import make_plan
from progress import summary
from wearables import adjust_session, fake_watch_days, sync_watch, todays_readiness, weekly_insight
from workout import TRACKED

# Setup
FOLDER = os.path.dirname(os.path.abspath(__file__))
app = FastAPI(title="RepX API")
db = connect(os.path.join(FOLDER, DB_FILE))
today_sessions = {}


# Request shapes
class SignUp(BaseModel):
    name: str
    email: str
    password: str
    age: int
    sport: str
    position: str = ""
    season: str = "off-season"
    days_per_week: int = 3
    equipment: list = []
    injuries: list = []
    weak_points: list = []
    safety_answers: list = []


class LogIn(BaseModel):
    email: str
    password: str


class SetResult(BaseModel):
    exercise: str
    reps: int = 0
    half_reps: int = 0
    hold_seconds: float = 0
    form_score: int | None = None
    tip: str = ""
    weight_kg: float = 0
    overload: str = ""


class Message(BaseModel):
    text: str


# Helpers
def find_athlete(athlete_id):
    athlete = get_athlete(db, athlete_id)
    if athlete is None:
        raise HTTPException(404, "Athlete not found")
    return athlete


def todays_day(athlete_id):
    plan = get_plan(db, athlete_id)
    day_name, session = plan[count_workouts(db, athlete_id) % len(plan)]
    score, advice = todays_readiness(db, athlete_id)
    return day_name, adjust_session(session, score), score, advice


# Accounts
@app.post("/api/signup")
def sign_up(form: SignUp):
    athlete = form.model_dump()
    problems = check_profile(athlete)
    if len(form.password) < 6:
        problems.append("Password must be at least 6 characters")
    if problems:
        raise HTTPException(400, " | ".join(problems))
    cleared, safety_message = safety_check(form.safety_answers)
    if not cleared:
        athlete["season"] = "in-season"
    athlete_id = create_account(db, athlete, form.email, form.password)
    if athlete_id is None:
        raise HTTPException(400, "This email already has an account")
    plan = make_plan(athlete["sport"], athlete["days_per_week"], athlete["equipment"],
                     athlete["injuries"], athlete["weak_points"], athlete["season"])
    save_plan(db, athlete_id, plan)
    return {"athlete_id": athlete_id, "safety_message": safety_message}


@app.post("/api/login")
def log_in(form: LogIn):
    athlete_id = login(db, form.email, form.password)
    if athlete_id is None:
        raise HTTPException(401, "Wrong email or password")
    return {"athlete_id": athlete_id}


@app.get("/api/athletes/{athlete_id}")
def profile(athlete_id: int):
    return find_athlete(athlete_id)


# Plan and today
@app.get("/api/athletes/{athlete_id}/plan")
def weekly_plan(athlete_id: int):
    find_athlete(athlete_id)
    return [{"day": day, "exercises": [{"name": n, "dose": d} for n, d in items]}
            for day, items in get_plan(db, athlete_id)]


@app.get("/api/athletes/{athlete_id}/today")
def today(athlete_id: int):
    find_athlete(athlete_id)
    day_name, session, score, advice = todays_day(athlete_id)
    today_sessions[athlete_id] = [name for name, dose in session]
    return {"day": day_name, "readiness": score, "advice": advice,
            "exercises": [{"name": n, "dose": d, "camera": n in TRACKED} for n, d in session]}


# Smartwatch
@app.post("/api/athletes/{athlete_id}/watch/sync")
def sync(athlete_id: int):
    find_athlete(athlete_id)
    days = sync_watch(db, athlete_id, fake_watch_days(seed=athlete_id))
    score, advice = todays_readiness(db, athlete_id)
    return {"days_synced": days, "readiness": score, "advice": advice}


# Workouts
@app.post("/api/athletes/{athlete_id}/workouts")
def new_workout(athlete_id: int):
    find_athlete(athlete_id)
    day_name, session, score, advice = todays_day(athlete_id)
    return {"workout_id": start_workout(db, athlete_id, day_name, score), "day": day_name}


@app.post("/api/workouts/{workout_id}/camera")
def open_camera(workout_id: int, weight: float = 0):
    subprocess.Popen([sys.executable, "main.py", "--workout", str(workout_id), "--weight", str(weight)], cwd=FOLDER)
    return {"started": True}


@app.post("/api/workouts/{workout_id}/sets")
def add_set(workout_id: int, result: SetResult):
    exercise_set = result.model_dump()
    if not exercise_set["overload"]:
        exercise_set["overload"] = overload(result.exercise, result.reps, result.form_score, result.weight_kg)
    save_set(db, workout_id, **exercise_set)
    return {"saved": True, "next_target": next_target(exercise_set), "overload": exercise_set["overload"]}


@app.get("/api/workouts/{workout_id}/log")
def workout_log(workout_id: int):
    return get_log(db, workout_id)


@app.post("/api/workouts/{workout_id}/finish")
def finish_workout(workout_id: int):
    update_log(db, workout_id, finished=True)
    return {"finished": True}


@app.get("/api/workouts/{workout_id}")
def workout_sets(workout_id: int):
    sets = get_workout_sets(db, workout_id)
    for s in sets:
        s["next_target"] = next_target(s)
    return sets


# Progress
@app.get("/api/athletes/{athlete_id}/progress")
def progress(athlete_id: int):
    find_athlete(athlete_id)
    return {"summary": summary(db, athlete_id), "insight": weekly_insight(db, athlete_id),
            "recent_sets": get_sets(db, athlete_id)[-10:], "bests": bests(athlete_id),
            "form_by_workout": [{"day": log["day"], "form": log["average_form"]}
                                for log in reversed(get_history(db, athlete_id)[:8])]}


def bests(athlete_id):
    best = {}
    for s in get_sets(db, athlete_id):
        b = best.setdefault(s["exercise"], {"exercise": s["exercise"], "reps": 0, "weight_kg": 0, "hold_seconds": 0})
        b["reps"] = max(b["reps"], s["reps"])
        b["weight_kg"] = max(b["weight_kg"], s["weight_kg"] or 0)
        b["hold_seconds"] = max(b["hold_seconds"], s["hold_seconds"])
    return list(best.values())


# Workout history (logs)
@app.get("/api/athletes/{athlete_id}/history")
def history(athlete_id: int):
    find_athlete(athlete_id)
    logs = get_history(db, athlete_id)
    for log in logs:
        for s in log["exercises"]:
            s["next_target"] = next_target(s)
    return logs


# Chat coach
@app.post("/api/athletes/{athlete_id}/chat")
def chat(athlete_id: int, message: Message):
    athlete = find_athlete(athlete_id)
    if athlete_id not in today_sessions:
        today(athlete_id)
    day_name, session, score, advice = todays_day(athlete_id)
    facts = {"today": day_name, "readiness": score, "advice": advice, "progress": summary(db, athlete_id),
             "last_workouts": [{k: log[k] for k in ["day", "day_type", "sets", "reps", "average_form", "overloads"]}
                               for log in get_history(db, athlete_id)[:3]]}
    answer, today_sessions[athlete_id] = reply(message.text, today_sessions[athlete_id], athlete, facts,
                                               get_messages(db, athlete_id))
    save_message(db, athlete_id, "athlete", message.text)
    save_message(db, athlete_id, "coach", answer)
    return {"answer": answer, "session": today_sessions[athlete_id]}


@app.get("/api/status")
def status():
    working, detail = check_gemini()
    return {"ai_coach": working, "detail": detail}


@app.get("/api/athletes/{athlete_id}/chat")
def chat_history(athlete_id: int):
    find_athlete(athlete_id)
    return get_messages(db, athlete_id)


# Web pages
app.mount("/", StaticFiles(directory=os.path.join(FOLDER, "web"), html=True), name="web")


# Start
if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
