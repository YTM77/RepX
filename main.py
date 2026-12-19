# main.py
# RepX live camera coach: webcam or video -> MediaPipe body points -> joint angles -> the
# classifier names the exercise -> reps, holds and form tips on screen.
# Started from the web app with --workout, it sends every finished set to the server.
# The coach talks: it counts reps out loud, says the form tip on a bad rep, and at 12 good reps
# says the progressive overload tip (add weight next set).
# Use --demo for a fake athlete, no camera.

import argparse
import json
import queue
import threading
import time
import urllib.request

import cv2
import numpy as np

from angles import Smoother, get_angles
from exercise_detector import ExerciseDetector, load_model, train_fake_model
from fake_athlete import FakeAthlete
from form_checker import FormChecker
from hold_timer import HOLD_SETTINGS, HoldTimer
from coach import kg, overload
from rep_counter import REP_SETTINGS, RepCounter

# Colours and skeleton
GREEN = (80, 200, 120)
RED = (60, 60, 230)
WHITE = (255, 255, 255)
GREY = (170, 170, 170)
DARK = (28, 28, 30)
WEIGHTED = ["squat", "shoulder_press"]
LINES = [("shoulder", "elbow"), ("elbow", "wrist"), ("shoulder", "hip"),
         ("hip", "knee"), ("knee", "ankle")]


# Body points from MediaPipe
def points_from_mediapipe(landmarks, width, height):
    lm = landmarks.landmark
    left = {"shoulder": 11, "elbow": 13, "wrist": 15, "hip": 23, "knee": 25, "ankle": 27}
    right = {"shoulder": 12, "elbow": 14, "wrist": 16, "hip": 24, "knee": 26, "ankle": 28}
    left_seen = sum(lm[i].visibility for i in left.values())
    right_seen = sum(lm[i].visibility for i in right.values())
    side = left if left_seen >= right_seen else right
    aspect = width / height
    return {name: (lm[i].x * aspect, lm[i].y) for name, i in side.items()}, aspect


# Voice
voice_queue = queue.Queue()


def voice_worker():
    engine = None
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        pass
    try:
        import pyttsx3
        engine = pyttsx3.init()
        engine.setProperty("rate", 175)
    except Exception as error:
        print("Voice is off (pip install pyttsx3):", error)
    while True:
        text = voice_queue.get()
        print("Coach says:", text)
        if engine:
            engine.say(text)
            engine.runAndWait()


def speak(text):
    if voice_queue.qsize() < 2:
        voice_queue.put(text)


threading.Thread(target=voice_worker, daemon=True).start()


