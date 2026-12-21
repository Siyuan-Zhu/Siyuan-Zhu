"""Invented editions for the listening page's tests: no real night, word, name or recording."""
import base64
import copy

COLOURS = {
    "dark": {"bg": "#170d0c", "bg_play": "#0a0403", "ink": "#ebe4e3", "quiet": "#908381", "accent": "#bd6c66", "word": None},
    "light": {"bg": "#fcefee", "bg_play": "#e9dedc", "ink": "#221d1c", "quiet": "#6b5f5e", "accent": "#994b46", "word": None},
}


def line(text, align, x, base, size, font, *, upper=False, tracking=0.0, weight=None):
    return {"text": text, "align": align, "x": x, "base": base, "size": size, "tracking": tracking, "upper": upper, "font": font,
            "weight": weight, "lh": round(size * 1.28, 1), "asc": round(size * 0.94, 1), "desc": round(size * 0.3, 1), "cap": round(size * 0.63, 1)}


# template: (height, photo width, photo height, word line, phrase lines)
SETTINGS = {
    "S1_PLATE": (1004.0, 1082, 721, line("Lantern", "center", 600, 830, 100, "caslond"),
                 [line("A light kept for whoever comes late.", "center", 600, 925, 46, "corm_i")]),
    "S1_SLEEVE": (950.0, 938, 624, line("Lantern", "left", 131, 110, 96, "instr_i"),
                  [line("A light kept", "left", 131, 810, 46, "corm"), line("for whoever comes late.", "left", 131, 869, 46, "corm")]),
    "S1_WALL": (620.0, 648, 432, line("Lantern", "left", 768, 360, 62, "marc", upper=True, tracking=0.18),
                [line("A light kept", "left", 768, 430, 36, "corm_i"), line("for whoever comes late.", "left", 768, 476, 36, "corm_i")]),
    "S1_BLEED": (1010.0, 1200, 800, line("Lantern", "left", 60, 900, 80, "gloock"),
                 [line("A light kept for whoever comes late.", "left", 60, 965, 46, "corm_i")]),
    "S1_ENTRY": (915.1, 816, 544, line("Lantern", "left", 192, 705, 60, "instr_i", tracking=-0.01),
                 [line("A light kept", "left", 396.1, 705, 47, "corm"), line("for whoever comes late.", "left", 243.7, 768.9, 47, "corm")]),
    "S1_FRAME": (800.0, 1200, 800, line("Lantern", "center", 600, 390, 92, "instr"),
                 [line("A light kept for whoever comes late.", "center", 600, 470, 44, "corm_i")]),
    "S1_SUBTITLE": (800.0, 1200, 800, line("Lantern", "right", 1142, 96.7, 54, "corm", upper=True, tracking=0.2, weight=500),
                    [line("A light kept for whoever comes late.", "center", 600, 732.8, 52, "corm_i")]),
    "S1_CAESURA": (800.0, 1200, 800, line("Lantern", "left", 322.1, 398, 68, "caslond"),
                   [line("A light kept", "left", 650, 398, 44, "corm_i"), line("for whoever comes late.", "left", 650, 454.3, 44, "corm_i")]),
}
TEMPLATES = tuple(SETTINGS)


PUBLICATION = "0123456789abcdef0123"
# The form of Unsplash's mark for a photograph that was looked up by its id.
IXID = base64.urlsafe_b64encode(b"3|0000|0|1|photo||||||0").decode("ascii").rstrip("=")
PHOTO_SRC = f"https://images.unsplash.com/photo-0000000000000-0123456789ab?ixid={IXID}&ixlib=rb-4.1.0"


def night(template="S1_PLATE", date="2030-02-03"):
    """One complete record, safe to change."""
    height, width, photo_height, word, phrase = copy.deepcopy(SETTINGS[template])
    return {
        "schema_version": 1, "date": date, "word": "Lantern", "phrase": "A light kept for whoever comes late.",
        "template": template, "centred": False, "bar_style": None, "height": height,
        "photo_width": width, "photo_height": photo_height, "lines": {"word": word, "phrase": phrase},
        "ink": {"word": "#ffffff", "phrase": "#fafafa", "stop": "#f0f0f0"} if template in {"S1_FRAME", "S1_SUBTITLE", "S1_CAESURA"} else None,
        "colours": copy.deepcopy(COLOURS),
        "publication_id": PUBLICATION, "plates": {"light": "a" * 64, "dark": "b" * 64},
        "photo": {"src": PHOTO_SRC, "name": "Avery Example",
                  "profile": "https://unsplash.com/@averyexample", "page": "https://unsplash.com/photos/exampleid"},
        "piece": {"schema_version": 1, "date": date, "word": "Lantern", "title": "The Door Left Open", "credit": "by", "maker": "Sample Ensemble",
                  "licence": "CC BY 3.0", "licence_url": "https://creativecommons.org/licenses/by/3.0/", "source": "Jamendo",
                  "url": "https://www.jamendo.com/track/1000001"},
        "recording": {"address": "https://prod-1.storage.jamendo.com/?trackid=1000001&format=mp32", "seconds": 223,
                      "shape": [round(0.2 + 0.006 * step, 2) for step in range(120)]},
    }


def half_of(template="S1_PLATE"):
    """What the edition keeps in private for this night: numbers, known values, colours and one address."""
    record = night(template)
    half = {name: record[name] for name in ("template", "centred", "bar_style", "height", "photo_width", "photo_height", "lines", "ink", "colours")}
    del half["lines"]["word"]["text"]
    for line in half["lines"]["phrase"]:
        line["words"] = len(line.pop("text").split())
    return {**half, "src": record["photo"]["src"]}


def feed_entry(record):
    """The public feed's entry for this record; the fields that the page does not need are left out."""
    photo = record["photo"]
    return {"date": record["date"], "publication_id": record["publication_id"], "artwork_title": record["word"], "gloss": record["phrase"],
            "unsplash_photographer": photo["name"], "unsplash_profile_url": photo["profile"], "artwork_url": photo["page"]}
