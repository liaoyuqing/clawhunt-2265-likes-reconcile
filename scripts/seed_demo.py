"""造一批演示动态（虚构数据），供 README 的手工演示与对账演练使用。"""
from __future__ import annotations

import argparse
import uuid

from sqlalchemy import text

from app.db import SessionLocal

POSTS = [
    ("published", 0, "演示动态：published，未点赞"),
    ("published", 0, "演示动态：published，待并发点赞"),
    ("removed", 0, "演示动态：removed"),
    ("rejected", 0, "演示动态：rejected"),
]


def main() -> int:
    parser = argparse.ArgumentParser(description="写入演示动态")
    parser.add_argument("--site-id", default="demo")
    args = parser.parse_args()

    session = SessionLocal()
    try:
        session.execute(
            text("DELETE FROM member_post_likes WHERE site_id = :site"), {"site": args.site_id}
        )
        session.execute(
            text("DELETE FROM member_posts WHERE site_id = :site"), {"site": args.site_id}
        )
        ids = []
        for status, like_count, title in POSTS:
            post_id = uuid.uuid4()
            session.execute(
                text(
                    "INSERT INTO member_posts (id, org_id, site_id, author_id, title, status, like_count) "
                    "VALUES (:id, 'org-demo', :site, 'member-author', :title, :status, :count)"
                ),
                {
                    "id": post_id,
                    "site": args.site_id,
                    "title": title,
                    "status": status,
                    "count": like_count,
                },
            )
            ids.append((str(post_id), status))
        session.commit()
        for post_id, status in ids:
            print(f"post {post_id} status={status}")
        print(f"SEED_OK site={args.site_id} posts={len(ids)}")
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
