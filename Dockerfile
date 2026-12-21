FROM python:3.12-slim

WORKDIR /app

# System deps sometimes needed by psycopg binary wheels are already present
# in slim; keep image lean.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

RUN useradd -m runner
USER runner

EXPOSE 8000

# DATABASE_URL must be supplied at runtime (see docker-compose.yml)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
