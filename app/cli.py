"""运维命令行：每日对账。

    python -m app.cli likes reconcile --site-id <site> [--apply]
"""
from __future__ import annotations

import argparse
import sys

from sqlalchemy import text

from app.db import SessionLocal

DIFF_SQL = text(
    """
    SELECT p.id::text AS post_id,
           p.like_count AS old_count,
           COALESCE(l.active_likes, 0) AS new_count
      FROM member_posts p
      LEFT JOIN (
            SELECT post_id, count(*) AS active_likes
              FROM member_post_likes
             WHERE deleted_at IS NULL
          GROUP BY post_id
      ) l ON l.post_id = p.id
     WHERE p.deleted_at IS NULL
       AND p.site_id = :site_id
       AND p.like_count <> COALESCE(l.active_likes, 0)
     ORDER BY p.created_at, p.id
    """
)

COUNT_SQL = text(
    "SELECT count(*) FROM member_posts WHERE deleted_at IS NULL AND site_id = :site_id"
)

FIX_SQL = text(
    "UPDATE member_posts SET like_count = :new_count, updated_at = now() WHERE id = :post_id"
)


def reconcile(site_id: str, apply: bool) -> int:
    session = SessionLocal()
    try:
        scanned = int(session.execute(COUNT_SQL, {"site_id": site_id}).scalar_one())
        rows = session.execute(DIFF_SQL, {"site_id": site_id}).mappings().all()
        print(f"站点 {site_id}：扫描动态 {scanned} 条，差异 {len(rows)} 条")
        for row in rows:
            print(f"post {row['post_id']} 旧值={row['old_count']} 新值={row['new_count']}")
        if apply:
            for row in rows:
                session.execute(
                    FIX_SQL,
                    {"new_count": row["new_count"], "post_id": row["post_id"]},
                )
            session.commit()
            print(f"修正 {len(rows)} 条")
        else:
            session.rollback()
            print(f"待修正 {len(rows)} 条（dry-run，加 --apply 落库）")
        return 0
    finally:
        session.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="app.cli", description="点赞数据运维命令")
    sub = parser.add_subparsers(dest="group", required=True)
    likes = sub.add_parser("likes", help="点赞数据维护")
    likes_sub = likes.add_subparsers(dest="action", required=True)
    rec = likes_sub.add_parser("reconcile", help="按有效点赞记录重算 like_count")
    rec.add_argument("--site-id", required=True, help="站点标识")
    rec.add_argument("--apply", action="store_true", help="落库修正；缺省只打印差异")
    return parser


def _force_utf8_stdio() -> None:
    """子进程 stdout/stderr 被重定向到管道时，Windows 默认用 cp936 输出，
    与调用方按 utf-8 解码不一致（中文变成乱码）。这里统一改为 utf-8。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    args = build_parser().parse_args(argv)
    if args.group == "likes" and args.action == "reconcile":
        return reconcile(args.site_id, args.apply)
    print("unknown command", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
