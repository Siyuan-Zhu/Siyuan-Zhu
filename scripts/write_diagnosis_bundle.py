#!/usr/bin/env python3
"""Write the public diagnosis of a failed daily attempt. Reads only the sanitized receipt; always exits 0."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.zeitgeist import diagnosis


def _receipt(root):
    try:
        path = Path(root) / '.daily-outcomes/attempt.json'
        if path.stat().st_size > 65536:
            return {}
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def main(argv=None, *, root=None, env=None):
    root = Path.cwd() if root is None else Path(root)
    env = os.environ if env is None else env
    folder = root / '.daily-outcomes'
    try:
        result = diagnosis.build(_receipt(root), env)
        if result is None:
            for name in ('diagnosis.json', 'fix-handoff.md'):
                (folder / name).unlink(missing_ok=True)
            return 0
        markdown = diagnosis.handoff_markdown(result)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'diagnosis.json').write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
        (folder / 'fix-handoff.md').write_text(markdown)
        print(json.dumps({'diagnosis': result}, sort_keys=True), flush=True)
        summary = env.get('GITHUB_STEP_SUMMARY')
        if summary:
            with open(summary, 'a', encoding='utf-8') as stream:
                stream.write(markdown)
    except Exception as error:
        print(json.dumps({'diagnosis_unavailable': type(error).__name__}), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
