import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
  salt BLOB NOT NULL, pw_hash BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
  expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS questions(
  id INTEGER PRIMARY KEY, topic TEXT NOT NULL, type TEXT NOT NULL,
  marks INTEGER NOT NULL, text TEXT UNIQUE NOT NULL, options TEXT NOT NULL,
  answer TEXT NOT NULL, explanation TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS attempts(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
  started REAL NOT NULL, deadline REAL NOT NULL, submitted REAL,
  score REAL, max_score REAL);
CREATE TABLE IF NOT EXISTS attempt_questions(
  attempt_id INTEGER NOT NULL REFERENCES attempts(id),
  question_id INTEGER NOT NULL REFERENCES questions(id),
  response TEXT, correct INTEGER, score REAL,
  PRIMARY KEY(attempt_id, question_id));
CREATE TABLE IF NOT EXISTS revision(
  user_id INTEGER NOT NULL, question_id INTEGER NOT NULL,
  stage INTEGER NOT NULL, due REAL NOT NULL,
  PRIMARY KEY(user_id, question_id));
"""

QUESTIONS = Path(__file__).with_name("questions.json")


def db_path() -> str:
    return os.environ.get("GATE_DB", "gate.db")


@contextmanager
def connect():
    conn = sqlite3.connect(db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        for q in json.loads(QUESTIONS.read_text()):
            conn.execute(
                "INSERT OR IGNORE INTO questions"
                "(topic,type,marks,text,options,answer,explanation) VALUES(?,?,?,?,?,?,?)",
                (q["topic"], q["type"], q["marks"], q["text"],
                 json.dumps(q.get("options", [])), json.dumps(q["answer"]),
                 q["explanation"]),
            )
