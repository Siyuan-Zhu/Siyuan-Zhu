"""What the launch tools share: the files of a folder, its seal, and what may lie in it."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import traceback

SITE = "https://readmeproject.app"
# A folder with this ending is PAGE or QUIET that keeps the hidden page at its address, until the owner has looked at it.
WITH_HIDDEN = "-AND-HIDDEN"
NAMES = ("PAGE", "QUIET", "HIDDEN", "HIDDEN-QUIET", "PAGE" + WITH_HIDDEN, "QUIET" + WITH_HIDDEN)
# Nothing else may lie in a folder that goes up. {night} is the date, or the path that nobody can guess.
PATHS = (r"index\.html|\.htaccess|LICENCES\.txt|privacy/index\.html|a/[\w-]+\.[0-9a-f]{10}\.(?:css|js|svg|woff2)|fonts/OFL-[\w.-]+\.txt"
         r"|{night}/(?:index\.html|night(?:\.[0-9a-f]{10})?\.css|(?:plate|plate-dark|drawing-ink|ink|cast|shade)(?:\.[0-9a-f]{10})?\.webp|(?:drawing|wide|upright|flat)(?:\.[0-9a-f]{10})?\.bin"
         r"|art-(?:64|128|256|512)\.[0-9a-f]{10}\.webp|tab-(?:32|64|180)\.[0-9a-f]{10}\.png)")
HIDDEN_PATHS = PATHS + r"|{night}/(?:photograph\.webp|tone\.m4a)"


def code_of(text: object, default: str = "other") -> str:
    """A name in one shape for a reason: lower case, a-z 0-9 underscore hyphen, 1 to 40 characters."""
    return re.sub(r"[^a-z0-9_-]+", "_", str(text).lower()).strip("_")[:40].strip("_") or default


class Refused(Exception):
    """Stops a tool; the text says why, in one line, and the code names the reason (code_of)."""

    def __init__(self, message: str, code: str = "other") -> None:
        super().__init__(message)
        self.code = code_of(code)


def files(folder: Path) -> dict[str, bytes]:
    """Every file by its path in the folder, hidden ones too."""
    if not folder.is_dir() or folder.is_symlink():
        raise Refused(f"no such folder: {folder.name}")
    found = {}
    for path in sorted(folder.rglob("*")):
        name = path.relative_to(folder).as_posix()
        if path.is_symlink():
            raise Refused(f"a link in the folder: {name}")
        if path.is_file():
            found[name] = path.read_bytes()
        elif not any(path.iterdir()):
            raise Refused(f"an empty folder: {name}")
    return found


def seal_of(found: dict[str, bytes]) -> str:
    rows = "".join(f"{hashlib.sha256(found[name]).hexdigest()}  {name}\n" for name in sorted(found))
    return hashlib.sha256(rows.encode("utf-8")).hexdigest()


def read_seals(out: Path) -> dict:
    try:
        return json.loads((out / "SEALS.json").read_text("utf-8"))
    except (OSError, ValueError):
        raise Refused("SEALS.json is missing or cannot be read") from None


def checked(out: Path, name: str, seal: str | None = None) -> tuple[dict[str, bytes], dict]:
    """The files of a sealed folder and the facts of its making, or Refused. seal is the one that the launch file holds."""
    facts = read_seals(out)
    if name not in NAMES or name not in facts["seals"]:
        raise Refused(f"no sealed folder has the name {name}")
    found, forms = files(out / name), []
    if not name.startswith("HIDDEN"):
        forms.append(PATHS.replace("{night}", re.escape(facts["date"])))
    if "HIDDEN" in name:
        forms.append(HIDDEN_PATHS.replace("{night}", re.escape(facts["hidden"])))
    allowed = re.compile("|".join(forms))
    for path in found:
        if not allowed.fullmatch(path):
            raise Refused(f"unknown file: {path}")
    made = seal_of(found)
    if made != facts["seals"][name]:
        raise Refused(f"{name} is not as it was sealed")
    if seal is not None and seal != made:
        other = next((each for each, value in facts["seals"].items() if value == seal), None)
        raise Refused(f"wrong folder: the seal is that of {other}, not of {name}" if other else f"{name} does not have this seal")
    return found, facts


PATTERN = re.compile(r"(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])")


def redact(text: str) -> str:
    """Any 32 characters of 0-9 and a-f stand as "(hidden)". Seals (64) and commits (40) are longer."""
    return PATTERN.sub("(hidden)", text)


class _Redacted:
    """A stream that never lets a hidden address out (see redact)."""

    def __init__(self, stream) -> None:
        self.stream = stream

    def write(self, text: str) -> int:
        self.stream.write(redact(text))
        return len(text)

    def __getattr__(self, name: str):
        return getattr(self.stream, name)


def run_tool(tool: str, main) -> int:
    """Run main() and end the output with the one status line that a workflow reads: "[TOOL] ok" or "[TOOL] refused=N", with " code=CODE" after a Refused that the tool let through."""
    sys.stdout, sys.stderr = _Redacted(sys.stdout), _Redacted(sys.stderr)
    try:
        code = main()
    except Refused as stop:  # a tool that lets its stop through ends with the stop and its code
        print(f"refused: {stop.code} {stop}")
        print(f"[{tool}] refused=2 code={stop.code}", flush=True)
        return 2
    except Exception as error:  # a fault of the tool itself: no message, as it may hold what must stay private; the class says what it was
        if os.environ.get("LAUNCH_DEBUG") == "1":  # on a machine of ours only, never in a workflow
            traceback.print_exc()
        print(f"[{tool}] failed=1 error={type(error).__name__}", flush=True)
        return 3
    except SystemExit as stop:  # an argument that does not fit, or a main that stops by itself
        code = stop.code if isinstance(stop.code, int) else 0 if stop.code is None else 2
        if isinstance(stop.code, str):
            print(stop.code, file=sys.stderr)
    code = code or 0
    print(f"[{tool}] " + ("ok" if code == 0 else f"refused={code}"), flush=True)
    return code
