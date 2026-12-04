import json
import os
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import auth
from .db import connect, init_db
from .scoring import REVISION_DAYS, grade, next_stage

STATIC = Path(__file__).with_name("static")
GRACE_SECONDS = 15  # allowance for network delay on auto-submit
SECONDS_PER_MARK = 108  # GATE: 180 minutes for 100 marks


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="GATE Practice Platform", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=30, pattern=r"^[A-Za-z0-9_]+$")
    password: str = Field(min_length=8, max_length=128)


class NewTest(BaseModel):
    topic: str | None = None
    count: int = Field(10, ge=1, le=65)
    revision: bool = False


class Submission(BaseModel):
    responses: dict[int, int | float | str | list[int] | None]


def _start_session(response: Response, conn, user_id: int) -> None:
    response.set_cookie(
        auth.COOKIE, auth.create_session(conn, user_id),
        max_age=auth.SESSION_SECONDS, httponly=True, samesite="strict",
        secure=os.environ.get("COOKIE_SECURE") == "1")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.post("/api/register", status_code=201)
def register(body: Credentials, response: Response):
    salt = auth.new_salt()
    with connect() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO users(username,salt,pw_hash) VALUES(?,?,?)",
                (body.username, salt, auth.hash_password(body.password, salt)))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Username already taken")
        _start_session(response, conn, cur.lastrowid)
    return {"username": body.username}


@app.post("/api/login")
def login(body: Credentials, response: Response):
    with connect() as conn:
        user = conn.execute("SELECT * FROM users WHERE username=?",
                            (body.username,)).fetchone()
        if not user or not auth.verify(body.password, user["salt"], user["pw_hash"]):
            raise HTTPException(401, "Wrong username or password")
        _start_session(response, conn, user["id"])
    return {"username": body.username}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    with connect() as conn:
        auth.delete_session(conn, request.cookies.get(auth.COOKIE, ""))
    response.delete_cookie(auth.COOKIE)
    return {"ok": True}


@app.get("/api/topics")
def topics(user_id: int = Depends(auth.current_user)):
    with connect() as conn:
        rows = conn.execute("SELECT topic, COUNT(*) AS count FROM questions "
                            "GROUP BY topic ORDER BY topic").fetchall()
    return [dict(r) for r in rows]


@app.post("/api/tests", status_code=201)
def start_test(body: NewTest, user_id: int = Depends(auth.current_user)):
    now = time.time()
    with connect() as conn:
        if body.revision:
            rows = conn.execute(
                "SELECT q.* FROM revision r JOIN questions q ON q.id=r.question_id "
                "WHERE r.user_id=? AND r.due<=? ORDER BY r.due LIMIT ?",
                (user_id, now, body.count)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM questions WHERE (? IS NULL OR topic=?) "
                "ORDER BY RANDOM() LIMIT ?",
                (body.topic, body.topic, body.count)).fetchall()
        if not rows:
            raise HTTPException(404, "No questions available")
        duration = sum(r["marks"] for r in rows) * SECONDS_PER_MARK
        attempt_id = conn.execute(
            "INSERT INTO attempts(user_id,started,deadline) VALUES(?,?,?)",
            (user_id, now, now + duration)).lastrowid
        conn.executemany(
            "INSERT INTO attempt_questions(attempt_id,question_id) VALUES(?,?)",
            [(attempt_id, r["id"]) for r in rows])
    # Answers and explanations are deliberately left out until submission.
    return {
        "attempt_id": attempt_id,
        "duration": duration,
        "questions": [
            {"id": r["id"], "topic": r["topic"], "type": r["type"],
             "marks": r["marks"], "text": r["text"],
             "options": json.loads(r["options"])}
            for r in rows],
    }


@app.post("/api/tests/{attempt_id}/submit")
def submit(attempt_id: int, body: Submission,
           user_id: int = Depends(auth.current_user)):
    now = time.time()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")  # blocks double submission
        attempt = conn.execute(
            "SELECT * FROM attempts WHERE id=? AND user_id=?",
            (attempt_id, user_id)).fetchone()
        if not attempt:
            raise HTTPException(404, "Test not found")
        if attempt["submitted"] is not None:
            raise HTTPException(409, "Test already submitted")
        late = now > attempt["deadline"] + GRACE_SECONDS
        rows = conn.execute(
            "SELECT q.* FROM attempt_questions a JOIN questions q "
            "ON q.id=a.question_id WHERE a.attempt_id=?", (attempt_id,)).fetchall()
        total, maximum, review = 0.0, 0, []
        for q in rows:
            answer = json.loads(q["answer"])
            response = None if late else body.responses.get(q["id"])
            correct, score = grade(q["type"], q["marks"], answer, response)
            total += score
            maximum += q["marks"]
            conn.execute(
                "UPDATE attempt_questions SET response=?, correct=?, score=? "
                "WHERE attempt_id=? AND question_id=?",
                (json.dumps(response), int(correct), score, attempt_id, q["id"]))
            if not late:
                _schedule_revision(conn, user_id, q["id"], correct, now)
            review.append({
                "id": q["id"], "text": q["text"], "type": q["type"],
                "options": json.loads(q["options"]), "answer": answer,
                "response": response, "correct": correct,
                "score": round(score, 2), "explanation": q["explanation"]})
        conn.execute("UPDATE attempts SET submitted=?, score=?, max_score=? WHERE id=?",
                     (now, total, maximum, attempt_id))
    return {"score": round(total, 2), "max_score": maximum,
            "late": late, "review": review}


def _schedule_revision(conn, user_id, question_id, correct, now):
    row = conn.execute(
        "SELECT stage, due FROM revision WHERE user_id=? AND question_id=?",
        (user_id, question_id)).fetchone()
    if row and correct and row["due"] > now:
        return  # practising early does not advance the schedule
    stage = next_stage(row["stage"] if row else None, correct)
    if stage is None:
        conn.execute("DELETE FROM revision WHERE user_id=? AND question_id=?",
                     (user_id, question_id))
    else:
        conn.execute("INSERT OR REPLACE INTO revision VALUES(?,?,?,?)",
                     (user_id, question_id, stage, now + REVISION_DAYS[stage] * 86400))


@app.get("/api/dashboard")
def dashboard(user_id: int = Depends(auth.current_user)):
    with connect() as conn:
        topic_rows = conn.execute(
            "SELECT q.topic, COUNT(*) AS seen, SUM(aq.correct) AS correct "
            "FROM attempt_questions aq "
            "JOIN attempts a ON a.id=aq.attempt_id "
            "JOIN questions q ON q.id=aq.question_id "
            "WHERE a.user_id=? AND a.submitted IS NOT NULL "
            "AND aq.response != 'null' "
            "GROUP BY q.topic ORDER BY 1.0*SUM(aq.correct)/COUNT(*)",
            (user_id,)).fetchall()
        history = conn.execute(
            "SELECT submitted, score, max_score FROM attempts "
            "WHERE user_id=? AND submitted IS NOT NULL "
            "ORDER BY submitted DESC LIMIT 10", (user_id,)).fetchall()
        due = conn.execute(
            "SELECT COUNT(*) FROM revision WHERE user_id=? AND due<=?",
            (user_id, time.time())).fetchone()[0]
    return {
        "topics": [{**dict(r), "accuracy": round(100 * r["correct"] / r["seen"])}
                   for r in topic_rows],
        "history": [dict(r) for r in history],
        "due": due,
    }
