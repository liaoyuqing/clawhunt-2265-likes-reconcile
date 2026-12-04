"""FastAPI 应用入口。"""
from __future__ import annotations

from fastapi import FastAPI, Response
from sqlalchemy import text

from app import rate_limit
from app.db import SessionLocal
from app.routers import likes

app = FastAPI(title="Member post likes API", version="1.0.0")
app.include_router(likes.router, prefix="/api/mini")


@app.get("/healthz")
def healthz(response: Response) -> dict[str, str]:
    database = "ok"
    redis_state = "ok"
    session = SessionLocal()
    try:
        session.execute(text("SELECT 1"))
    except Exception:
        database = "down"
    finally:
        session.close()
    try:
        rate_limit.ping()
    except Exception:
        redis_state = "down"
    if database != "ok" or redis_state != "ok":
        response.status_code = 503
        return {"status": "degraded", "database": database, "redis": redis_state}
    return {"status": "ok", "database": database, "redis": redis_state}
