"""把实测值写成机器可读证据（docs/checks/measured.jsonl），供 AC 对照日志聚合。"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEASURED_PATH = Path(
    os.environ.get("CHECK_MEASURED_PATH", str(ROOT / "docs" / "checks" / "measured.jsonl"))
)


def reset_measured() -> None:
    MEASURED_PATH.parent.mkdir(parents=True, exist_ok=True)
    MEASURED_PATH.write_text("", encoding="utf-8")


def record(ac: str, item: str, expected: object, actual: object, evidence: str = "docs/checks/pytest.log") -> None:
    entry = {
        "ac": ac,
        "item": item,
        "expected": str(expected),
        "actual": str(actual),
        "evidence": evidence,
    }
    MEASURED_PATH.parent.mkdir(parents=True, exist_ok=True)
    with MEASURED_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    print(f"[MEASURED] {ac} | {item} | expected={expected} | actual={actual}")
