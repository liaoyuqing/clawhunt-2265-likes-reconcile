"""PUT / DELETE /api/mini/posts/{id}/like。"""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app import rate_limit
from app.db import get_session
from app.deps import current_member_id, current_site_id
from app.schemas import LikeState
from app.services import likes as likes_service
from app.services.likes import PostNotFound

router = APIRouter(tags=["likes"])

MemberId = Annotated[str, Depends(current_member_id)]
SiteId = Annotated[str | None, Depends(current_site_id)]
DbSession = Annotated[Session, Depends(get_session)]


def _rate_headers(decision: rate_limit.Decision) -> dict[str, str]:
    headers = {
        "X-RateLimit-Limit": str(decision.limit),
        "X-RateLimit-Remaining": str(decision.remaining),
        "X-RateLimit-Reset": str(decision.reset_seconds),
    }
    if decision.degraded:
        headers["X-RateLimit-Degraded"] = "1"
    return headers


def _enforce_rate_limit(member_id: str, response: Response) -> None:
    decision = rate_limit.hit(member_id)
    headers = _rate_headers(decision)
    for name, value in headers.items():
        response.headers[name] = value
    if not decision.allowed:
        headers["Retry-After"] = str(decision.reset_seconds)
        raise HTTPException(status_code=429, detail="rate limit exceeded", headers=headers)


@router.put("/posts/{post_id}/like", response_model=LikeState)
def like_post(
    post_id: uuid.UUID,
    response: Response,
    member_id: MemberId,
    site_id: SiteId,
    session: DbSession,
) -> LikeState:
    _enforce_rate_limit(member_id, response)
    try:
        liked, count = likes_service.like(
            session, post_id=post_id, member_id=member_id, site_id=site_id
        )
    except PostNotFound:
        raise HTTPException(status_code=404, detail="post not found") from None
    return LikeState(liked=liked, like_count=count)


@router.delete("/posts/{post_id}/like", response_model=LikeState)
def unlike_post(
    post_id: uuid.UUID,
    response: Response,
    member_id: MemberId,
    site_id: SiteId,
    session: DbSession,
) -> LikeState:
    _enforce_rate_limit(member_id, response)
    try:
        liked, count = likes_service.unlike(
            session, post_id=post_id, member_id=member_id, site_id=site_id
        )
    except PostNotFound:
        raise HTTPException(status_code=404, detail="post not found") from None
    return LikeState(liked=liked, like_count=count)
