"""Local account provisioning, password hashing and revocable browser sessions."""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import getpass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
from time import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

COOKIE = "nexus_session"
SESSION_SECONDS = 8 * 3600
ITERATIONS = 600000
ROLES = frozenset({"admin", "operator", "reviewer", "viewer"})
USERNAME = re.compile(r"[a-z][a-z0-9_.-]{2,31}", re.ASCII)


@dataclass(frozen=True)
class Principal:
    username: str
    role: str

    @property
    def actor(self):
        return "user:" + self.username

    def permit(self, action):
        allowed = {"admin": {"create", "request", "start", "approve", "cancel", "close"},
                   "operator": {"create", "request", "start", "cancel", "close"},
                   "reviewer": {"approve", "cancel"},
                   "viewer": set()}
        if action not in allowed.get(self.role, set()):
            raise HTTPException(403, "Permission denied")


def protect_write(request: Request):
    if request.headers.get("x-nexus-local") != "1":
        raise HTTPException(403, "Local write header required")
    origin = request.headers.get("origin")
    if origin is not None and origin != "http://" + request.headers.get("host", ""):
        raise HTTPException(403, "Cross-origin write denied")
    if request.headers.get("sec-fetch-site") not in (None, "same-origin", "none"):
        raise HTTPException(403, "Cross-site write denied")
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON required")


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)


def token_hash(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class AuthStore:
    def __init__(self, path, *, clock=time):
        self.path = Path(path)
        self.clock = clock

    @contextmanager
    def transaction(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                conn.execute("""CREATE TABLE users (
                    username TEXT PRIMARY KEY, role TEXT NOT NULL, salt BLOB NOT NULL, digest BLOB NOT NULL
                )""")
                conn.execute("""CREATE TABLE sessions (
                    digest TEXT PRIMARY KEY, username TEXT NOT NULL REFERENCES users(username) ON DELETE CASCADE,
                    expires REAL NOT NULL, created REAL NOT NULL
                )""")
                conn.execute("CREATE INDEX sessions_user ON sessions(username,created)")
                conn.execute("CREATE TABLE login_failures (at REAL NOT NULL)")
                conn.execute("PRAGMA user_version=1")
            elif version != 1:
                raise sqlite3.DatabaseError("Unsupported authentication schema")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def set_user(self, username, role, password):
        if not USERNAME.fullmatch(username) or role not in ROLES:
            raise ValueError("Invalid username or role")
        if not 12 <= len(password) <= 128 or len(password.encode("utf-8")) > 512:
            raise ValueError("Use a password of 12–128 characters (maximum 512 UTF-8 bytes)")
        salt = secrets.token_bytes(32)
        digest = password_hash(password, salt)
        with self.transaction() as conn:
            conn.execute("""INSERT INTO users VALUES(?,?,?,?) ON CONFLICT(username) DO UPDATE SET
                         role=excluded.role,salt=excluded.salt,digest=excluded.digest""",
                         (username, role, salt, digest))
            conn.execute("DELETE FROM sessions WHERE username=?", (username,))

    def login(self, username, password):
        if not isinstance(username, str) or not isinstance(password, str):
            return "invalid", None
        if not USERNAME.fullmatch(username) or not 1 <= len(password) <= 128:
            return "invalid", None
        try:
            if len(password.encode("utf-8")) > 512:
                return "invalid", None
        except UnicodeError:
            return "invalid", None
        with self.transaction() as conn:
            now = self.clock()
            conn.execute("DELETE FROM login_failures WHERE at<=?", (now - 60,))
            if conn.execute("SELECT COUNT(*) FROM login_failures").fetchone()[0] >= 5:
                return "limited", None
            row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
            calculated = password_hash(password, row["salt"] if row else bytes(32))
            valid = hmac.compare_digest(calculated, row["digest"] if row else bytes(32))
            if not row or not valid:
                conn.execute("INSERT INTO login_failures VALUES(?)", (now,))
                return "invalid", None
            conn.execute("DELETE FROM sessions WHERE expires<=?", (now,))
            # Keep at most five sessions per account, including this new one.
            conn.execute("""DELETE FROM sessions WHERE username=? AND digest NOT IN
                         (SELECT digest FROM sessions WHERE username=? ORDER BY created DESC,digest DESC LIMIT 4)""",
                         (username, username))
            token = secrets.token_urlsafe(32)
            conn.execute("INSERT INTO sessions VALUES(?,?,?,?)",
                         (token_hash(token), username, now + SESSION_SECONDS, now))
            return "ok", token

    def resolve(self, token):
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            return None
        with self.transaction() as conn:
            row = conn.execute("""SELECT u.username,u.role FROM sessions s JOIN users u ON u.username=s.username
                                WHERE s.digest=? AND s.expires>?""", (token_hash(token), self.clock())).fetchone()
            return Principal(row["username"], row["role"]) if row else None

    def revoke(self, token):
        if isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            with self.transaction() as conn:
                conn.execute("DELETE FROM sessions WHERE digest=?", (token_hash(token),))

    def require(self, request: Request):
        try:
            principal = self.resolve(request.cookies.get(COOKIE))
        except (sqlite3.Error, OSError):
            raise HTTPException(503, "Authentication storage unavailable") from None
        if principal is None:
            raise HTTPException(401, "Sign in required")
        return principal


def default_auth():
    root = Path(os.getenv("NEXUS_DATA_DIR", str(Path(__file__).resolve().parent.parent / "data")))
    return AuthStore(root / "auth.sqlite3")


def auth_router(store):
    router = APIRouter(prefix="/api/auth")

    @router.get("/me")
    def me(principal: Principal = Depends(store.require)):
        return {"username": principal.username, "role": principal.role}

    @router.post("/login", dependencies=[Depends(protect_write)])
    async def login(request: Request, response: Response):
        # Parse bounded input ourselves so validation errors never echo passwords.
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 4096:
                raise HTTPException(413, "Login payload too large")
            raw.extend(chunk)
        try:
            data = json.loads(raw)
            if not isinstance(data, dict) or set(data) != {"username", "password"}:
                raise ValueError()
        except (ValueError, UnicodeError):
            raise HTTPException(400, "Invalid login payload") from None
        try:
            status, token = await run_in_threadpool(store.login, data["username"], data["password"])
        except (sqlite3.Error, OSError):
            raise HTTPException(503, "Authentication storage unavailable") from None
        if status == "limited":
            raise HTTPException(429, "Too many login attempts; try again in one minute",
                                headers={"Retry-After": "60"})
        if status != "ok":
            raise HTTPException(401, "Invalid credentials")
        # A local HTTP preview, not HTTPS production. Cookies never enter JS storage.
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
                            samesite="strict", secure=False, path="/")
        return {"status": "signed_in"}

    @router.post("/logout", dependencies=[Depends(protect_write)])
    def logout(request: Request, response: Response):
        try:
            store.revoke(request.cookies.get(COOKIE))
        except (sqlite3.Error, OSError):
            raise HTTPException(503, "Authentication storage unavailable") from None
        response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict")
        return {"status": "signed_out"}

    return router


def main():
    parser = argparse.ArgumentParser(description="Provision or reset a local NEXUS account")
    parser.add_argument("command", choices=["set-user"])
    parser.add_argument("username")
    parser.add_argument("--role", required=True, choices=sorted(ROLES))
    args = parser.parse_args()
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Confirm password: "):
        parser.error("Passwords do not match")
    try:
        default_auth().set_user(args.username, args.role, password)
    except (ValueError, UnicodeError) as error:
        parser.error(str(error))
    print("Local account saved; previous sessions revoked.")


if __name__ == "__main__":
    main()
