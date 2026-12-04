"""AC4 演示：人为改错计数 → 运行对账脚本 → 修正并输出条数。证据 docs/checks/reconcile.log。"""
from __future__ import annotations

import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db import engine  # noqa: E402
from tools.evidence import record  # noqa: E402

LOG_PATH = ROOT / "docs" / "checks" / "reconcile.log"
SITE = "demo-reconcile"


def reset_site() -> None:
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM member_post_likes WHERE site_id = :site"), {"site": SITE})
        conn.execute(text("DELETE FROM member_posts WHERE site_id = :site"), {"site": SITE})


def add_post(title: str, like_count: int, likes: int) -> uuid.UUID:
    with engine.begin() as conn:
        post_id = conn.execute(
            text(
                "INSERT INTO member_posts (org_id, site_id, author_id, title, status, like_count) "
                "VALUES ('org-demo', :site, 'member-author', :title, 'published', :count) RETURNING id"
            ),
            {"site": SITE, "title": title, "count": like_count},
        ).scalar_one()
        for index in range(likes):
            conn.execute(
                text(
                    "INSERT INTO member_post_likes (org_id, site_id, post_id, member_id, created_by) "
                    "VALUES ('org-demo', :site, :post, :member, :member)"
                ),
                {"site": SITE, "post": post_id, "member": f"member-demo-{index}"},
            )
    return post_id


def counts(post_ids: list[uuid.UUID]) -> list[int]:
    with engine.begin() as conn:
        return [
            int(
                conn.execute(
                    text("SELECT like_count FROM member_posts WHERE id = :id"), {"id": post_id}
                ).scalar_one()
            )
            for post_id in post_ids
        ]


def run_cli(apply: bool) -> subprocess.CompletedProcess[str]:
    command = [
        sys.executable,
        "-m",
        "app.cli",
        "likes",
        "reconcile",
        "--site-id",
        SITE,
    ]
    if apply:
        command.append("--apply")
    return subprocess.run(
        command,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def main() -> int:
    reset_site()
    inflated = add_post("演示：计数被改成 999（真实 3 条点赞）", 999, 3)
    shrunk = add_post("演示：计数被改成 12（真实 0 条点赞）", 12, 0)
    clean = add_post("演示：计数正确（真实 2 条点赞）", 2, 2)
    post_ids = [inflated, shrunk, clean]

    lines = [
        f"# 对账实测 {datetime.now().isoformat(timespec='seconds')}",
        f"# 站点 {SITE}：3 条动态，其中 2 条计数被直接改错（999、12），1 条正确（2）",
    ]
    dry = run_cli(apply=False)
    lines.append("$ python -m app.cli likes reconcile --site-id " + SITE)
    lines.append(dry.stdout.rstrip())
    lines.append(f"EXIT={dry.returncode}")

    applied = run_cli(apply=True)
    lines.append("$ python -m app.cli likes reconcile --site-id " + SITE + " --apply")
    lines.append(applied.stdout.rstrip())
    lines.append(f"EXIT={applied.returncode}")

    again = run_cli(apply=True)
    lines.append("$ python -m app.cli likes reconcile --site-id " + SITE + " --apply   # 再跑一次确认无差异")
    lines.append(again.stdout.rstrip())
    lines.append(f"EXIT={again.returncode}")

    after = counts(post_ids)
    lines.append(f"db like_count: 999 修正后={after[0]} / 12 修正后={after[1]} / 正确行={after[2]}")
    dry_last = dry.stdout.strip().splitlines()[-1]
    apply_last = applied.stdout.strip().splitlines()[-1]
    again_last = again.stdout.strip().splitlines()[-1]
    ok = (
        dry.returncode == 0
        and applied.returncode == 0
        and after == [3, 0, 2]
        and apply_last == "修正 2 条"
        and again_last == "修正 0 条"
    )
    lines.append(f"dry-run last line: {dry_last}")
    lines.append(f"apply last line: {apply_last}")
    lines.append(f"RESULT: {'PASS' if ok else 'FAIL'}")
    lines.append("RECONCILE_OK" if ok else "RECONCILE_FAILED")

    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOG_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    if ok:
        record("AC4", "对账 --apply 末行输出", "修正 2 条", apply_last, "docs/checks/reconcile.log")
        record("AC4", "改错计数修正结果", "3 / 0", f"{after[0]} / {after[1]}", "docs/checks/reconcile.log")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
