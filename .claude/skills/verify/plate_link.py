"""plate_link.py [--day DATE]: the README when the page of the edition, or of another DATE, was seen to answer."""

import argparse
import json
from pathlib import Path

from scripts.build_readme import render_profile_markdown
from src.zeitgeist import soundtrack
from tests import listen_records


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day")
    args = parser.parse_args()
    edition = json.loads(Path("assets/pulse_manifest.json").read_text())
    day = args.day or edition["date"]
    live, night = Path(soundtrack.LIVE_PATH), Path(f"data/listen/{day}.json")
    night.parent.mkdir(parents=True, exist_ok=True)
    night.write_bytes(soundtrack.public_json({**listen_records.night(date=day), "publication_id": edition["publication_id"]}))
    live.write_bytes(soundtrack.public_json(soundtrack.live_record(day, edition["publication_id"])))
    try:
        readme = render_profile_markdown(Path("."), repo_slug="Siyuan-Zhu/Siyuan-Zhu", write_assets=False)
    finally:
        live.unlink()
        night.unlink()
    for theme in ("light", "dark"):
        address = f"{soundtrack.SITE}/{edition['date']}/#gh-{theme}-mode-only"
        if f'<a href="{address}"' not in readme:
            raise SystemExit(f"the {theme} plate opens no page")
        print(f"the {theme} plate opens {address}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
