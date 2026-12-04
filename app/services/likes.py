"""点赞/取消点赞的写路径。"""
from __future__ import annotations

import uuid

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import MemberPost, MemberPostLike


class PostNotFound(Exception):
    """动态不存在、已软删、非 published，或不属于当前站点。"""


def _visible_post(session: Session, post_id: uuid.UUID, site_id: str | None) -> MemberPost | None:
    stmt = select(MemberPost).where(
        MemberPost.id == post_id,
        MemberPost.deleted_at.is_(None),
        MemberPost.status == "published",
    )
    if site_id:
        stmt = stmt.where(MemberPost.site_id == site_id)
    return session.execute(stmt).scalar_one_or_none()


def _current_count(session: Session, post_id: uuid.UUID) -> int:
    return int(session.execute(select(MemberPost.like_count).where(MemberPost.id == post_id)).scalar_one())


def like(session: Session, *, post_id: uuid.UUID, member_id: str, site_id: str | None = None) -> tuple[bool, int]:
    """确保点赞。返回 (liked, 最新 like_count)。重复调用不改变计数。"""
    try:
        post = _visible_post(session, post_id, site_id)
        if post is None:
            raise PostNotFound(str(post_id))

        likes = MemberPostLike.__table__
        set_values = {"deleted_at": None, "updated_at": func.now()}
        stmt = (
            pg_insert(likes)
            .values(
                id=uuid.uuid4(),
                org_id=post.org_id,
                site_id=post.site_id,
                post_id=post.id,
                member_id=member_id,
                created_at=func.now(),
                created_by=member_id,
                updated_at=func.now(),
            )
            .on_conflict_do_update(
                index_elements=[likes.c.post_id, likes.c.member_id],
                set_=set_values,
                where=likes.c.deleted_at.is_not(None),
            )
            .returning(likes.c.id)
        )
        changed = session.execute(stmt).first() is not None
        if changed:
            session.execute(
                update(MemberPost)
                .where(MemberPost.id == post.id)
                .values(like_count=MemberPost.like_count + 1, updated_at=func.now())
            )
        count = _current_count(session, post.id)
        session.commit()
        return True, count
    except Exception:
        session.rollback()
        raise


def unlike(session: Session, *, post_id: uuid.UUID, member_id: str, site_id: str | None = None) -> tuple[bool, int]:
    """确保未点赞。返回 (liked=False, 最新 like_count)。未点赞时调用不改变计数。"""
    try:
        post = _visible_post(session, post_id, site_id)
        if post is None:
            raise PostNotFound(str(post_id))

        row = session.execute(
            update(MemberPostLike)
            .where(
                MemberPostLike.post_id == post.id,
                MemberPostLike.member_id == member_id,
                MemberPostLike.deleted_at.is_(None),
            )
            .values(deleted_at=func.now(), updated_at=func.now())
            .returning(MemberPostLike.id)
        ).first()
        if row is not None:
            session.execute(
                update(MemberPost)
                .where(MemberPost.id == post.id)
                .values(
                    like_count=func.greatest(MemberPost.like_count - 1, 0),
                    updated_at=func.now(),
                )
            )
        count = _current_count(session, post.id)
        session.commit()
        return False, count
    except Exception:
        session.rollback()
        raise
