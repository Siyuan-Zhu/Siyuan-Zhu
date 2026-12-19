"""page.py OUT [PLATE.webp] [--lose-a-plate]: the listening page of one made-up night, written to OUT/site."""

import argparse
import hashlib
from pathlib import Path

from src.sound.listen_page import build_site
from tests import listen_records


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("plate", type=Path, nargs="?")
    parser.add_argument("--lose-a-plate", action="store_true")
    args = parser.parse_args()
    plates = args.out / "plates"
    plates.mkdir(parents=True)
    record = listen_records.night("S1_PLATE")
    for name, ending in (("light", ""), ("dark", "-dark")):
        picture = args.plate.read_bytes() if args.plate else f"a plate, {name}".encode()
        (plates / f"{record['date']}{ending}.webp").write_bytes(picture)
        record["plates"][name] = hashlib.sha256(picture).hexdigest()
    if args.lose_a_plate:
        (plates / f"{record['date']}-dark.webp").unlink()
    print(build_site([record], plates, args.out / "site"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
