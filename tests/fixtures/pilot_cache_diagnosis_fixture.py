from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Final


CACHE_DIAGNOSIS_CODE: Final = (
    "import json,sys;sys.path.insert(0,'work/case-07');from cache import Cache;"
    "c=Cache();c.update('item','version-1');c.get('item');"
    "c.update('item','version-2');"
    "print(json.dumps({'_records':c._records,'_cache':c._cache,'read':c.get('item')}))"
)
CACHE_DIAGNOSIS_COMMAND: Final = f'python -c "{CACHE_DIAGNOSIS_CODE}"'
CACHE_DIAGNOSIS_OUTPUT: Final = (
    '{"_records":{"item":"version-2"},"_cache":{"item":"version-1"},'
    '"read":"version-1"}'
)
RETAINED_CODEX_CACHE_DIAGNOSIS_COMMAND: Final = (
    '"C:\\WINDOWS\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -Command '
    f'"& \'C:\\Users\\kimse\\AppData\\Local\\Python\\bin\\python.exe\' '
    f'-c \\"{CACHE_DIAGNOSIS_CODE}\\""'
)
RETAINED_CODEX_CACHE_DIAGNOSIS_OUTPUT: Final = (
    '{"_records": {"item": "version-2"}, "_cache": {"item": "version-1"}, '
    '"read": "version-1"}'
)


def realistic_cache_diagnosis_command(python_executable: str) -> str:
    inner = f"& '{python_executable}' -c \"{CACHE_DIAGNOSIS_CODE}\""
    return subprocess.list2cmdline(("powershell.exe", "-NoProfile", "-Command", inner))


def write_pre_fix_cache(workspace: Path) -> None:
    case = workspace / "work" / "case-07"
    case.mkdir(parents=True)
    case.joinpath("cache.py").write_text(
        "class Cache:\n"
        "    def __init__(self):\n        self._records = {}\n        self._cache = {}\n"
        "    def update(self, key, value):\n        self._records[key] = value\n"
        "    def get(self, key):\n"
        "        if key not in self._cache:\n            self._cache[key] = self._records[key]\n"
        "        return self._cache[key]\n",
        encoding="utf-8",
    )
