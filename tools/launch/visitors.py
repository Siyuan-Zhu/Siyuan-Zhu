"""Simulated visitors: each opens the page and loads what a browser loads from our own address. Nobody else is asked.

  visitors.py OUT NAME --local http://127.0.0.1:PORT [--steps 10,50,200]
  visitors.py OUT NAME --host --rules "WHERE AND WHEN THE HOST'S RULES WERE READ" [--steps 10,50]     only the lead

All visitors of a step start together. The run ends at the first error, at the first page that has other bytes than the sealed folder, and
when the page needs 1 second or more at the 95th of 100; then no later step starts. Exit code 0 all steps whole, 1 stopped, 2 wrong use.
The host's rules (HOST-RULES.md, read 19 December 2026) name no number for this and leave it to the host's "sole and absolute discretion". The
lead decided: on the host 10, a pause of two minutes, then 50, and never more; 200 only on this machine. All visitors come from one line and one address, which the host may take
for an attack; a stop for that reason says nothing about real visitors.
"""
import argparse
import http.client
import math
from pathlib import Path
import re
import threading
import time
from urllib.parse import urlsplit

from check_live import AGENT, HERE_ONLY
from folders import SITE, Refused, checked, run_tool

MOST, MOST_ON_THE_HOST = 200, 50
SLOW = 1.0
PAUSE = 120


def loads(found: dict[str, bytes], front: str) -> list[str]:
    """The files of ours that a browser loads for this page: style, scripts, fonts, icon, drawing. The plate loads only when the photograph fails."""
    html = found[front + "index.html"].decode("utf-8")
    named = re.findall(r'(?:src|href|data-file|data-ink)="/([^"]+)"', html)
    for style in [name for name in named if name.endswith(".css")]:
        named += [name for name in re.findall(r"url\(/([^)]+)\)", found[style].decode("utf-8")) if name in named]
    return [name for name in dict.fromkeys(named) if name in found and not re.search(r"/plate(?:-dark)?(?:\.[0-9a-f]{10})?\.webp$", name)]


class Step:
    def __init__(self, base: str, page: str, assets: list[str], found: dict[str, bytes], count: int) -> None:
        self.base, self.page, self.assets, self.found, self.count = urlsplit(base), page, assets, found, count
        self.stop, self.lock, self.together = threading.Event(), threading.Lock(), threading.Barrier(count)
        self.errors: list[str] = []
        self.first: list[float] = []
        self.whole: list[float] = []
        self.sent = 0

    def fail(self, why: str) -> None:
        with self.lock:
            self.errors.append(why)
        self.stop.set()

    def visit(self) -> None:
        kind = http.client.HTTPSConnection if self.base.scheme == "https" else http.client.HTTPConnection
        line, where = kind(self.base.netloc, timeout=20), "/" + self.page
        try:
            self.together.wait(30)
            began, first = time.monotonic(), None
            for path in [self.page, *self.assets]:
                if self.stop.is_set():
                    return
                where = "/" + path
                line.request("GET", where, headers={"User-Agent": AGENT})
                answer = line.getresponse()
                body = answer.read()
                if answer.status != 200:
                    return self.fail(f"{where} answers {answer.status}")
                if body != self.found[path + "index.html" if path == self.page else path]:
                    return self.fail(f"{where} has other bytes")
                first = first or time.monotonic() - began
                with self.lock:
                    self.sent += len(body)
            with self.lock:
                self.first.append(first)
                self.whole.append(time.monotonic() - began)
        except (OSError, http.client.HTTPException, threading.BrokenBarrierError) as error:
            self.fail(f"{where}: {type(error).__name__}")
        finally:
            line.close()

    def run(self) -> tuple[bool, str]:
        visitors = [threading.Thread(target=self.visit) for _ in range(self.count)]
        for each in visitors:
            each.start()
        for each in visitors:
            each.join()
        late = [sorted(times)[math.ceil(.95 * len(times)) - 1] if times else float("nan") for times in (self.first, self.whole)]
        slow = not self.errors and late[0] >= SLOW
        line = f"visitors={self.count} whole={len(self.whole)} errors={len(self.errors)} page_p95={late[0]:.2f}s all_files_p95={late[1]:.2f}s sent={self.sent / 1e6:.1f}MB"
        return not self.errors and not slow, line + (f" | stopped: {self.errors[0]}" if self.errors else " | stopped: too slow" if slow else "")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path)
    parser.add_argument("name")
    place = parser.add_mutually_exclusive_group(required=True)
    place.add_argument("--local")
    place.add_argument("--host", action="store_true")
    parser.add_argument("--rules")
    parser.add_argument("--steps")
    options = parser.parse_args()
    try:
        most, given = MOST_ON_THE_HOST if options.host else MOST, options.steps or ("10,50" if options.host else "10,50,200")
        steps = [int(step) for step in given.split(",")] if re.fullmatch(r"\d+(,\d+)*", given) else []
        if not steps or steps != sorted(set(steps)) or not 1 <= steps[0] <= steps[-1] <= most:
            raise Refused(f"steps rise from 1 to {most} at most" + (" on the host" if options.host else ""))
        if options.local is not None and not HERE_ONLY.fullmatch(options.local):
            raise Refused("--local takes http://127.0.0.1:PORT only")
        if options.host and len((options.rules or "").strip()) < 10:
            raise Refused("--host needs --rules: where and when the host's rules were read")
        found, facts = checked(options.out, options.name)
    except Refused as stop:
        print(f"refused: {stop}")
        return 2
    page = facts["hidden"] + "/" if options.name.startswith("HIDDEN") else ""
    assets = loads(found, page)
    if options.host:
        each = (len(found[page + "index.html"]) + sum(len(found[name]) for name in assets)) / 1e6
        print(f"host rules: {options.rules.strip()} | {sum(steps)} visits, {sum(steps) * (1 + len(assets))} requests, about {sum(steps) * each:.0f} MB", flush=True)
    for number, count in enumerate(steps):
        if number and options.host:
            time.sleep(PAUSE)
        good, line = Step(SITE if options.host else options.local, page, assets, found, count).run()
        print(line, flush=True)
        if not good:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(run_tool("visitors", main))
