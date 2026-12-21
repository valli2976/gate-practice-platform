# GATE Practice Platform

A web app for timed GATE CSE practice with topic-wise analytics and spaced revision.
**Now powered by PostgreSQL** for concurrent users, proper connection pooling, and production readiness.

## Live Demo

[Try the app](https://gate-practice-platform.onrender.com/)  
*(original SQLite deployment — this branch uses PostgreSQL)*

## Features

- Timed tests (MCQ, MSQ, NAT), with the deadline enforced on the server
- GATE-style marking, including negative marks for wrong MCQs
- Accuracy by topic, weakest first, and recent score history
- Missed questions come back for revision after 1, 3, 7 and 14 days
- Accounts with scrypt password hashing and HttpOnly, SameSite=Strict session cookies
- **PostgreSQL** backend with connection pooling (`psycopg_pool`)
- JSONB storage for answers/options, indexes on hot paths
- `/api/health` endpoint for readiness probes
- Docker Compose (app + Postgres 16)

## Tech stack

Python 3.12 · FastAPI · **PostgreSQL 16** · psycopg 3 (binary + pool) · HTML/CSS/JavaScript · pytest · Docker · GitHub Actions

## Quick start with Docker Compose (recommended)

```bash
docker compose up --build
```

Open http://127.0.0.1:8000 and register an account.

The Compose file starts:

| Service | Port | Notes |
|---------|------|-------|
| `db`    | 5432 | Postgres 16, user/password/db = `gate` |
| `app`   | 8000 | FastAPI app, waits for DB healthy |

Data is persisted in the `pgdata` volume.

## Run locally (Python 3.10+)

1. Start PostgreSQL (any of these):

   ```bash
   # Docker only for the DB
   docker run -d --name gate-pg \
     -e POSTGRES_USER=gate -e POSTGRES_PASSWORD=gate -e POSTGRES_DB=gate \
     -p 5432:5432 postgres:16-alpine
   ```

   or use a local install / managed service.

2. Configure the connection (copy `.env.example`):

   ```bash
   export DATABASE_URL=postgresql://gate:gate@localhost:5432/gate
   ```

3. Install & run:

   ```bash
   python -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -r requirements-dev.txt
   uvicorn app.main:app --reload
   ```

## Tests

Tests expect a reachable PostgreSQL instance. The CI job spins one up automatically.

```bash
# Using the same credentials as docker-compose
export DATABASE_URL=postgresql://gate:gate@localhost:5432/gate_test
python -m pytest -q
```

## Environment variables

| Variable | Description | Default |
|----------|-------------|---------|
| `DATABASE_URL` | Full Postgres URL (`postgresql://…`) | built from `GATE_PG_*` |
| `GATE_PG_HOST` | Host | `localhost` |
| `GATE_PG_PORT` | Port | `5432` |
| `GATE_PG_USER` | User | `gate` |
| `GATE_PG_PASSWORD` | Password | `gate` |
| `GATE_PG_DB` | Database name | `gate` |
| `COOKIE_SECURE` | Set to `1` behind HTTPS | unset |

## Architecture

```
Browser (vanilla JS) --JSON--> FastAPI (auth, tests, scoring)
                                    │
                                    ▼
                            psycopg ConnectionPool
                                    │
                                    ▼
                              PostgreSQL 16
```

## Add questions

Append to `app/questions.json` and restart (or call `init_db()`).  
`answer` is an option index (MCQ), a list of indexes (MSQ) or a `[low, high]` range (NAT).  
New question text is inserted; existing rows are left untouched (`ON CONFLICT DO NOTHING`).

The bundled questions are short practice items, not previous GATE papers.

## What changed from the SQLite version

- Full migration to PostgreSQL with `psycopg` 3 + connection pool
- Schema uses `SERIAL`, `JSONB`, proper foreign keys + indexes
- `FOR UPDATE` row locking on test submission (prevents double-submit races)
- `ON CONFLICT` for revision upserts
- Docker Compose for one-command local stack
- Health endpoint and CI service container
- Ready for horizontal scaling / managed Postgres (Neon, RDS, Render, etc.)

## Limitations and future work

- No login rate limiting yet; add it before public deployment
- Set `COOKIE_SECURE=1` when serving over HTTPS
- Small question bank; no admin interface
- Consider Alembic migrations for production schema evolution
