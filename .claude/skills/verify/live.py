"""live.py OUT right|redirect|yesterday: ask a small local site if it shows the edition, as the last step of an upload does."""

import hashlib
import http.server
from pathlib import Path
import shutil
import sys
import threading

from src.sound import live
from src.sound.listen_page import build_site
from src.zeitgeist.soundtrack import public_json
from tests import listen_records

DAY, BEFORE = "2030-02-03", "2030-02-02"


class Host(http.server.SimpleHTTPRequestHandler):
    """Like the real host: an address without a page leads to the front page."""

    def do_GET(self):
        if self.path.endswith("/") and not Path(self.translate_path(self.path), "index.html").is_file():
            self.send_response(302)
            self.send_header("Location", "/")
            self.end_headers()
        else:
            super().do_GET()

    def log_message(self, *_):
        pass


def main() -> int:
    out, case = Path(sys.argv[1]), sys.argv[2]
    plates, root = out / "plates", out / "checkout"
    for folder in (plates, root / "assets", root / "data/listen"):
        folder.mkdir(parents=True)
    records = {}
    for day in (DAY, BEFORE):
        records[day] = listen_records.night(date=day)
        for name, ending in (("light", ""), ("dark", "-dark")):
            picture = f"{day} {name}".encode()
            (plates / f"{day}{ending}.webp").write_bytes(picture)
            records[day]["plates"][name] = hashlib.sha256(picture).hexdigest()
    build_site(records.values() if case != "redirect" else [records[BEFORE]], plates, out / "site")
    if case == "yesterday":
        shutil.copyfile(out / "site" / BEFORE / "index.html", out / "site/index.html")
    (root / "assets/pulse_manifest.json").write_bytes(public_json({"date": DAY, "publication_id": records[DAY]["publication_id"]}))
    (root / f"data/listen/{DAY}.json").write_bytes(public_json(records[DAY]))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), lambda *a: Host(*a, directory=str(out / "site")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    code = live.main(["--repo-root", str(root)], base=f"http://127.0.0.1:{server.server_port}")
    if (root / "data/listen_live.json").exists() != (code == 0):
        raise SystemExit("the record and the answer do not agree")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
