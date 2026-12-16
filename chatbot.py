# chatbot.py
# The chat coach. Google's Gemini AI understands the message, using the athlete's own data
# (profile, today's plan, readiness, progress, last workouts). It can only change the plan
# through the checked tools in coach.py, so changes are always safe.
# Pain is always handled by our own safety rule first, never by the AI.
# The athlete can ask anything about training, recovery, food, sleep, their sport or their data.
# Questions with nothing to do with that get a polite "out of bounds" answer.
# No key or no internet? We fall back to simple keyword rules, so the chat always works.
# Setup: get a free key at aistudio.google.com, then in Anaconda Prompt:
#   conda env config vars set GEMINI_API_KEY=your_key   (then conda activate repx again)

import json
import os
import re
import urllib.error
import urllib.request

from coach import use_tool
from planner import EXERCISES

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
MODELS = [os.environ.get("GEMINI_MODEL", ""), "gemini-flash-lite-latest", "gemini-flash-latest", "gemini-2.5-flash",
          "gemini-3.7-flash"]
OUT_OF_BOUNDS = ("Sorry, that's out of bounds for me. I'm your RepX coach, so ask me about your training, "
                 "your plan, recovery, food, sleep or your progress.")
last_error = ""

PAIN_WORDS = ["pain", "hurts", "hurt", "injured", "sore"]


# Finding exercise names in a message
def find_exercises(message):
    found = []
    text = message.lower()
    for e in EXERCISES:
        if e[0].lower() in text:
            found.append(e[0])
    found.sort(key=lambda name: text.index(name.lower()))
    return found


# Answering a message
def reply(message, session, athlete, facts=None, history=None):
    text = message.lower()
    names = find_exercises(message)

    if any(word in text for word in PAIN_WORDS):
        return pain_reply(names, session, athlete)

    if os.environ.get("GEMINI_API_KEY"):
        try:
            return ask_gemini(message, session, athlete, facts or {}, history or [])
        except Exception as error:
            print("Gemini did not answer, using keyword rules:", error)

    return keyword_reply(message, session, athlete)


# Safety rule for pain
def pain_reply(names, session, athlete):
    if names:
        ok, options, session = use_tool("find_alternatives", {"exercise": names[0]}, session, athlete)
        answer = "Sorry to hear that. Stop " + names[0] + " for today."
        if options:
            answer += " You can try: " + options + "."
        return answer + " If the pain stays, please see a physio or doctor.", session
    return "Please don't train through pain. Rest today and see a physio or doctor if it stays.", session


# Keyword rules (used when the AI is not available)
def keyword_reply(message, session, athlete):
    text = message.lower()
    names = find_exercises(message)

    if "replace" in text or "swap" in text or "instead" in text:
        if len(names) >= 2:
            ok, answer, session = use_tool("replace_exercise", {"old": names[0], "new": names[1]}, session, athlete)
            return answer, session
        if len(names) == 1:
            ok, options, session = use_tool("find_alternatives", {"exercise": names[0]}, session, athlete)
            if not options:
                return "I couldn't find a safe swap for " + names[0] + ".", session
            return "You can swap " + names[0] + " for: " + options, session
        return "Which exercise do you want to swap?", session

    minutes = re.search(r"(\d+)\s*(min|minute)", text)
    if minutes:
        ok, answer, session = use_tool("set_session_length", {"minutes": int(minutes.group(1))}, session, athlete)
        return answer + ": " + ", ".join(session), session

    if "today" in text or "plan" in text or "workout" in text:
        return "Today's session: " + ", ".join(session), session

    if "why" in text and names:
        for e in EXERCISES:
            if e[0] == names[0]:
                return names[0] + " trains " + ", ".join(e[2]) + ", which " + athlete["sport"] + " needs.", session

    return ("My AI coach is offline right now (check the Gemini key and the internet). For now I can show today's "
            "plan, swap an exercise, or shorten the session if you tell me how many minutes you have."), session


