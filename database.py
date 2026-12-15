# database.py
# Saves everything in one small SQLite file (repx_app.db). The tables follow our ER diagram:
# athletes, exercises, plans, plan_items, workouts, sets, workout_logs, wearable_days and
# chat_messages. workout_logs keeps one summary line for every workout, so we can show the
# history and progress over time. Passwords are never saved, only a salted hash.
# The same tables can move to Supabase later.

import hashlib
import json
import os
import sqlite3
from datetime import date, datetime

from planner import EXERCISES

DB_FILE = "repx_app.db"


# Connect and create tables
def connect(file=DB_FILE):
    db = sqlite3.connect(file, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS athletes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT, age INTEGER, sport TEXT, position TEXT, season TEXT,
            days_per_week INTEGER, equipment TEXT, injuries TEXT, weak_points TEXT,
            email TEXT UNIQUE, password_hash TEXT
        );
        CREATE TABLE IF NOT EXISTS exercises (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE, kind TEXT, group_name TEXT, equipment TEXT, avoid_injury TEXT
        );
        CREATE TABLE IF NOT EXISTS plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            athlete_id INTEGER, created TEXT,
            FOREIGN KEY (athlete_id) REFERENCES athletes(id)
        );
        CREATE TABLE IF NOT EXISTS plan_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER, day_number INTEGER, day_name TEXT, exercise_id INTEGER, dose TEXT,
            FOREIGN KEY (plan_id) REFERENCES plans(id),
            FOREIGN KEY (exercise_id) REFERENCES exercises(id)
        );
        CREATE TABLE IF NOT EXISTS workouts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            athlete_id INTEGER, day TEXT, day_type TEXT, readiness INTEGER, started TEXT,
            FOREIGN KEY (athlete_id) REFERENCES athletes(id)
        );
        CREATE TABLE IF NOT EXISTS sets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workout_id INTEGER, exercise TEXT, reps INTEGER, half_reps INTEGER,
            hold_seconds REAL, form_score INTEGER, tip TEXT, weight_kg REAL DEFAULT 0, overload TEXT DEFAULT '',
            FOREIGN KEY (workout_id) REFERENCES workouts(id)
        );
        CREATE TABLE IF NOT EXISTS workout_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workout_id INTEGER UNIQUE, athlete_id INTEGER, day TEXT, day_type TEXT,
            started TEXT, finished TEXT, minutes INTEGER, sets INTEGER, reps INTEGER,
            hold_seconds REAL, average_form INTEGER, readiness INTEGER, overloads INTEGER,
            FOREIGN KEY (workout_id) REFERENCES workouts(id),
            FOREIGN KEY (athlete_id) REFERENCES athletes(id)
        );
        CREATE TABLE IF NOT EXISTS wearable_days (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            athlete_id INTEGER, day TEXT, hrv REAL, resting_hr REAL, sleep_hours REAL,
            FOREIGN KEY (athlete_id) REFERENCES athletes(id)
        );
        CREATE TABLE IF NOT EXISTS chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            athlete_id INTEGER, sender TEXT, text TEXT,
            FOREIGN KEY (athlete_id) REFERENCES athletes(id)
        );
    """)
    for sql in ["ALTER TABLE workouts ADD COLUMN started TEXT",
                "ALTER TABLE sets ADD COLUMN weight_kg REAL DEFAULT 0",
                "ALTER TABLE sets ADD COLUMN overload TEXT DEFAULT ''"]:
        try:
            db.execute(sql)
        except sqlite3.OperationalError:
            pass
    for e in EXERCISES:
        db.execute("INSERT OR IGNORE INTO exercises (name, kind, group_name, equipment, avoid_injury) "
                   "VALUES (?, ?, ?, ?, ?)", (e[0], e[1], e[3], e[4], e[5]))
    db.commit()
    return db


def start_fresh(file):
    if os.path.exists(file):
        os.remove(file)
    return connect(file)


# Accounts
def hash_password(password, salt=None):
    salt = salt or os.urandom(16).hex()
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100000).hex()
    return salt + "$" + digest


def create_account(db, athlete, email, password):
    if db.execute("SELECT id FROM athletes WHERE email = ?", (email.lower(),)).fetchone():
        return None
    athlete_id = add_athlete(db, athlete)
    db.execute("UPDATE athletes SET email = ?, password_hash = ? WHERE id = ?",
               (email.lower(), hash_password(password), athlete_id))
    db.commit()
    return athlete_id


def login(db, email, password):
    row = db.execute("SELECT id, password_hash FROM athletes WHERE email = ?", (email.lower(),)).fetchone()
    if row is None:
        return None
    salt = row["password_hash"].split("$")[0]
    if hash_password(password, salt) == row["password_hash"]:
        return row["id"]
    return None


# Athletes
def add_athlete(db, athlete):
    cursor = db.execute(
        "INSERT INTO athletes (name, age, sport, position, season, days_per_week, equipment, injuries, weak_points) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (athlete["name"], athlete["age"], athlete["sport"], athlete["position"], athlete["season"],
         athlete["days_per_week"], json.dumps(athlete["equipment"]), json.dumps(athlete["injuries"]),
         json.dumps(athlete["weak_points"])))
    db.commit()
    return cursor.lastrowid


def get_athlete(db, athlete_id):
    row = db.execute("SELECT * FROM athletes WHERE id = ?", (athlete_id,)).fetchone()
    if row is None:
        return None
    athlete = dict(row)
    athlete.pop("password_hash")
    for key in ["equipment", "injuries", "weak_points"]:
        athlete[key] = json.loads(athlete[key])
    return athlete


# Plans
def save_plan(db, athlete_id, plan):
    cursor = db.execute("INSERT INTO plans (athlete_id, created) VALUES (?, ?)", (athlete_id, str(date.today())))
    plan_id = cursor.lastrowid
    for day_number, (day_name, exercises) in enumerate(plan):
        for name, dose in exercises:
            exercise_id = db.execute("SELECT id FROM exercises WHERE name = ?", (name,)).fetchone()["id"]
            db.execute("INSERT INTO plan_items (plan_id, day_number, day_name, exercise_id, dose) "
                       "VALUES (?, ?, ?, ?, ?)", (plan_id, day_number, day_name, exercise_id, dose))
    db.commit()
    return plan_id


def get_plan(db, athlete_id):
    plan_row = db.execute("SELECT id FROM plans WHERE athlete_id = ? ORDER BY id DESC LIMIT 1",
                          (athlete_id,)).fetchone()
    if plan_row is None:
        return []
    rows = db.execute("SELECT plan_items.day_number, plan_items.day_name, exercises.name, plan_items.dose "
                      "FROM plan_items JOIN exercises ON plan_items.exercise_id = exercises.id "
                      "WHERE plan_items.plan_id = ? ORDER BY plan_items.id", (plan_row["id"],)).fetchall()
    plan = []
    for row in rows:
        if not plan or plan[-1][0] != row["day_name"]:
            plan.append((row["day_name"], []))
        plan[-1][1].append((row["name"], row["dose"]))
    return plan


# Workouts and sets
def start_workout(db, athlete_id, day_type, readiness=None, day=None):
    day = day or str(date.today())
    cursor = db.execute("INSERT INTO workouts (athlete_id, day, day_type, readiness, started) VALUES (?, ?, ?, ?, ?)",
                        (athlete_id, day, day_type, readiness, now()))
    db.commit()
    update_log(db, cursor.lastrowid)
    return cursor.lastrowid


def save_set(db, workout_id, exercise, reps=0, half_reps=0, hold_seconds=0, form_score=None, tip="",
             weight_kg=0, overload=""):
    db.execute("INSERT INTO sets (workout_id, exercise, reps, half_reps, hold_seconds, form_score, tip, "
               "weight_kg, overload) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (workout_id, exercise, reps, half_reps, hold_seconds, form_score, tip, weight_kg, overload))
    db.commit()
    update_log(db, workout_id)


# Workout logs
def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def update_log(db, workout_id, finished=False):
    workout = db.execute("SELECT * FROM workouts WHERE id = ?", (workout_id,)).fetchone()
    sets = get_workout_sets(db, workout_id)
    scores = [s["form_score"] for s in sets if s["form_score"] is not None]
    old = db.execute("SELECT finished FROM workout_logs WHERE workout_id = ?", (workout_id,)).fetchone()
    end = now() if finished else (old["finished"] if old else None)
    minutes = None
    if end and workout["started"]:
        start = datetime.strptime(workout["started"], "%Y-%m-%d %H:%M")
        minutes = max(1, round((datetime.strptime(end, "%Y-%m-%d %H:%M") - start).seconds / 60))
    db.execute("INSERT OR REPLACE INTO workout_logs (workout_id, athlete_id, day, day_type, started, finished, "
               "minutes, sets, reps, hold_seconds, average_form, readiness, overloads) "
               "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (workout_id, workout["athlete_id"], workout["day"], workout["day_type"], workout["started"], end,
                minutes, len(sets), sum(s["reps"] for s in sets), round(sum(s["hold_seconds"] for s in sets), 1),
                round(sum(scores) / len(scores)) if scores else None, workout["readiness"],
                len([s for s in sets if s["overload"]])))
    db.commit()


def get_log(db, workout_id):
    row = db.execute("SELECT * FROM workout_logs WHERE workout_id = ?", (workout_id,)).fetchone()
    return dict(row) if row else None


def get_history(db, athlete_id):
    rows = db.execute("SELECT * FROM workout_logs WHERE athlete_id = ? AND sets > 0 ORDER BY workout_id DESC",
                      (athlete_id,)).fetchall()
    history = []
    for row in rows:
        log = dict(row)
        log["exercises"] = get_workout_sets(db, log["workout_id"])
        history.append(log)
    return history


def count_workouts(db, athlete_id):
    return db.execute("SELECT COUNT(*) FROM workouts WHERE athlete_id = ?", (athlete_id,)).fetchone()[0]


def get_workout_sets(db, workout_id):
    rows = db.execute("SELECT * FROM sets WHERE workout_id = ? ORDER BY id", (workout_id,)).fetchall()
    return [dict(row) for row in rows]


def get_sets(db, athlete_id):
    rows = db.execute("SELECT sets.*, workouts.day FROM sets JOIN workouts ON sets.workout_id = workouts.id "
                      "WHERE workouts.athlete_id = ? ORDER BY sets.id", (athlete_id,)).fetchall()
    return [dict(row) for row in rows]


# Smartwatch days
def save_wearable_day(db, athlete_id, day, hrv, resting_hr, sleep_hours):
    db.execute("INSERT INTO wearable_days (athlete_id, day, hrv, resting_hr, sleep_hours) VALUES (?, ?, ?, ?, ?)",
               (athlete_id, day, hrv, resting_hr, sleep_hours))
    db.commit()


def get_wearable_days(db, athlete_id):
    rows = db.execute("SELECT * FROM wearable_days WHERE athlete_id = ? ORDER BY day", (athlete_id,)).fetchall()
    return [dict(row) for row in rows]


# Chat messages
def save_message(db, athlete_id, sender, text):
    db.execute("INSERT INTO chat_messages (athlete_id, sender, text) VALUES (?, ?, ?)", (athlete_id, sender, text))
    db.commit()


def get_messages(db, athlete_id):
    rows = db.execute("SELECT sender, text FROM chat_messages WHERE athlete_id = ? ORDER BY id",
                      (athlete_id,)).fetchall()
    return [dict(row) for row in rows]
