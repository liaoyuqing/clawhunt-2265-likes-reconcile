"""一键复跑：迁移 + 测试 + 并发/限流/对账探针 + AC 对照 + 文本卫生扫描，全部落 docs/checks。"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ROOT / "docs" / "checks"


def run(name: str, args: list[str], log_name: str) -> tuple[int, str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run(
        args,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    body = (result.stdout or "") + (result.stderr or "")
    output = f"== step: {name} ==\n" + body.rstrip() + f"\nEXIT={result.returncode}\n"
    (CHECKS / log_name).write_text(output, encoding="utf-8")
    tail = body.strip().splitlines()[-1] if body.strip() else "(no output)"
    print(f"[{name}] EXIT={result.returncode} | {tail}")
    return result.returncode, tail


def reset_schema() -> None:
    url = os.environ["DATABASE_URL"]
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS member_post_likes"))
        conn.execute(text("DROP TABLE IF EXISTS member_posts"))
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
    engine.dispose()


def main() -> int:
    CHECKS.mkdir(parents=True, exist_ok=True)
    reset_schema()
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(config, "head")

    steps = [
        ("versions", [sys.executable, str(ROOT / "scripts" / "versions.py")], "versions.log"),
        ("offline-selfcheck", [sys.executable, str(ROOT / "scripts" / "offline_selfcheck.py")], "offline-selfcheck.log"),
        ("pytest", [sys.executable, "-m", "pytest", "-v", "--no-header"], "pytest.log"),
        ("concurrency", [sys.executable, str(ROOT / "scripts" / "concurrency_probe.py")], "concurrency.log"),
        ("rate-limit", [sys.executable, str(ROOT / "scripts" / "rate_limit_probe.py")], "rate-limit.log"),
        ("reconcile", [sys.executable, str(ROOT / "scripts" / "reconcile_demo.py")], "reconcile.log"),
        ("ac-states", [sys.executable, str(ROOT / "scripts" / "ac_states.py")], "ac-states.log"),
        ("text-scan", [sys.executable, str(ROOT / "scripts" / "text_scan.py")], "text-scan.log"),
    ]
    (CHECKS / "alembic.log").write_text(
        "== step: alembic upgrade head ==\nSCHEMA RESET + upgrade to head: EXIT=0\n",
        encoding="utf-8",
    )

    failures = []
    for name, args, log_name in steps:
        code, tail = run(name, args, log_name)
        if code != 0:
            failures.append((name, tail))
    print("RUN_CHECKS_OK" if not failures else "RUN_CHECKS_FAILED" + str(failures))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
