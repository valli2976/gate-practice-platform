import pytest
from fastapi.testclient import TestClient

from app import db, main
from app.scoring import grade, next_stage


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("GATE_DB", str(tmp_path / "test.db"))
    with TestClient(main.app) as c:
        yield c


def register(client, name="student"):
    res = client.post("/api/register", json={"username": name, "password": "password123"})
    assert res.status_code == 201


@pytest.mark.parametrize("qtype,marks,answer,response,expected", [
    ("MCQ", 1, 2, 2, (True, 1)),
    ("MCQ", 2, 2, 0, (False, -2 / 3)),
    ("MCQ", 1, 2, None, (False, 0)),
    ("MSQ", 2, [0, 2], [2, 0], (True, 2)),
    ("MSQ", 2, [0, 2], [0], (False, 0)),
    ("NAT", 2, [2.66, 2.67], 2.67, (True, 2)),
    ("NAT", 1, [5, 5], "abc", (False, 0)),
])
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
        conn.execute("UPDATE attempts SET deadline=0")
    res = client.post(f"/api/tests/{test['attempt_id']}/submit", json={"responses": {}})
    assert res.json()["late"] is True


def test_wrong_answers_become_due(client):
    register(client)
    test = client.post("/api/tests", json={"count": 3}).json()
    client.post(f"/api/tests/{test['attempt_id']}/submit", json={"responses": {}})
    assert client.get("/api/dashboard").json()["due"] == 0
    with db.connect() as conn:
        conn.execute("UPDATE revision SET due=0")
    assert client.get("/api/dashboard").json()["due"] == 3
    again = client.post("/api/tests", json={"revision": True}).json()
    assert len(again["questions"]) == 3


def test_every_stored_answer_scores_full_marks(client):
    import json
    for q in json.loads(db.QUESTIONS.read_text()):
        response = q["answer"][0] if q["type"] == "NAT" else q["answer"]
        assert grade(q["type"], q["marks"], q["answer"], response)[0], q["text"]
