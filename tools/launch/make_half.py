"""Make the private half record (listen:DATE) of a past edition again, for a night whose run kept none.

  make_half.py DATE --photo PHOTO --addresses RUN/addresses.json --out HALF.json [--branch BRANCH] [--main REF] [--repo PATH]

PHOTO is the edition's photograph without its lettering. The plan of the plate is found, not believed: every plan that the edition's code can
make for the manifest's template is drawn, and the one that gives the plate on main is taken. No plan that gives it: refused.
addresses.json comes from trial/fetch.sh and holds the photograph's own address at Unsplash; its number must be the one in main's feed.
--src ADDRESS in its place takes an address by hand. With --src invented the half is a rehearsal and says so; such a half must never go
public. Opens no connection.
"""
import argparse
import datetime
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile

from folders import Refused, run_tool
from make_first import REPO, git, no_network, read_json

INVENTED_SRC = "https://images.unsplash.com/photo-0000000000000-0123456789ab?ixid=M3wwMDAwfDB8MXxwaG90b3x8fHx8fDA&ixlib=rb-4.1.0"
NEAR = 4.0  # mean difference of two plates, in steps of 255: the photograph here is a smaller copy than the edition's own


def plans(look, template: str, day: str, photo, word: str, gloss: str, credit: str):
    ordinal = datetime.date.fromisoformat(day).toordinal()
    for lettering in dict.fromkeys(("v2+rotate", *look.LETTERINGS)):
        with look.use_lettering(lettering):
            facts, pairs = look.analyse_photo(photo), look.PAIRS_V2 if look._v2() else look.PAIRS
            for voice in dict.fromkeys(look.VOICE_CYCLE):
                for face in pairs[voice]:
                    placement = look.place_on_photo(photo, template, voice, face, word, gloss, day, credit, facts) if template in look.ON_PHOTO else None
                    if template in look.ON_PHOTO and placement is None:
                        continue
                    for coloured in (False, True) if facts.colour is not None else (False,):
                        for centred, setting in ((centred, setting) for centred in (False, True) for setting in ("standard", "large")):
                            shown = look.caesura_face(voice, face) if template == "S1_CAESURA" else face
                            plan = look.NightPlan(template, voice, shown, coloured, look.device_for(template, coloured, ordinal), centred, placement,
                                                  lettering=lettering, setting=setting)
                            yield look.resolve_plan(plan, photo, word=word, gloss=gloss, date_iso=day, credit=credit)


def stored_address(path: Path, day: str, entry: dict) -> str:
    """The night's address out of addresses.json, if it belongs to the photograph that main's feed names."""
    rows = read_json(path, "the addresses file")
    row = rows.get(day) if isinstance(rows, dict) else None
    if not isinstance(row, dict) or not row.get("number") or not isinstance(row.get("src"), str):
        raise Refused(f"the addresses file has no address for {day}")
    if entry.get("image_url") != f"https://unsplash.com/photos/{row['number']}":
        raise Refused(f"the address of {day} is of another photograph than main's feed names")
    return row["src"]


def make(options: argparse.Namespace) -> str:
    from PIL import Image, ImageChops, ImageStat
    day = options.date
    if options.out.exists():
        raise Refused("the half is there already")
    with tempfile.TemporaryDirectory() as folder:
        with tarfile.open(fileobj=io.BytesIO(git(options.repo, "archive", options.branch, "src", "assets/fonts"))) as tar:
            tar.extractall(folder, filter="data")
        sys.path.insert(0, folder)
        sys.dont_write_bytecode = True
        from src.sound import handover
        from src.zeitgeist import listen_handover
        from src.zeitgeist.plate import edition_look as look
        from src.zeitgeist.plate.edition_lines import measure_with_colour
        from src.zeitgeist.plate.page_colours import page_colours
        from src.zeitgeist.visual_router import PLATE_FALLBACK_WIDTHS
        feed = json.loads(git(options.repo, "show", f"{options.main}:{handover.FEED_PATH}"))
        entry = next((entry for entry in feed["entries"] if entry.get("date") == day), None)
        for commit in git(options.repo, "log", "--format=%H", options.main, "--", handover.MANIFEST_PATH).decode().split():
            manifest = json.loads(git(options.repo, "show", f"{commit}:{handover.MANIFEST_PATH}"))
            if entry and (manifest.get("date"), manifest.get("publication_id")) == (day, entry.get("publication_id")):
                break
        else:
            raise Refused(f"main has no edition with plates of {day}")
        given = stored_address(options.addresses, day, entry) if options.addresses else INVENTED_SRC if options.src == "invented" else options.src
        values = handover.feed_values(entry)
        word, gloss, credit = values["word"], values["phrase"], "Photograph by " + values["name"]
        light = Image.open(io.BytesIO(git(options.repo, "show", f"{commit}:{handover.PLATES[0][0]}"))).convert("RGB")
        try:
            photo = Image.open(options.photo).convert("RGB")
        except OSError:
            raise Refused("the photograph cannot be read") from None
        best, tried = None, set()
        for plan in plans(look, manifest["archetype"], day, photo, word, gloss, credit):
            if str(plan) in tried:
                continue
            tried.add(str(plan))
            drawn = look.render_edition_pair(photo, word=word, gloss=gloss, date_iso=day, credit=credit, plan=plan)[0].convert("RGB")
            if light.width in PLATE_FALLBACK_WIDTHS and light.width < drawn.width:   # a photograph too fine for the plate's budget: encode_plate stored it smaller
                drawn = drawn.resize((light.width, round(drawn.height * light.width / drawn.width)), Image.Resampling.LANCZOS)
            if drawn.size != light.size:
                continue
            apart = sum(ImageStat.Stat(ImageChops.difference(drawn, light)).mean) / 3
            if best is None or apart < best[0]:
                best = apart, plan
        if best is None or best[0] > NEAR:
            raise Refused(f"none of {len(tried)} plans gives main's plate" + (f" (nearest {best[0]:.1f})" if best else " (no plate of its size)"))
        part, colour = measure_with_colour(best[1], photo, word, gloss, day, credit)
        lines = [part["lines"]["word"], *part["lines"]["phrase"]]
        texts = [line.pop("text") for line in lines]
        if texts[0] != word or " ".join(texts[1:]) != gloss:
            raise Refused("the lines of the plate are not the words of the feed")
        for line, text in zip(lines[1:], texts[1:]):
            line["words"] = len(text.split())
        try:
            src = listen_handover.crop_address(given)
        except ValueError:
            raise Refused("the photograph's address does not have the form of Unsplash's address") from None
        half = {"kind": listen_handover.KIND, "date": day, "publication_id": entry["publication_id"], "half": {**part, "colours": page_colours(photo, colour), "src": src}}
    options.out.write_text(json.dumps(half, ensure_ascii=False, indent=1), "utf-8")
    return f"half of {day}: {manifest['archetype']}, {best[1].lettering}, {best[0]:.2f} from main's plate, {len(tried)} plans" + (" | REHEARSAL ONLY: the photograph's address is invented" if options.src == "invented" else "")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("date", type=lambda text: datetime.date.fromisoformat(text).isoformat())
    parser.add_argument("--photo", type=Path, required=True)
    address = parser.add_mutually_exclusive_group(required=True)
    address.add_argument("--addresses", type=Path)
    address.add_argument("--src")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--branch", default="HEAD")
    parser.add_argument("--main", default="origin/main")
    parser.add_argument("--repo", type=Path, default=REPO)
    options = parser.parse_args()
    no_network()
    try:
        print(make(options))
    except Refused as stop:
        print(f"refused: {stop}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(run_tool("make_half", main))
