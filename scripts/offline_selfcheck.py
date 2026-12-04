"""规则级离线自检：不连接 PostgreSQL、不连接 Redis。

用纯 Python 复刻接口写路径、对账与限流的判定语义，覆盖 AC1–AC4 与频率限制。
这是规则级自检，验证的是「判定语义」；生产路径证据仍是 PostgreSQL 16 + Redis 的
docs/checks/*.log（pytest.log、concurrency.log、rate-limit.log、reconcile.log）。

运行：python scripts/offline_selfcheck.py
末行 OFFLINE_SELFCHECK_OK 表示全部用例符合预期，任一不符以退出码 1 结束。
"""
from __future__ import annotations

import math
import sys

WINDOW_MS = 60_000
LIMIT = 30


class PostNotFound(Exception):
    pass


class Store:
    """内存状态机：动态、点赞记录与计数，语义与 SQL 写路径一致。"""

    def __init__(self) -> None:
        self.posts: dict[str, dict] = {}
        self.likes: dict[tuple[str, str], dict] = {}

    def add_post(self, post_id: str, *, status: str = "published", deleted: bool = False, site: str = "demo") -> None:
        self.posts[post_id] = {"status": status, "deleted": deleted, "site": site, "like_count": 0}

    def _visible(self, post_id: str, site_id: str | None) -> dict | None:
        post = self.posts.get(post_id)
        if post is None or post["deleted"] or post["status"] != "published":
            return None
        if site_id is not None and post["site"] != site_id:
            return None
        return post

    def like(self, post_id: str, member_id: str, site_id: str | None = None) -> tuple[bool, int]:
        post = self._visible(post_id, site_id)
        if post is None:
            raise PostNotFound(post_id)
        row = self.likes.get((post_id, member_id))
        changed = row is None or row["deleted"]
        if row is None:
            self.likes[(post_id, member_id)] = {"deleted": False}
        else:
            row["deleted"] = False
        if changed:
            post["like_count"] += 1
        return True, post["like_count"]

    def unlike(self, post_id: str, member_id: str, site_id: str | None = None) -> tuple[bool, int]:
        post = self._visible(post_id, site_id)
        if post is None:
            raise PostNotFound(post_id)
        row = self.likes.get((post_id, member_id))
        changed = row is not None and not row["deleted"]
        if changed:
            row["deleted"] = True
            post["like_count"] = max(post["like_count"] - 1, 0)
        return False, post["like_count"]

    def active_likes(self, post_id: str) -> int:
        return sum(1 for (pid, _), row in self.likes.items() if pid == post_id and not row["deleted"])

    def total_rows(self, post_id: str) -> int:
        return sum(1 for (pid, _) in self.likes if pid == post_id)

    def reconcile(self, site_id: str, *, apply: bool = False) -> list[tuple[str, int, int]]:
        diffs = []
        for post_id, post in self.posts.items():
            if post["deleted"] or post["site"] != site_id:
                continue
            new_count = self.active_likes(post_id)
            if post["like_count"] != new_count:
                diffs.append((post_id, post["like_count"], new_count))
        if apply:
            for post_id, _, new_count in diffs:
                self.posts[post_id]["like_count"] = new_count
        return diffs


class SlidingWindow:
    """60 秒滑动窗口：30 次放行，第 31 次拒绝。"""

    def __init__(self) -> None:
        self.hits: dict[str, list[int]] = {}

    def allow(self, member_id: str, now_ms: int) -> tuple[bool, int, int]:
        stamps = [t for t in self.hits.get(member_id, []) if t > now_ms - WINDOW_MS]
        if len(stamps) >= LIMIT:
            reset = max(1, math.ceil((stamps[0] + WINDOW_MS - now_ms) / 1000))
            self.hits[member_id] = stamps
            return False, len(stamps), min(reset, 60)
        stamps.append(now_ms)
        self.hits[member_id] = stamps
        return True, len(stamps), 0


FAILS: list[str] = []


