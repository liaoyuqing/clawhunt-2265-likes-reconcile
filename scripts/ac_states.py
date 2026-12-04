"""把 measured.jsonl 汇总成 AC × 状态项 × 期望 × 实测 × 证据 的可读对照。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.evidence import MEASURED_PATH  # noqa: E402

LOG_PATH = ROOT / "docs" / "checks" / "ac-states.log"
ORDER = ["AC1", "AC2", "AC3", "AC4", "限流"]


def main() -> int:
    entries = []
    if MEASURED_PATH.exists():
        for line in MEASURED_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                entries.append(json.loads(line))

    def sort_key(item: tuple[int, dict]) -> tuple[int, int]:
        position, entry = item
        group = entry["ac"]
        index = ORDER.index(group) if group in ORDER else len(ORDER)
        return index, position

    entries = [entry for _, entry in sorted(enumerate(entries), key=sort_key)]
    lines = [
        "# AC 状态对照（数值由 tests/ 与 scripts/ 实测写入 measured.jsonl，本文件只做汇总）",
        "AC | 状态项 | 期望值 | 实测值 | 证据文件",
    ]
    for entry in entries:
        lines.append(
            f"{entry['ac']} | {entry['item']} | {entry['expected']} | {entry['actual']} | {entry['evidence']}"
        )
    present = {entry["ac"] for entry in entries}
    missing = [group for group in ORDER[:4] if group not in present]
    ok = not missing and len(entries) > 0
    lines.append(f"RESULT: {'PASS' if ok else 'FAIL'} rows={len(entries)} missing={missing}")
    lines.append("AC_STATES_OK" if ok else "AC_STATES_FAILED")

    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOG_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
