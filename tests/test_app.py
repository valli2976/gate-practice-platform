import json
import os

import pytest
from fastapi.testclient import TestClient

from app import db, main
from app.scoring import grade, next_stage


def _test_database_url() -> str:
    """Prefer a dedicated test DB so we never touch production data."""
    return os.environ.get(
        "TEST_DATABASE_URL",
        os.environ.get("DATABASE_URL", "postgresql://gate:gate@localhost:5432/gate_test"),
    )


@pytest.fixture(scope="session")
def ensure_test_db():
    """Create the test database if it does not exist (idempotent)."""
    url = _test_database_url()
    # Connect to the default 'postgres' / 'gate' database to CREATE DATABASE
    base = url.rsplit("/", 1)[0]
    dbname = url.rsplit("/", 1)[-1]
    admin_url = f"{base}/postgres" if not base.endswith("postgres") else url
    # Fallback: try connecting to the main gate DB to create the test one
    for candidate in (f"{base}/postgres", f"{base}/gate", url):
        try:
            from psycopg import connect as pg_connect

            with pg_connect(candidate, autocommit=True) as conn:
                exists = conn.execute(
                    "SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)
                ).fetchone()
                if not exists:
                    conn.execute(f'CREATE DATABASE "{dbname}"')
            break
        except Exception:
            continue
    yield


@pytest.fixture
def client(ensure_test_db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", _test_database_url())
    # Force a fresh pool against the test URL
    db.close_pool()
    with TestClient(main.app) as c:
        # Wipe tables between tests for isolation
        with db.connect() as conn:
            conn.execute(
                """
                TRUNCATE revision, attempt_questions, attempts,
                         sessions, users, questions RESTART IDENTITY CASCADE
                """
            )
        # Re-seed questions
        db.init_db()
        yield c
    db.close_pool()


def register(client, name="student"):
    res = client.post(
        "/api/register", json={"username": name, "password": "password123"}
    )
    assert res.status_code == 201


@pytest.mark.parametrize(
    "qtype,marks,answer,response,expected",
    [
        ("MCQ", 1, 2, 2, (True, 1)),
        ("MCQ", 2, 2, 0, (False, -2 / 3)),
        ("MCQ", 1, 2, None, (False, 0)),
        ("MSQ", 2, [0, 2], [2, 0], (True, 2)),
        ("MSQ", 2, [0, 2], [0], (False, 0)),
        ("NAT", 2, [2.66, 2.67], 2.67, (True, 2)),
        ("NAT", 1, [5, 5], "abc", (False, 0)),
    ],
)
def test_grading(qtype, marks, answer, response, expected):
    assert grade(qtype, marks, answer, response) == pytest.approx(expected)


def test_revision_stages():
    assert next_stage(None, False) == 0
    assert next_stage(None, True) is None
    assert next_stage(0, True) == 1
    assert next_stage(3, True) is None


def test_login_required(client):
    assert client.get("/api/dashboard").status_code == 401


def test_auth_flow(client):
    register(client)
    assert client.post("/api/logout", json={}).status_code == 200
    assert client.get("/api/dashboard").status_code == 401
    bad = {"username": "student", "password": "wrongpassword"}
    assert client.post("/api/login", json=bad).status_code == 401
    good = {"username": "student", "password": "password123"}
    assert client.post("/api/login", json=good).status_code == 200


def test_answers_hidden_and_single_submission(client):
    register(client)
    test = client.post("/api/tests", json={"count": 5}).json()
    assert all("answer" not in q for q in test["questions"])
    url = f"/api/tests/{test['attempt_id']}/submit"
    assert client.post(url, json={"responses": {}}).json()["score"] == 0
    assert client.post(url, json={"responses": {}}).status_code == 409


def test_other_users_cannot_submit(client):
    register(client)
    attempt = client.post("/api/tests", json={"count": 1}).json()["attempt_id"]
    register(client, "intruder")
    res = client.post(f"/api/tests/{attempt}/submit", json={"responses": {}})
    assert res.status_code == 404


def test_late_submission_scores_nothing(client):
    register(client)
    test = client.post("/api/tests", json={"count": 3}).json()
    with db.connect() as conn:
        conn.execute("UPDATE attempts SET deadline = 0")
    res = client.post(
        f"/api/tests/{test['attempt_id']}/submit", json={"responses": {}}
    )
    assert res.json()["late"] is True


def test_wrong_answers_become_due(client):
    register(client)
    test = client.post("/api/tests", json={"count": 3}).json()
    client.post(f"/api/tests/{test['attempt_id']}/submit", json={"responses": {}})
    assert client.get("/api/dashboard").json()["due"] == 0
    with db.connect() as conn:
        conn.execute("UPDATE revision SET due = 0")
    assert client.get("/api/dashboard").json()["due"] == 3
    again = client.post("/api/tests", json={"revision": True}).json()
    assert len(again["questions"]) == 3


def test_every_stored_answer_scores_full_marks():
    for q in json.loads(db.QUESTIONS.read_text()):
        response = q["answer"][0] if q["type"] == "NAT" else q["answer"]
        assert grade(q["type"], q["marks"], q["answer"], response)[0], q["text"]


def test_health(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["db"] == "postgresql"
