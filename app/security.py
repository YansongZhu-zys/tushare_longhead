from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import SESSION_TTL_MINUTES, now_bj, now_iso
from .db import add_audit, get_db
from .models import User, UserSession

SESSION_COOKIE = "ashare_session"
GUEST_COOKIE = "ashare_guest"

ROLE_LABELS = {"admin": "管理员", "analyst": "研究员", "viewer": "观察者"}

PERMISSIONS = {
    "admin": [
        "market:read", "news:read", "strategy:read", "research:read", "jobs:read",
        "watchlist:write", "alerts:ack", "backtest:create", "experiment:create",
        "causal:review", "strategy:approve", "strategy:activate", "strategy:rollback",
        "jobs:manage", "backfill:manage", "rules:manage", "settings:manage",
        "ai:manage", "users:manage", "datasource:manage", "mcp:manage", "mode:switch",
        "ai:run", "demo:manage",
    ],
    "analyst": [
        "market:read", "news:read", "strategy:read", "research:read", "jobs:read",
        "watchlist:write", "alerts:ack", "backtest:create", "experiment:create",
        "causal:review", "ai:run",
    ],
    "viewer": ["market:read", "news:read", "strategy:read", "research:read", "jobs:read"],
}


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()
    return f"pbkdf2_sha256${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, expected = stored.split("$", 2)
    except ValueError:
        return False
    actual = hash_password(password, salt).split("$", 2)[2]
    return hmac.compare_digest(actual, expected)


def create_session(db: Session, user: User) -> str:
    token = secrets.token_urlsafe(32)
    expires = (now_bj() + timedelta(minutes=SESSION_TTL_MINUTES)).isoformat(timespec="seconds")
    db.add(UserSession(token=token, user_id=user.id, expires_at=expires))
    user.last_login = now_iso()
    db.commit()
    return token


def user_to_dict(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "role_label": ROLE_LABELS.get(user.role, user.role),
        "permissions": PERMISSIONS.get(user.role, []),
        "enabled": user.enabled,
        "last_login": user.last_login,
    }


def _user_from_request(db: Session, request: Request) -> User | None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        sess = db.get(UserSession, token)
        if sess:
            try:
                expired = sess.expires_at < now_iso()
            except Exception:
                expired = True
            if not expired:
                user = db.get(User, sess.user_id)
                if user and user.enabled:
                    return user
    return None


def resolve_user(db: Session, request: Request) -> User | None:
    user = _user_from_request(db, request)
    if user:
        return user
    return None


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = _user_from_request(db, request)
    if user:
        return user
    # In demo mode an explicit auto-login makes the showcase immediately usable.
    # The login page still allows switching to analyst/viewer accounts, and RBAC is enforced on every write.
    if request.cookies.get(GUEST_COOKIE) != "1":
        from .config import AUTO_DEMO_LOGIN

        if AUTO_DEMO_LOGIN:
            admin = db.scalar(select(User).where(User.username == "admin"))
            if admin and admin.enabled:
                return admin
    raise HTTPException(status_code=401, detail={"code": "UNAUTHENTICATED", "message": "请先登录"})


def require_permission(permission: str):
    def checker(user: User = Depends(get_current_user)) -> User:
        if permission not in PERMISSIONS.get(user.role, []):
            raise HTTPException(
                status_code=403,
                detail={"code": "FORBIDDEN", "message": f"当前角色（{ROLE_LABELS.get(user.role, user.role)}）无权执行此操作"},
            )
        return user

    return checker


def login(db: Session, username: str, password: str, ip: str = "127.0.0.1") -> tuple[User, str] | None:
    user = db.scalar(select(User).where(User.username == username))
    if not user or not user.enabled or not verify_password(password, user.password_hash):
        add_audit(db, username or "unknown", "anonymous", "auth.login_failed", "user", username, result="failed", ip=ip)
        db.commit()
        return None
    token = create_session(db, user)
    add_audit(db, user.username, user.role, "auth.login", "user", user.username, ip=ip)
    db.commit()
    return user, token
