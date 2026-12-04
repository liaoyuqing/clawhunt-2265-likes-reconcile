"""AC2：点赞、取消、再点赞后计数正确，有效记录始终 1 条；接口幂等。"""
from __future__ import annotations

from tests.conftest import get_count, get_created_at, headers, like_rows, new_member
from tools.evidence import record


def test_like_then_like_is_idempotent(client, make_post, db):
    post = make_post(like_count=0)
    member = new_member()
    hdrs = headers(member, post.site_id)

    first = client.put(f"/api/mini/posts/{post.id}/like", headers=hdrs)
    assert first.status_code == 200, first.text
    assert first.json() == {"liked": True, "like_count": 1}

    created_at = get_created_at(db, post.id)
    second = client.put(f"/api/mini/posts/{post.id}/like", headers=hdrs)
    assert second.status_code == 200, second.text
    assert second.json() == {"liked": True, "like_count": 1}
    assert get_created_at(db, post.id) == created_at
    assert like_rows(db, post.id) == (1, 1)
    assert get_count(db, post.id) == 1

    record("AC2", "重复点赞后 like_count", 1, get_count(db, post.id))
    record("AC2", "重复点赞后有效点赞记录数", 1, like_rows(db, post.id)[1])


def test_unlike_then_unlike_is_idempotent(client, make_post, db):
    post = make_post(like_count=3)
    member = new_member()
    hdrs = headers(member, post.site_id)

    first = client.delete(f"/api/mini/posts/{post.id}/like", headers=hdrs)
    assert first.status_code == 200, first.text
    assert first.json() == {"liked": False, "like_count": 3}
    second = client.delete(f"/api/mini/posts/{post.id}/like", headers=hdrs)
    assert second.status_code == 200, second.text
    assert second.json() == {"liked": False, "like_count": 3}
    assert like_rows(db, post.id) == (0, 0)


def test_unlike_when_never_liked(client, make_post, db):
    post = make_post(like_count=0)
    member = new_member()
    response = client.delete(
        f"/api/mini/posts/{post.id}/like", headers=headers(member, post.site_id)
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"liked": False, "like_count": 0}
    assert like_rows(db, post.id) == (0, 0)


def test_like_cancel_relike_keeps_one_row(client, make_post, db):
    post = make_post(like_count=0)
    member = new_member()
    hdrs = headers(member, post.site_id)

    liked = client.put(f"/api/mini/posts/{post.id}/like", headers=hdrs)
    assert liked.json() == {"liked": True, "like_count": 1}

    cancelled = client.delete(f"/api/mini/posts/{post.id}/like", headers=hdrs)
    assert cancelled.json() == {"liked": False, "like_count": 0}
    assert like_rows(db, post.id) == (1, 0)

    again = client.put(f"/api/mini/posts/{post.id}/like", headers=hdrs)
    assert again.status_code == 200, again.text
    assert again.json() == {"liked": True, "like_count": 1}
    assert like_rows(db, post.id) == (1, 1)
    assert get_count(db, post.id) == 1

    body = again.text
    record("AC2", "点赞-取消-再点赞后 like_count", 1, get_count(db, post.id))
    record("AC2", "点赞-取消-再点赞后有效记录数", 1, like_rows(db, post.id)[1])
    record("AC2", "点赞记录总行数（软删复用一行）", 1, like_rows(db, post.id)[0])
    record("AC2", "再次点赞返回体", '{"liked":true,"like_count":1}', body)


def test_cancel_never_makes_count_negative(client, make_post, db):
    post = make_post(like_count=0)
    member = new_member()
    response = client.delete(
        f"/api/mini/posts/{post.id}/like", headers=headers(member, post.site_id)
    )
    assert response.status_code == 200
    assert get_count(db, post.id) == 0
    record("AC2", "计数为 0 时取消后的 like_count（约束 like_count >= 0）", 0, get_count(db, post.id))


def test_missing_member_header_is_rejected(client, make_post):
    post = make_post()
    response = client.put(f"/api/mini/posts/{post.id}/like")
    assert response.status_code == 401


def test_second_member_adds_second_count(client, make_post, db):
    post = make_post(like_count=0)
    first = client.put(f"/api/mini/posts/{post.id}/like", headers=headers(new_member(), post.site_id))
    second = client.put(f"/api/mini/posts/{post.id}/like", headers=headers(new_member(), post.site_id))
    assert first.json()["like_count"] == 1
    assert second.json()["like_count"] == 2
    assert like_rows(db, post.id) == (2, 2)