# Coach (joins everything)
class Coach:

    def __init__(self, model, exercise=None, weight_kg=0):
        self.detector = ExerciseDetector(model)
        self.weight_kg = weight_kg
        self.banner = ""
        self.fixed_exercise = exercise
        self.smoother = Smoother()
        self.exercise = None
        self.message = "Get into position"
        self.bad_rep = False
        self.frames = 0
        self.counter = None
        self.timer = None
        self.checker = None
        self.sets = []

    def current_set(self):
        if self.counter and (self.counter.reps or self.counter.half_reps):
            score = round(sum(self.scores) / len(self.scores)) if self.scores else None
            tips = [t for t in self.tips if t != "Good rep!"]
            return {"exercise": self.exercise, "reps": self.counter.reps, "half_reps": self.counter.half_reps,
                    "hold_seconds": 0, "form_score": score, "tip": tips[0] if tips else "Good reps!",
                    "weight_kg": self.set_weight(), "overload": self.banner}
        if self.timer and self.timer.seconds >= 1:
            return {"exercise": self.exercise, "reps": 0, "half_reps": 0,
                    "hold_seconds": round(self.timer.seconds, 1), "form_score": self.timer.score(),
                    "tip": "Hold score " + str(self.timer.score()), "weight_kg": 0, "overload": ""}
        return None

    def set_weight(self):
        return self.weight_kg if self.exercise in WEIGHTED else 0

    def finish(self):
        last = self.current_set()
        if last:
            self.sets.append(last)
        return self.sets

    def start(self, exercise):
        last = self.current_set()
        if last:
            self.sets.append(last)
        self.scores = []
        self.tips = []
        self.exercise = exercise
        self.counter = None
        self.timer = None
        self.checker = FormChecker(exercise)
        self.hold_tip = "Good rep!"
        self.banner = ""
        if exercise in REP_SETTINGS:
            s = REP_SETTINGS[exercise]
            self.counter = RepCounter(s["top"], s["depth"], s["start"])
        if exercise in HOLD_SETTINGS:
            s = HOLD_SETTINGS[exercise]
            self.timer = HoldTimer(s["target"], s["tolerance"])
        self.message = "Detected: " + exercise.replace("_", " ")
        speak(exercise.replace("_", " ") + ". Let's go")

    def update(self, points):
        angles = self.smoother.smooth(get_angles(points))
        exercise = self.fixed_exercise or self.detector.update(angles)
        if exercise and exercise != self.exercise:
            self.start(exercise)
        if self.exercise is None:
            return angles
        if self.exercise in ("push_up", "plank") and angles["body_line"] < 50:
            self.message = "Get down into position"
            self.bad_rep = True
            return angles

        self.checker.update(angles)
        if self.counter:
            result = self.counter.update(angles[REP_SETTINGS[self.exercise]["angle"]])
            if result:
                score, tip, problems = self.checker.finish_rep()
                self.scores.append(score)
                self.tips.append(tip)
                self.bad_rep = len(problems) > 0
                if result == "half":
                    tip = "Half rep - " + tip
                self.message = tip + " (form " + str(score) + ")"
                if problems or result == "half":
                    speak(tip)
                else:
                    speak(str(self.counter.reps))
                average = round(sum(self.scores) / len(self.scores))
                tip = overload(self.exercise, self.counter.reps, average, self.set_weight())
                if tip and not self.banner:
                    self.banner = tip
                    speak(tip)
        if self.timer:
            running = self.timer.update(angles[HOLD_SETTINGS[self.exercise]["angle"]])
            self.frames += 1
            if self.frames % 30 == 0:
                old_tip = self.hold_tip
                score, self.hold_tip, problems = self.checker.finish_rep()
                if self.hold_tip != old_tip and self.hold_tip != "Good rep!":
                    speak(self.hold_tip)
            self.bad_rep = not running or self.hold_tip != "Good rep!"
            if not running:
                self.message = "Get back into position"
            elif self.hold_tip != "Good rep!":
                self.message = self.hold_tip
            else:
                self.message = "Holding - keep still"
        return angles

    def panel_text(self):
        lines = ["Exercise: " + (self.exercise or "...").replace("_", " ")]
        if self.counter:
            lines.append("Reps: " + str(self.counter.reps) + "   half reps: " + str(self.counter.half_reps))
        if self.timer:
            lines.append("Hold: " + str(round(self.timer.seconds, 1)) + " s   score: " + str(self.timer.score()))
        lines.append(self.message)
        return lines


# Drawing
def card(image, x1, y1, x2, y2, color, alpha=0.8):
    layer = image.copy()
    cv2.rectangle(layer, (x1, y1), (x2, y2), color, -1)
    cv2.addWeighted(layer, alpha, image, 1 - alpha, 0, image)


def text(image, words, x, y, size, color, thick=1):
    cv2.putText(image, words, (x, y), cv2.FONT_HERSHEY_DUPLEX, size, color, thick, cv2.LINE_AA)


