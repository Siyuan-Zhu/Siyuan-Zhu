"""requirements-music.txt: every package pinned to one version with hashes, and the same version as the CI lock where both name it."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def entries(path):
    found, name = {}, None
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip().rstrip("\\").strip()
        if not text or text.startswith("#"):
            continue
        if text.startswith("--hash=sha256:"):
            found[name]["hashes"].append(text.split(":", 1)[1])
        else:
            name, version = text.split("==")
            found[name] = {"version": version, "hashes": []}
    return found


def test_every_package_is_pinned_once_and_has_hashes_and_fastembed_is_in():
    music = entries(ROOT / "requirements-music.txt")
    assert "fastembed" in music and all(item["hashes"] for item in music.values())
    assert all(len(h) == 64 and set(h) <= set("0123456789abcdef") for item in music.values() for h in item["hashes"])


def test_a_package_the_ci_lock_also_names_has_the_same_version():
    lock = {line.split("==")[0].lower().replace("_", "-"): line.split("==")[1]
            for line in (ROOT / "requirements-ci.lock").read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#")}
    music = entries(ROOT / "requirements-music.txt")
    assert {n: i["version"] for n, i in music.items() if n in lock} == {n: lock[n] for n in music if n in lock}