def check(case: str, expect: str, actual: str) -> None:
    ok = expect == actual
    print(f"CASE={case} EXPECT={expect} ACTUAL={actual} {'PASS' if ok else 'FAIL'}")
    if not ok:
        FAILS.append(case)


def main() -> int:
    # AC1：同一会员对同一动态 10 次并发点赞，只加 1
    store = Store()
    store.add_post("p1")
    results = [store.like("p1", "m1") for _ in range(10)]
    got = f"count={store.posts['p1']['like_count']},active={store.active_likes('p1')},total={store.total_rows('p1')}"
    check("AC1_CONCURRENT_LIKES", "count=1,active=1,total=1", got)
    check("AC1_ALL_RETURN_LIKED", "10x(True,1)", f"{len(results)}x({results[0][0]},{results[-1][1]})")

    # AC2：点赞 → 取消 → 再点赞，计数 1→0→1，有效记录始终 1 条
    store2 = Store()
    store2.add_post("p2")
    seq = [store2.like("p2", "m1")[1], store2.unlike("p2", "m1")[1], store2.like("p2", "m1")[1]]
    check("AC2_LIKE_UNLIKE_RELIKE", "1->0->1", "->".join(str(x) for x in seq))
    check("AC2_SINGLE_ACTIVE_ROW", "active=1,total=1", f"active={store2.active_likes('p2')},total={store2.total_rows('p2')}")
    check("AC2_IDEMPOTENT_REPEAT", "1,1", f"{store2.like('p2', 'm1')[1]},{store2.like('p2', 'm1')[1]}")

    # AC3：六种不可见状态全部拒绝，published 放行
    store3 = Store()
    store3.add_post("ok")
    store3.add_post("removed", status="removed")
    store3.add_post("rejected", status="rejected")
    store3.add_post("draft", status="draft")
    store3.add_post("soft", deleted=True)
    store3.add_post("other", site="other-site")
    rejected = 0
    for post_id, site in [("removed", None), ("rejected", None), ("draft", None), ("soft", None), ("missing", None), ("other", "demo")]:
        try:
            store3.like(post_id, "m1", site)
        except PostNotFound:
            rejected += 1
    check("AC3_INVISIBLE_REJECTED", "rejected=6", f"rejected={rejected}")
    check("AC3_PUBLISHED_ALLOWED", "liked=True,count=1", f"liked={store3.like('ok', 'm1')[0]},count={store3.posts['ok']['like_count']}")

    # AC4：人为改错 999 / 12，对账修正为 3 / 0 并报条数
    store4 = Store()
    store4.add_post("a")
    store4.add_post("b")
    for _ in range(3):
        store4.like("a", f"m{_}_a")
    store4.posts["a"]["like_count"] = 999
    store4.posts["b"]["like_count"] = 12
    dry = store4.reconcile("demo")
    check("AC4_DIFF_COUNT", "2", str(len(dry)))
    check("AC4_DRY_RUN_VALUES", "999->3,12->0", f"{dry[0][1]}->{dry[0][2]},{dry[1][1]}->{dry[1][2]}")
    store4.reconcile("demo", apply=True)
    check("AC4_APPLIED_VALUES", "3,0", f"{store4.posts['a']['like_count']},{store4.posts['b']['like_count']}")
    check("AC4_SECOND_RUN", "0", str(len(store4.reconcile("demo"))))

    # 限流：前 30 次放行，第 31 次拒绝，reset 在 1–60 秒
    window = SlidingWindow()
    base = 1_700_000_000_000
    allowed = sum(1 for i in range(30) if window.allow("m1", base + i * 100)[0])
    denied, _, reset = window.allow("m1", base + 30 * 100)
    check("RATE_LIMIT_FIRST_30", "30", str(allowed))
    check("RATE_LIMIT_31ST_STATUS", "denied", "denied" if not denied else "allowed")
    check("RATE_LIMIT_RESET_RANGE", "1<=reset<=60", "1<=reset<=60" if 1 <= reset <= 60 else f"reset={reset}")

    if FAILS:
        print("OFFLINE_SELFCHECK_FAILED " + ",".join(FAILS))
        return 1
    print("OFFLINE_SELFCHECK_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())