# The AI coach (Gemini)
FUNCTIONS = [
    {"name": "replace_exercise", "description": "Swap one exercise in today's session for another exercise",
     "parameters": {"type": "object", "properties": {"old": {"type": "string"}, "new": {"type": "string"}},
                    "required": ["old", "new"]}},
    {"name": "set_session_length", "description": "Make today's session fit in a number of minutes",
     "parameters": {"type": "object", "properties": {"minutes": {"type": "number"}}, "required": ["minutes"]}},
    {"name": "find_alternatives", "description": "List safe exercises that can replace one exercise",
     "parameters": {"type": "object", "properties": {"exercise": {"type": "string"}}, "required": ["exercise"]}},
]


def coach_instructions(athlete, session, facts):
    return ("You are RepX, a friendly strength and conditioning coach inside a fitness app. "
            "The athlete can ask you anything about training, exercises, technique, their sport, warm-ups, recovery, "
            "sleep, food and drinks for training, motivation, injury prevention, their plan, their workouts and "
            "progress, and how to use the app. Answer these freely and helpfully, in simple words, in plain text "
            "with no markdown, usually 2 to 5 sentences. Greetings and small talk are fine: answer briefly and "
            "bring it back to training. "
            "If a question has nothing to do with training, health or the athlete's data (for example homework, "
            "politics, coding, celebrities or movies), answer with exactly this sentence and nothing else: "
            + OUT_OF_BOUNDS + " "
            "For the athlete's own numbers, only use the facts below and never invent them. "
            "Only change today's session with the tools. Never diagnose injuries or give medicine advice; "
            "for pain, say stop that exercise and see a physio or doctor. "
            "Progressive overload rule: when the athlete does 12 good reps (form 70 or more), add weight next set "
            "(5 kg for squats, 2.5 kg for upper body) or pick a harder version for bodyweight moves.\n"
            "Athlete: " + json.dumps(athlete) + "\n"
            "Today's session: " + ", ".join(session) + "\n"
            "Facts from the app: " + json.dumps(facts))


def call_gemini(body):
    global last_error
    for model in [m for m in MODELS if m]:
        request = urllib.request.Request(GEMINI_URL.format(model), data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json",
                                                  "x-goog-api-key": os.environ["GEMINI_API_KEY"]})
        try:
            answer = json.loads(urllib.request.urlopen(request, timeout=20).read())
            MODELS.insert(0, MODELS.pop(MODELS.index(model)))
            last_error = ""
            return answer
        except urllib.error.HTTPError as error:
            last_error = model + ": " + str(error.code) + " " + error.read().decode()[:300]
            if error.code in [400, 401, 403]:
                raise Exception(last_error)
        except Exception as error:
            last_error = model + ": " + str(error)
        print("Gemini model did not answer, trying the next one:", last_error)
    raise Exception(last_error)


def check_gemini():
    if not os.environ.get("GEMINI_API_KEY"):
        return False, "No GEMINI_API_KEY on this computer"
    try:
        call_gemini({"contents": [{"role": "user", "parts": [{"text": "Say OK"}]}]})
        return True, "Gemini is working (" + MODELS[0] + ")"
    except Exception as error:
        return False, str(error)


def ask_gemini(message, session, athlete, facts, history):
    contents = []
    for old in history[-6:]:
        role = "user" if old["sender"] == "athlete" else "model"
        contents.append({"role": role, "parts": [{"text": old["text"]}]})
    contents.append({"role": "user", "parts": [{"text": message}]})
    body = {"systemInstruction": {"parts": [{"text": coach_instructions(athlete, session, facts)}]},
            "contents": contents, "tools": [{"functionDeclarations": FUNCTIONS}]}

    for step in range(3):
        answer = call_gemini(body)
        parts = answer["candidates"][0]["content"]["parts"]
        calls = [part["functionCall"] for part in parts if "functionCall" in part]
        if not calls:
            return "".join(part.get("text", "") for part in parts).strip(), session
        contents.append({"role": "model", "parts": parts})
        results = []
        for call in calls:
            ok, result, session = use_tool(call["name"], call.get("args", {}), session, athlete)
            results.append({"functionResponse": {"name": call["name"],
                                                 "response": {"ok": ok, "result": result, "session": session}}})
        contents.append({"role": "user", "parts": results})
        body["systemInstruction"]["parts"][0]["text"] = coach_instructions(athlete, session, facts)
    return "Done. Today's session: " + ", ".join(session), session
