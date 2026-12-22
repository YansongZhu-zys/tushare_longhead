from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from starlette.exceptions import HTTPException as StarletteHTTPException

from .bus import bus
from .config import BASE_DIR, now_iso
from .db import init_db, session_scope, set_setting
from .models import User
from .routers import content, market, ops, research
from .services.runtime import reset_stale_job_runs, runtime

logger = logging.getLogger("ashare.main")
WEB_DIST = BASE_DIR / "web" / "dist"


def _bootstrap() -> None:
    init_db()
    from .seed import seed_all

    with session_scope() as db:
        if (db.scalar(select(func.count(User.id))) or 0) == 0:
            seed_all(db)
            db.commit()
        set_setting(db, "service_started_at", now_iso(), "system")


@asynccontextmanager
async def lifespan(app: FastAPI):
    _bootstrap()
    reset_stale_job_runs()
    bus.bind_loop(asyncio.get_running_loop())
    runtime.start()
    logger.info("Ashare agent MVP started")
    try:
        yield
    finally:
        runtime.stop()


app = FastAPI(title="乘极 · A 股实时研判 Agent", version="1.0.0-mvp", lifespan=lifespan,
              docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")


def _error_response(status_code: int, detail, headers: dict | None = None) -> JSONResponse:
    if isinstance(detail, dict):
        code = detail.get("code") or "ERROR"
        message = detail.get("message") or str(detail)
    else:
        code = {400: "BAD_REQUEST", 401: "UNAUTHENTICATED", 403: "FORBIDDEN", 404: "NOT_FOUND", 409: "CONFLICT", 422: "INVALID_INPUT", 429: "RATE_LIMITED"}.get(status_code, "ERROR")
        message = str(detail)
    return JSONResponse(status_code=status_code, content={"error": {"code": code, "message": message}, "detail": message}, headers=headers)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    return _error_response(exc.status_code, exc.detail, headers=getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errs = exc.errors()[:3]
    msg = "；".join(f"{'.'.join(str(x) for x in e.get('loc', []))}: {e.get('msg', '')}" for e in errs) or "请求参数校验失败"
    return JSONResponse(status_code=422, content={"error": {"code": "VALIDATION_ERROR", "message": msg}, "detail": msg})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    msg = f"服务器内部错误：{type(exc).__name__}"
    return JSONResponse(status_code=500, content={"error": {"code": "INTERNAL_ERROR", "message": msg}, "detail": msg})


@app.get("/api/v1/health")
def health():
    return {"ok": True, "service": "ashare-agent-mvp", "version": "1.0.0-mvp", "time": now_iso(), "sse_clients": bus.connection_count}


app.include_router(market.router, prefix="/api/v1", tags=["market"])
app.include_router(content.router, prefix="/api/v1", tags=["content"])
app.include_router(research.router, prefix="/api/v1", tags=["research"])
app.include_router(ops.router, prefix="/api/v1", tags=["ops"])


# ---------------- static SPA hosting (frontend build) ----------------
if WEB_DIST.exists():
    if (WEB_DIST / "assets").exists():
        app.mount("/assets", StaticFiles(directory=str(WEB_DIST / "assets")), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "接口不存在"})
        target = WEB_DIST / full_path
        if full_path and target.is_file() and WEB_DIST in target.resolve().parents:
            return FileResponse(str(target))
        index = WEB_DIST / "index.html"
        if index.exists():
            return FileResponse(str(index), headers={"Cache-Control": "no-cache"})
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "前端尚未构建"})

else:

    @app.get("/", include_in_schema=False)
    def root_placeholder():
        return JSONResponse({"ok": True, "message": "后端已启动；前端尚未构建（web/dist 不存在）。请参考 README 执行前端构建。", "api": "/api/v1/health", "docs": "/api/docs"})
