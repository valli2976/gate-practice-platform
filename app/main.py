import json
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from psycopg.errors import UniqueViolation

from . import auth
from .db import close_pool, connect, init_db
from .scoring import REVISION_DAYS, grade, next_stage

STATIC = Path(__file__).with_name("static")
GRACE_SECONDS = 15  # allowance for network delay on auto-submit
SECONDS_PER_MARK = 108  # GATE: 180 minutes for 100 marks


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield
    close_pool()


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
        auth.COOKIE,
        auth.create_session(conn, user_id),
        max_age=auth.SESSION_SECONDS,
        httponly=True,
        samesite="strict",
        secure=os.environ.get("COOKIE_SECURE") == "1",
    )


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.post("/api/register", status_code=201)
def register(body: Credentials, response: Response):
    salt = auth.new_salt()
    with connect() as conn:
        try:
            row = conn.execute(
                """
                INSERT INTO users (username, salt, pw_hash)
                VALUES (%s, %s, %s)
                RETURNING id
                """,
                (body.username, salt, auth.hash_password(body.password, salt)),
            ).fetchone()
        except UniqueViolation:
            raise HTTPException(409, "Username already taken")
        _start_session(response, conn, row["id"])
    return {"username": body.username}


@app.post("/api/login")
def login(body: Credentials, response: Response):
    with connect() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE username = %s", (body.username,)
        ).fetchone()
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
        rows = conn.execute(
            """
            SELECT topic, COUNT(*) AS count
            FROM questions
            GROUP BY topic
            ORDER BY topic
            """
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/tests", status_code=201)
def start_test(body: NewTest, user_id: int = Depends(auth.current_user)):
    now = time.time()
    with connect() as conn:
        if body.revision:
            rows = conn.execute(
                """
                SELECT q.*
                FROM revision r
                JOIN questions q ON q.id = r.question_id
                WHERE r.user_id = %s AND r.due <= %s
                ORDER BY r.due
                LIMIT %s
                """,
                (user_id, now, body.count),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT *
                FROM questions
                WHERE (%s::text IS NULL OR topic = %s)
                ORDER BY RANDOM()
                LIMIT %s
                """,
                (body.topic, body.topic, body.count),
            ).fetchall()
        if not rows:
            raise HTTPException(404, "No questions available")
        duration = sum(r["marks"] for r in rows) * SECONDS_PER_MARK
        attempt = conn.execute(
            """
            INSERT INTO attempts (user_id, started, deadline)
            VALUES (%s, %s, %s)
            RETURNING id
            """,
            (user_id, now, now + duration),
        ).fetchone()
        attempt_id = attempt["id"]
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO attempt_questions (attempt_id, question_id) VALUES (%s, %s)",
                [(attempt_id, r["id"]) for r in rows],
            )
    # Answers and explanations are deliberately left out until submission.
    return {
        "attempt_id": attempt_id,
        "duration": duration,
        "questions": [
            {
                "id": r["id"],
                "topic": r["topic"],
                "type": r["type"],
                "marks": r["marks"],
                "text": r["text"],
                "options": r["options"] if isinstance(r["options"], list) else json.loads(r["options"]),
            }
            for r in rows
        ],
    }


@app.post("/api/tests/{attempt_id}/submit")
def submit(
    attempt_id: int,
    body: Submission,
    user_id: int = Depends(auth.current_user),
):
    now = time.time()
    with connect() as conn:
        # Transaction already started by connect(); SERIALIZABLE-ish via single connection
        attempt = conn.execute(
            "SELECT * FROM attempts WHERE id = %s AND user_id = %s FOR UPDATE",
            (attempt_id, user_id),
        ).fetchone()
        if not attempt:
            raise HTTPException(404, "Test not found")
        if attempt["submitted"] is not None:
            raise HTTPException(409, "Test already submitted")
        late = now > attempt["deadline"] + GRACE_SECONDS
        rows = conn.execute(
            """
            SELECT q.*
            FROM attempt_questions a
            JOIN questions q ON q.id = a.question_id
            WHERE a.attempt_id = %s
            """,
            (attempt_id,),
        ).fetchall()
        total, maximum, review = 0.0, 0, []
        for q in rows:
            answer = q["answer"] if not isinstance(q["answer"], str) else json.loads(q["answer"])
            options = q["options"] if not isinstance(q["options"], str) else json.loads(q["options"])
            response = None if late else body.responses.get(q["id"])
            correct, score = grade(q["type"], q["marks"], answer, response)
            total += score
            maximum += q["marks"]
            conn.execute(
                """
                UPDATE attempt_questions
                SET response = %s, correct = %s, score = %s
                WHERE attempt_id = %s AND question_id = %s
                """,
                (json.dumps(response) if response is not None else None,
                 correct, score, attempt_id, q["id"]),
            )
            if not late:
                _schedule_revision(conn, user_id, q["id"], correct, now)
            review.append(
                {
                    "id": q["id"],
                    "text": q["text"],
                    "type": q["type"],
                    "options": options,
                    "answer": answer,
                    "response": response,
                    "correct": correct,
                    "score": round(score, 2),
                    "explanation": q["explanation"],
                }
            )
        conn.execute(
            """
            UPDATE attempts
            SET submitted = %s, score = %s, max_score = %s
            WHERE id = %s
            """,
            (now, total, maximum, attempt_id),
        )
    return {
        "score": round(total, 2),
        "max_score": maximum,
        "late": late,
        "review": review,
    }


def _schedule_revision(conn, user_id: int, question_id: int, correct: bool, now: float):
    row = conn.execute(
        "SELECT stage, due FROM revision WHERE user_id = %s AND question_id = %s",
        (user_id, question_id),
    ).fetchone()
    if row and correct and row["due"] > now:
        return  # practising early does not advance the schedule
    stage = next_stage(row["stage"] if row else None, correct)
    if stage is None:
        conn.execute(
            "DELETE FROM revision WHERE user_id = %s AND question_id = %s",
            (user_id, question_id),
        )
    else:
        conn.execute(
            """
            INSERT INTO revision (user_id, question_id, stage, due)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (user_id, question_id)
            DO UPDATE SET stage = EXCLUDED.stage, due = EXCLUDED.due
            """,
            (user_id, question_id, stage, now + REVISION_DAYS[stage] * 86400),
        )


@app.get("/api/dashboard")
def dashboard(user_id: int = Depends(auth.current_user)):
    with connect() as conn:
        topic_rows = conn.execute(
            """
            SELECT
                q.topic,
                COUNT(*) AS seen,
                SUM(CASE WHEN aq.correct THEN 1 ELSE 0 END) AS correct
            FROM attempt_questions aq
            JOIN attempts a ON a.id = aq.attempt_id
            JOIN questions q ON q.id = aq.question_id
            WHERE a.user_id = %s
              AND a.submitted IS NOT NULL
              AND aq.response IS NOT NULL
              AND aq.response::text != 'null'
            GROUP BY q.topic
            ORDER BY 1.0 * SUM(CASE WHEN aq.correct THEN 1 ELSE 0 END) / COUNT(*)
            """,
            (user_id,),
        ).fetchall()
        history = conn.execute(
            """
            SELECT submitted, score, max_score
            FROM attempts
            WHERE user_id = %s AND submitted IS NOT NULL
            ORDER BY submitted DESC
            LIMIT 10
            """,
            (user_id,),
        ).fetchall()
        due = conn.execute(
            "SELECT COUNT(*) AS n FROM revision WHERE user_id = %s AND due <= %s",
            (user_id, time.time()),
        ).fetchone()["n"]
    return {
        "topics": [
            {
                **dict(r),
                "accuracy": round(100 * r["correct"] / r["seen"]) if r["seen"] else 0,
            }
            for r in topic_rows
        ],
        "history": [dict(r) for r in history],
        "due": due,
    }


@app.get("/api/health")
def health():
    """Lightweight readiness check (useful for load balancers / Compose)."""
    try:
        with connect() as conn:
            conn.execute("SELECT 1")
        return {"status": "ok", "db": "postgresql"}
    except Exception as exc:
        raise HTTPException(503, f"database unavailable: {exc}") from exc
