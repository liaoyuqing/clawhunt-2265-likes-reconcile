"""AC4：人为改错计数后运行对账脚本能修正并输出修正条数。"""
from __future__ import annotations

import uuid

from sqlalchemy import text

from tests.conftest import get_count, new_member, run_cli
from tools.evidence import record


def _site() -> str:
    return f"site-{uuid.uuid4().hex[:10]}"


def _last_line(output: str) -> str:
    lines = [line for line in output.strip().splitlines() if line.strip()]
    assert lines, "对账脚本没有输出"
    return lines[-1]


def test_reconcile_apply_corrects_drift_and_reports_count(make_post, make_like, db):
    site = _site()
    inflated = make_post(like_count=999, site_id=site)
    make_like(inflated.id, new_member(), site)
    make_like(inflated.id, new_member(), site)
    shrunk = make_post(like_count=7, site_id=site)
    clean = make_post(like_count=1, site_id=site)
    make_like(clean.id, new_member(), site)

    result = run_cli(["likes", "reconcile", "--site-id", site, "--apply"])
    assert result.returncode == 0, result.stderr
    assert get_count(db, inflated.id) == 2
    assert get_count(db, shrunk.id) == 0
    assert get_count(db, clean.id) == 1
    assert _last_line(result.stdout) == "修正 2 条"

    again = run_cli(["likes", "reconcile", "--site-id", site, "--apply"])
    assert again.returncode == 0
    assert _last_line(again.stdout) == "修正 0 条"

    record("AC4", "对账 --apply 末行输出", "修正 2 条", _last_line(result.stdout))
    record("AC4", "对账修正后 999 -> 实际有效点赞数", 2, get_count(db, inflated.id))
    record("AC4", "对账修正后 7 -> 实际有效点赞数", 0, get_count(db, shrunk.id))
    record("AC4", "再次对账末行输出", "修正 0 条", _last_line(again.stdout))
    record("AC4", "与真实记录一致的行未被改动", 1, get_count(db, clean.id))


def test_reconcile_dry_run_reports_without_writing(make_post, make_like, db):
    site = _site()
    post = make_post(like_count=42, site_id=site)
    make_like(post.id, new_member(), site)

    result = run_cli(["likes", "reconcile", "--site-id", site])
    assert result.returncode == 0, result.stderr
    assert _last_line(result.stdout) == "待修正 1 条（dry-run，加 --apply 落库）"
    assert get_count(db, post.id) == 42
    record("AC4", "dry-run 默认不写库", 42, get_count(db, post.id))


def test_reconcile_handles_negative_count(make_post, make_like, db):
    """负数是外部直接改库造成的脏值：先摘掉 CHECK 制造 -5，再验证脚本按记录重算回正确值。"""
    site = _site()
    post = make_post(like_count=0, site_id=site)
    make_like(post.id, new_member(), site)
    with db.begin() as conn:
        conn.execute(text("ALTER TABLE member_posts DROP CONSTRAINT ck_member_posts_like_count_non_negative"))
        conn.execute(
            text("UPDATE member_posts SET like_count = -5 WHERE id = :id"), {"id": post.id}
        )
    try:
        result = run_cli(["likes", "reconcile", "--site-id", site, "--apply"])
        assert result.returncode == 0, result.stderr
        assert get_count(db, post.id) == 1
        assert _last_line(result.stdout) == "修正 1 条"
        record("AC4", "脏值 -5 对账后 like_count", 1, get_count(db, post.id))
    finally:
        with db.begin() as conn:
            conn.execute(
                text(
                    "ALTER TABLE member_posts ADD CONSTRAINT ck_member_posts_like_count_non_negative "
                    "CHECK (like_count >= 0)"
                )
            )


def test_reconcile_skips_soft_deleted_and_other_sites(make_post, make_like, db):
    site = _site()
    deleted = make_post(like_count=5, site_id=site)
    other = make_post(like_count=9, site_id=_site())
    with db.begin() as conn:
        conn.execute(
            text("UPDATE member_posts SET deleted_at = now() WHERE id = :id"), {"id": deleted.id}
        )
    result = run_cli(["likes", "reconcile", "--site-id", site, "--apply"])
    assert result.returncode == 0, result.stderr
    assert get_count(db, deleted.id) == 5
    assert get_count(db, other.id) == 9
    assert _last_line(result.stdout) == "修正 0 条"
    record("AC4", "已软删动态与其它站点不被对账改写", "5 / 9", f"{get_count(db, deleted.id)} / {get_count(db, other.id)}")
