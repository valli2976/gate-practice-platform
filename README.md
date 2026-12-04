# GATE Practice Platform


A web app for timed GATE CSE practice with topic-wise analytics and spaced revision.

## Live Demo
[Try the app](https://gate-practice-platform.onrender.com/)

<img width="959" height="532" alt="image" src="https://github.com/user-attachments/assets/210ee32d-fdcd-45dd-a415-add03a4f7a87" />



## Features
- Timed tests (MCQ, MSQ, NAT), with the deadline enforced on the server
- GATE-style marking, including negative marks for wrong MCQs
- Accuracy by topic, weakest first, and recent score history
- Missed questions come back for revision after 1, 3, 7 and 14 days
- Accounts with scrypt password hashing and HttpOnly, SameSite=Strict session cookies

## Tech stack
Python, FastAPI, SQLite, HTML/CSS/JavaScript, pytest, Docker, GitHub Actions

## Run locally (Python 3.10+)
```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
```
Open http://127.0.0.1:8000 and register an account.

## Tests
```bash
python -m pytest -q
```

## Docker
```bash
docker build -t gate-practice .
docker run -p 8000:8000 -v gate-data:/data gate-practice
```

## Architecture
```
Browser (vanilla JS) --JSON--> FastAPI (auth, tests, scoring) --> SQLite
```

## Add questions
Append to `app/questions.json` and restart. `answer` is an option index (MCQ),
a list of indexes (MSQ) or a `[low, high]` range (NAT). New question text is
inserted; editing an existing entry does not update the database.

The bundled questions are short practice items, not previous GATE papers.

## Limitations and future work
- No login rate limiting yet; add it before public deployment
- Set `COOKIE_SECURE=1` when serving over HTTPS
- Small question bank; no admin interface
- SQLite suits a single server; use PostgreSQL to scale
