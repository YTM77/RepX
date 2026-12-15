# chatbot.py
# The chat coach. Google's Gemini AI understands the message, using the athlete's own data
# (profile, today's plan, readiness, progress, last workouts). It can only change the plan
# through the checked tools in coach.py, so changes are always safe.
# Pain is always handled by our own safety rule first, never by the AI.
# No key or no internet? We fall back to simple keyword rules, so the chat always works.
# Setup: get a free key at aistudio.google.com, then in Anaconda Prompt:
#   conda env config vars set GEMINI_API_KEY=your_key   (then conda activate repx again)

import json
import os
import re
import urllib.request

from coach import use_tool
from planner import EXERCISES

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.7-flash")

PAIN_WORDS = ["pain", "hurts", "hurt", "injury", "injured", "sore"]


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

    return "Try asking about today's plan, swapping an exercise, or saying how many minutes you have.", session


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
            "Answer in 1 to 4 short sentences, in simple words. Only use the facts below, never invent numbers. "
            "Only change today's session with the tools. Never diagnose injuries; for pain, say stop and see a physio. "
            "Progressive overload rule: when the athlete does 12 good reps (form 70 or more), add weight next set "
            "(5 kg for squats, 2.5 kg for upper body) or pick a harder version for bodyweight moves.\n"
            "Athlete: " + json.dumps(athlete) + "\n"
            "Today's session: " + ", ".join(session) + "\n"
            "Facts from the app: " + json.dumps(facts))


def call_gemini(body):
    request = urllib.request.Request(GEMINI_URL.format(GEMINI_MODEL), data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json",
                                              "x-goog-api-key": os.environ["GEMINI_API_KEY"]})
    return json.loads(urllib.request.urlopen(request, timeout=30).read())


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
