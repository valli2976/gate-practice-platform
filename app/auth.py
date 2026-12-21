import hashlib
import hmac
import os
import secrets
import time

from fastapi import HTTPException, Request

from .db import connect

COOKIE = "session"
SESSION_SECONDS = 7 * 24 * 3600


def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def new_salt() -> bytes:
    return os.urandom(16)


def verify(password: str, salt: bytes, expected: bytes) -> bool:
    return hmac.compare_digest(hash_password(password, salt), expected)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(conn, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, expires) VALUES (%s, %s, %s)",
        (_digest(token), user_id, time.time() + SESSION_SECONDS),
    )
    return token


def delete_session(conn, token: str) -> None:
    if not token:
        return
    conn.execute("DELETE FROM sessions WHERE token_hash = %s", (_digest(token),))


def current_user(request: Request) -> int:
    token = request.cookies.get(COOKIE)
    if token:
        with connect() as conn:
            row = conn.execute(
                "SELECT user_id FROM sessions WHERE token_hash = %s AND expires > %s",
                (_digest(token), time.time()),
            ).fetchone()
        if row:
            return row["user_id"]
    raise HTTPException(401, "Please log in")
