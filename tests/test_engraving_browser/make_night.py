"""Writes the files of one generated night for check.mjs: python -m tests.test_engraving_browser.make_night FOLDER [NIGHT]"""
from __future__ import annotations

import sys
from pathlib import Path

from src.sound import engrave
from tests.test_engrave import NIGHT, encoded, scene

if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    engrave.engrave_night(encoded(scene()), sys.argv[2] if len(sys.argv) > 2 else NIGHT, folder)
