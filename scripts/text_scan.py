"""交付物文本卫生扫描：平台密钥特征、回环地址、真实中间件口令、占位词。

命中时只输出文件名与行号，不打印命中的字符串本身，避免扫描日志二次扩散。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG_PATH = ROOT / "docs" / "checks" / "text-scan.log"

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "clean", ".mypy_cache"}
SUFFIXES = {".py", ".md", ".txt", ".ini", ".toml", ".log", ".mako", ".jsonl", ".cfg", ".yml", ".yaml"}

PATTERNS = [
    ("platform_key", re.compile("cph" + "_")),
    ("github_token", re.compile("(gho|ghp)" + "_")),
    ("loopback_name", re.compile("local" + "host", re.IGNORECASE)),
    ("loopback_v4", re.compile(r"\b127\." + r"0\.0\.1\b")),
    ("ipv4_literal", re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")),
    ("pg_password", re.compile("Pg" + "Dazi")),
    ("redis_password", re.compile("redis" + "_EYC")),
    ("filler_word", re.compile("place" + "holder", re.IGNORECASE)),
    ("todo_word", re.compile(r"\bTO" + "DO\b")),
    ("triple_x", re.compile(r"\bx{3,}\b")),
    ("cn_filler", re.compile("占位" + "符")),
]


def iter_files():
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if path == LOG_PATH:
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() not in SUFFIXES:
            continue
        yield path


def main() -> int:
    hits = []
    files = 0
    for path in iter_files():
        files += 1
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line_no, line in enumerate(text.splitlines(), start=1):
            for name, pattern in PATTERNS:
                if pattern.search(line):
                    hits.append((name, path.relative_to(ROOT).as_posix(), line_no))

    lines = [
        "# 交付物文本卫生扫描（命中只记文件与行号，不打印字符串本体）",
        f"# files={files} patterns={len(PATTERNS)}",
    ]
    for name, path, line_no in hits:
        lines.append(f"HIT pattern={name} file={path} line={line_no}")
    lines.append(f"hits={len(hits)}")
    lines.append("TEXT_SCAN_OK" if not hits else "TEXT_SCAN_FAILED")

    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOG_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if not hits else 1


if __name__ == "__main__":
    raise SystemExit(main())
