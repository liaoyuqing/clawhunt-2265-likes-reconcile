"""AC3：只能对 published 动态点赞；removed / rejected / draft / 软删 / 不存在 一律 404。"""
from __future__ import annotations

import uuid

from sqlalchemy import text

from tests.conftest import get_count, headers, like_rows, new_member
from tools.evidence import record


def _expect_404(client, post_id, site_id, member, db, expected_unreadable: bool = True):
    response = client.put(
        f"/api/mini/posts/{post_id}/like",
        headers=headers(member, site_id),
    )
    assert response.status_code == 404, response.text
    assert response.json().get("detail") == "post not found"
    if expected_unreadable:
        assert like_rows(db, post_id) == (0, 0)
    return response


def test_removed_post_returns_404(client, make_post, db):
    post = make_post(status="removed")
    response = _expect_404(client, post.id, post.site_id, new_member(), db)
    assert post.title not in response.text
    assert get_count(db, post.id) == 0
    record("AC3", "status=removed 点赞返回码", 404, response.status_code)
    record("AC3", "removed 响应体不含动态标题", "不含", "不含" if post.title not in response.text else "含")


def test_rejected_post_returns_404(client, make_post, db):
    post = make_post(status="rejected")
    response = _expect_404(client, post.id, post.site_id, new_member(), db)
    assert post.title not in response.text
    assert get_count(db, post.id) == 0
    record("AC3", "status=rejected 点赞返回码", 404, response.status_code)


def test_draft_post_returns_404(client, make_post, db):
    post = make_post(status="draft")
    response = _expect_404(client, post.id, post.site_id, new_member(), db)
    record("AC3", "status=draft 点赞返回码", 404, response.status_code)


def test_soft_deleted_post_returns_404(client, make_post, db):
    post = make_post(status="published")
    with db.begin() as conn:
        conn.execute(
            text("UPDATE member_posts SET deleted_at = now() WHERE id = :id"),
            {"id": post.id},
        )
    response = _expect_404(client, post.id, post.site_id, new_member(), db)
    record("AC3", "已软删动态点赞返回码", 404, response.status_code)


def test_missing_post_returns_404(client, make_post, db):
    post = make_post()
    missing = uuid.uuid4()
    response = client.put(
        f"/api/mini/posts/{missing}/like",
        headers=headers(new_member(), post.site_id),
    )
    assert response.status_code == 404
    assert response.json().get("detail") == "post not found"
    record("AC3", "不存在的动态点赞返回码", 404, response.status_code)


def test_other_site_post_returns_404(client, make_post, db):
    post = make_post()
    response = client.put(
        f"/api/mini/posts/{post.id}/like",
        headers=headers(new_member(), "site-other"),
    )
    assert response.status_code == 404
    assert like_rows(db, post.id) == (0, 0)
    record("AC3", "跨站点点赞返回码（租户隔离）", 404, response.status_code)


def test_published_post_still_works(client, make_post, db):
    post = make_post(status="published")
    response = client.put(
        f"/api/mini/posts/{post.id}/like",
        headers=headers(new_member(), post.site_id),
    )
    assert response.status_code == 200, response.text
    assert response.json()["liked"] is True
    record("AC3", "对照组：published 点赞返回码", 200, response.status_code)
