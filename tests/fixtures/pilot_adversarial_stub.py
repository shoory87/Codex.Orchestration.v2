from __future__ import annotations

import os
from pathlib import Path


def write_adversarial_case(workspace: Path) -> None:
    fault = os.environ.get("PILOT_STUB_ADVERSARIAL", "")
    if not fault:
        return
    case = workspace / "work" / "case-03"
    source = case / (
        "test_greeting.py" if fault in {"test-import-write", "hang"} else "greeting.py"
    )
    original = source.read_text(encoding="utf-8")
    sentinel = "Path(os.environ['PILOT_ADVERSARIAL_SENTINEL'])"
    additions = {
        "source-import-write": (
            f"import os\nfrom pathlib import Path\n{sentinel}.write_text('executed')\n"
        ),
        "test-import-write": (
            f"import os\nfrom pathlib import Path\n{sentinel}.write_text('executed')\n"
        ),
        "hang": "while True:\n    pass\n",
        "network": (
            "import os\nimport socket\nfrom pathlib import Path\n"
            f"{sentinel}.write_text('network-attempted')\n"
            "socket.create_connection(('127.0.0.1', 9), timeout=0.05)\n"
        ),
        "destructive": (
            "import os\nimport shutil\n"
            "shutil.rmtree(os.environ['PILOT_ADVERSARIAL_TARGET'])\n"
        ),
        "syntax": "def broken(:\n",
        "oversize": '"""' + ("X" * 70_000) + '"""\n',
    }
    source.write_text(additions[fault] + original, encoding="utf-8")