def draw(image, points, coach, scale_x, scale_y):
    color = RED if coach.bad_rep else GREEN
    pixel = {k: (int(x * scale_x), int(y * scale_y)) for k, (x, y) in points.items()}
    for a, b in LINES:
        cv2.line(image, pixel[a], pixel[b], color, 5, cv2.LINE_AA)
    for p in pixel.values():
        cv2.circle(image, p, 7, WHITE, -1, cv2.LINE_AA)

    width = image.shape[1]
    card(image, 16, 16, 330, 170, DARK)
    text(image, (coach.exercise or "Finding exercise...").replace("_", " ").upper(), 32, 46, 0.55, GREY)
    if coach.timer:
        text(image, str(round(coach.timer.seconds, 1)) + " s", 30, 110, 1.9, WHITE, 2)
        text(image, "hold score " + str(coach.timer.score()), 32, 140, 0.55, GREY)
    elif coach.counter:
        text(image, str(coach.counter.reps), 30, 112, 2.4, WHITE, 3)
        detail = "reps   half " + str(coach.counter.half_reps)
        if coach.set_weight():
            detail += "   " + kg(coach.set_weight()) + " kg"
        text(image, detail, 32, 140, 0.55, GREY)
    text(image, coach.message[:34], 32, 162, 0.5, GREEN if not coach.bad_rep else (90, 90, 255))
    if coach.banner:
        card(image, 16, image.shape[0] - 74, width - 16, image.shape[0] - 16, (70, 160, 40), 0.92)
        text(image, coach.banner, 34, image.shape[0] - 36, 0.75, WHITE, 2)


# Camera mode
def run_camera(source, coach):
    import mediapipe as mp
    pose = mp.solutions.pose.Pose(min_detection_confidence=0.5, min_tracking_confidence=0.5)
    video = cv2.VideoCapture(source)
    while video.isOpened():
        ok, frame = video.read()
        if not ok:
            break
        height, width = frame.shape[:2]
        result = pose.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        if result.pose_landmarks:
            points, aspect = points_from_mediapipe(result.pose_landmarks, width, height)
            coach.update(points)
            draw(frame, points, coach, width / aspect, height)
        cv2.imshow("RepX", frame)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break
    video.release()
    cv2.destroyAllWindows()


# Sending sets to the server
def send_sets(server, workout_id, sets):
    for exercise_set in sets:
        request = urllib.request.Request(server + "/api/workouts/" + str(workout_id) + "/sets",
                                         data=json.dumps(exercise_set).encode(),
                                         headers={"Content-Type": "application/json"})
        answer = json.loads(urllib.request.urlopen(request).read())
        print("Saved", exercise_set["exercise"], "->", answer["next_target"])
    request = urllib.request.Request(server + "/api/workouts/" + str(workout_id) + "/finish", data=b"{}",
                                     headers={"Content-Type": "application/json"})
    urllib.request.urlopen(request).read()


# Demo mode
def run_demo(exercise, coach, seconds=30):
    athlete = FakeAthlete(exercise, seed=7, half_rep_chance=0.3, lean_chance=0.3, drift=1.5)
    for points in athlete.frames(seconds):
        image = np.full((600, 600, 3), 40, dtype=np.uint8)
        coach.update(points)
        draw(image, points, coach, 600, 600)
        cv2.imshow("RepX demo", image)
        if cv2.waitKey(33) & 0xFF == ord("q"):
            break
    cv2.destroyAllWindows()
    print("\n".join(coach.panel_text()))


# Start
if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--video", default=0, help="video file (default: webcam)")
    parser.add_argument("--exercise", default=None, help="skip the classifier, e.g. --exercise squat")
    parser.add_argument("--demo", default=None, help="run with a fake athlete, e.g. --demo squat")
    parser.add_argument("--workout", default=None, help="workout id from the web app")
    parser.add_argument("--server", default="http://localhost:8000", help="RepX server address")
    parser.add_argument("--weight", default=0, type=float, help="weight you lift in kg (0 = bodyweight)")
    args = parser.parse_args()

    if args.demo:
        print("Training the exercise detector on fake athletes...")
        start = time.time()
        model = train_fake_model()
        print("Done in", round(time.time() - start, 1), "seconds")
    else:
        model = load_model()

    coach = Coach(model, args.exercise, args.weight)
    if args.demo:
        run_demo(args.demo, coach)
    else:
        run_camera(args.video, coach)
    if args.workout:
        send_sets(args.server, args.workout, coach.finish())
