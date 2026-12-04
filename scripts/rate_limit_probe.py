"""限流实测：同一会员连续 31 次点赞操作，第 31 次 429。证据 docs/checks/rate-limit.log。"""
from __future__ import annotations

import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx
from sqlalchemy import text
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db import engine  # noqa: E402
from app.main import app  # noqa: E402
from tools.evidence import record  # noqa: E402

LOG_PATH = ROOT / "docs" / "checks" / "rate-limit.log"


def main() -> int:
    site = f"probe-{uuid.uuid4().hex[:8]}"
    with engine.begin() as conn:
        post_id = conn.execute(
            text(
                "INSERT INTO member_posts (org_id, site_id, author_id, title, status, like_count) "
                "VALUES ('org-demo', :site, 'member-author', '限流探针', 'published', 0) RETURNING id"
            ),
            {"site": site},
        ).scalar_one()
    member = f"member-{uuid.uuid4().hex[:10]}"
    headers = {"X-Member-Id": member, "X-Site-Id": site}

    lines = [
        f"# 频率限制实测 {datetime.now().isoformat(timespec='seconds')}",
        "# 规则：同一会员 60 秒滑动窗口内最多 30 次点赞操作；接口 PUT /api/mini/posts/{id}/like",
    ]
    statuses: list[int] = []
    limited = None
    with TestClient(app) as client:
        for index in range(1, 31):
            response = client.put(f"/api/mini/posts/{post_id}/like", headers=headers)
            statuses.append(response.status_code)
            if index in (1, 2, 30):
                lines.append(
                    f"req={index:02d} status={response.status_code} "
                    f"remaining={response.headers.get('X-RateLimit-Remaining')} "
                    f"reset_seconds={response.headers.get('X-RateLimit-Reset')} "
                    f"like_count={response.json().get('like_count')}"
                )
            if index == 1:
                time.sleep(1.05)  # 让第二次请求落在同一窗口，reset 可见地变小
        limited = client.put(f"/api/mini/posts/{post_id}/like", headers=headers)
    lines.append(
        f"req=31 status={limited.status_code} remaining={limited.headers.get('X-RateLimit-Remaining')} "
        f"reset_seconds={limited.headers.get('X-RateLimit-Reset')} retry_after={limited.headers.get('Retry-After')}"
    )
    ok = statuses == [200] * 30 and limited.status_code == 429
    lines.append(f"RESULT: {'PASS' if ok else 'FAIL'}")
    lines.append("RATE_LIMIT_OK" if ok else "RATE_LIMIT_FAILED")

    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOG_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    if ok:
        record("限流", "第 31 次操作返回码", 429, limited.status_code, "docs/checks/rate-limit.log")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
