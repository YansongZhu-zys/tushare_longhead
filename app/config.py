from __future__ import annotations

import base64
import hashlib
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from cryptography.fernet import Fernet, InvalidToken

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Load local .env without overriding process environment."""
    env_file = BASE_DIR / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv()

APP_ENV = os.getenv("APP_ENV", "development")
DATA_MODE_DEFAULT = os.getenv("DATA_MODE", "demo")
AUTO_DEMO_LOGIN = os.getenv("AUTO_DEMO_LOGIN", "true").lower() == "true"
TZ_NAME = "Asia/Shanghai"
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data_live")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DATA_DIR / 'ashare.db'}")
SECRET_KEY = os.getenv("SECRET_KEY", "ashare-agent-dev-secret-key-change-in-production")
APP_ENCRYPTION_KEY = os.getenv("APP_ENCRYPTION_KEY", "")
SESSION_TTL_MINUTES = int(os.getenv("SESSION_TTL_MINUTES", "480"))
DEMO_TICK_SECONDS = float(os.getenv("DEMO_TICK_SECONDS", "4"))
SCHEDULER_ENABLED = os.getenv("SCHEDULER_ENABLED", "true").lower() == "true"
AI_ENABLED = os.getenv("AI_ENABLED", "true").lower() == "true"
AI_DAILY_BUDGET_USD = float(os.getenv("AI_DAILY_BUDGET_USD", "20"))
DEMO_ALLOW_EXTERNAL_AI = os.getenv("DEMO_ALLOW_EXTERNAL_AI", "false").lower() == "true"
TUSHARE_ENABLED = os.getenv("TUSHARE_ENABLED", "true").lower() == "true"
TUSHARE_TOKEN = os.getenv("TUSHARE_TOKEN", "")
TUSHARE_API_URL = os.getenv("TUSHARE_API_URL", "https://api.tushare.pro")
TENCENT_ENABLED = os.getenv("TENCENT_ENABLED", "true").lower() == "true"
EASTMONEY_ENABLED = os.getenv("EASTMONEY_ENABLED", "true").lower() == "true"
TUSHARE_MCP_ENABLED = os.getenv("TUSHARE_MCP_ENABLED", "true").lower() == "true"
TUSHARE_MCP_URL = os.getenv("TUSHARE_MCP_URL", "https://api.tushare.pro/mcp/")
TUSHARE_MCP_TOKEN = os.getenv("TUSHARE_MCP_TOKEN", "")
TUSHARE_MCP_TIMEOUT_S = float(os.getenv("TUSHARE_MCP_TIMEOUT_S", "20"))

BJ_TZ = timezone(timedelta(hours=8))


def now_bj() -> datetime:
    return datetime.now(BJ_TZ)


def now_iso() -> str:
    return now_bj().isoformat(timespec="seconds")


def today_str() -> str:
    return now_bj().strftime("%Y-%m-%d")


def compact_date(value: str) -> str:
    return value.replace("-", "")


def iso_date(value: str) -> str:
    v = value.replace("-", "")
    return f"{v[:4]}-{v[4:6]}-{v[6:8]}" if len(v) == 8 else value


def _fernet() -> Fernet:
    material = APP_ENCRYPTION_KEY or SECRET_KEY
    key = base64.urlsafe_b64encode(hashlib.sha256(material.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_secret(value: str) -> str:
    if not value:
        return ""
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str) -> str:
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return ""


def mask_secret(value: str, visible: int = 4) -> str:
    if not value:
        return ""
    if len(value) <= visible:
        return "•" * len(value)
    return "•" * 8 + value[-visible:]


def redact_url(url: str) -> str:
    """Remove token/key-like query values and userinfo from URLs before display/logging."""
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        netloc = parts.hostname or ""
        if parts.port:
            netloc += f":{parts.port}"
        query = []
        for k, v in parse_qsl(parts.query, keep_blank_values=True):
            if any(s in k.lower() for s in ("token", "key", "secret", "password", "auth")):
                query.append((k, "***"))
            else:
                query.append((k, v))
        return urlunsplit((parts.scheme, netloc, parts.path, urlencode(query), ""))
    except Exception:
        return "***"


def mcp_effective_url() -> str:
    """Build the MCP endpoint URL at runtime. Never persist or log the returned value."""
    raw = TUSHARE_MCP_URL.strip()
    if TUSHARE_MCP_TOKEN and "token=" not in raw:
        sep = "&" if "?" in raw else "?"
        raw = f"{raw}{sep}{urlencode({'token': TUSHARE_MCP_TOKEN})}"
    return raw


def mcp_public_url() -> str:
    return redact_url(TUSHARE_MCP_URL)


def redact_text(text: str) -> str:
    """Best-effort redaction for error strings / logs."""
    if not text:
        return ""
    import re

    out = re.sub(r"(token|api_key|apikey|secret|password)=([^&\s\"']+)", r"\1=***", text, flags=re.I)
    out = re.sub(r"sk-[A-Za-z0-9_\-]{8,}", "sk-***", out)
    out = re.sub(r"Bearer\s+[A-Za-z0-9._\-]+", "Bearer ***", out, flags=re.I)
    for secret in (TUSHARE_TOKEN, TUSHARE_MCP_TOKEN):
        if secret and len(secret) >= 8:
            out = out.replace(secret, "***")
    return out
