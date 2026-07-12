# /// script
# requires-python = ">=3.11"
# ///
# ─── How to run ───
# python tests/fixtures/legacy_codex_stub.py <codex arguments>

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def _option(arguments: list[str], name: str) -> str:
    return arguments[arguments.index(name) + 1]


def main() -> int:
    arguments = sys.argv[1:]
    sys.stdin.reconfigure(encoding="utf-8", errors="strict")
    prompt = sys.stdin.read()
    final = Path(_option(arguments, "--output-last-message"))
    final.parent.mkdir(parents=True, exist_ok=True)
    final.write_text("LEGACY_STUB_FINAL\n", encoding="utf-8")
    final.with_name("captured-prompt.txt").write_text(prompt, encoding="utf-8")
    final.with_name("captured-argv.json").write_text(
        json.dumps(arguments, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps({"type": "turn.completed"}))
    print("legacy diagnostic", file=sys.stderr)
    return int(os.environ.get("LEGACY_STUB_EXIT_CODE", "0"))


if __name__ == "__main__":
    raise SystemExit(main())
