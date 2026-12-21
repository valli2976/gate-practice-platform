"""PostgreSQL database layer with connection pooling."""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id          SERIAL PRIMARY KEY,
  username    TEXT UNIQUE NOT NULL,
  salt        BYTEA NOT NULL,
  pw_hash     BYTEA NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS sessions (
  token_hash  TEXT PRIMARY KEY,
  user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires     DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires);

CREATE TABLE IF NOT EXISTS questions (
  id          SERIAL PRIMARY KEY,
  topic       TEXT NOT NULL,
  type        TEXT NOT NULL CHECK (type IN ('MCQ', 'MSQ', 'NAT')),
  marks       INTEGER NOT NULL CHECK (marks > 0),
  text        TEXT UNIQUE NOT NULL,
  options     JSONB NOT NULL DEFAULT '[]',
  answer      JSONB NOT NULL,
  explanation TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_questions_topic ON questions(topic);

CREATE TABLE IF NOT EXISTS attempts (
  id          SERIAL PRIMARY KEY,
  user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  started     DOUBLE PRECISION NOT NULL,
  deadline    DOUBLE PRECISION NOT NULL,
  submitted   DOUBLE PRECISION,
  score       DOUBLE PRECISION,
  max_score   DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS idx_attempts_user ON attempts(user_id);
CREATE INDEX IF NOT EXISTS idx_attempts_submitted ON attempts(user_id, submitted DESC);

CREATE TABLE IF NOT EXISTS attempt_questions (
  attempt_id  INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
  question_id INTEGER NOT NULL REFERENCES questions(id),
  response    JSONB,
  correct     BOOLEAN,
  score       DOUBLE PRECISION,
  PRIMARY KEY (attempt_id, question_id)
);

CREATE TABLE IF NOT EXISTS revision (
  user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
  stage       INTEGER NOT NULL CHECK (stage >= 0),
  due         DOUBLE PRECISION NOT NULL,
  PRIMARY KEY (user_id, question_id)
);
CREATE INDEX IF NOT EXISTS idx_revision_due ON revision(user_id, due);
"""

QUESTIONS = Path(__file__).with_name("questions.json")

_pool: ConnectionPool | None = None


def database_url() -> str:
    """Return a PostgreSQL connection URL.

    Supports:
      DATABASE_URL=postgresql://user:pass@host:5432/dbname
      or individual GATE_PG_* variables.
    """
    url = os.environ.get("DATABASE_URL")
    if url:
        # Render / Heroku sometimes give postgres:// — normalise
        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://") :]
        return url

    host = os.environ.get("GATE_PG_HOST", "localhost")
    port = os.environ.get("GATE_PG_PORT", "5432")
    user = os.environ.get("GATE_PG_USER", "gate")
    password = os.environ.get("GATE_PG_PASSWORD", "gate")
    dbname = os.environ.get("GATE_PG_DB", "gate")
    return f"postgresql://{user}:{password}@{host}:{port}/{dbname}"


def get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            conninfo=database_url(),
            min_size=1,
            max_size=10,
            kwargs={"row_factory": dict_row, "autocommit": False},
            open=True,
        )
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def connect() -> Generator[Connection, None, None]:
    """Borrow a connection from the pool and commit/rollback automatically."""
    pool = get_pool()
    with pool.connection() as conn:
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def init_db() -> None:
    """Create schema and seed questions (idempotent)."""
    with connect() as conn:
        conn.execute(SCHEMA)
        for q in json.loads(QUESTIONS.read_text()):
            conn.execute(
                """
                INSERT INTO questions
                    (topic, type, marks, text, options, answer, explanation)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (text) DO NOTHING
                """,
                (
                    q["topic"],
                    q["type"],
                    q["marks"],
                    q["text"],
                    json.dumps(q.get("options", [])),
                    json.dumps(q["answer"]),
                    q["explanation"],
                ),
            )


def execute(conn: Connection, sql: str, params: Any = None):
    """Thin helper so call sites stay readable."""
    return conn.execute(sql, params)
