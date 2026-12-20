"""A stand-in for the host on this machine: the real Apache with the folder's own .htaccess, and a second small server that answers for every other place.

usage: local_server.py FOLDER PORT STAND_IN_PORT [WRONG.json]   (stop it with Ctrl-C)
Both listen on 127.0.0.1 only. WRONG.json names addresses that shall answer wrongly: {"https://...": {"status": 404}}.
Not the same as the host: no https, no edge cache, no bot check, and the host's server is not Apache.
"""
import atexit
import json
import os
import platform
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import unquote

from folders import Refused, redact, run_tool

# Where Apache lives: macOS has its own, Debian and Ubuntu (apt install apache2) another. APACHE_BIN and APACHE_MODULES win.
DEFAULTS = {"Darwin": ("/usr/sbin/httpd", "/usr/libexec/apache2")}
LINUX = ("/usr/sbin/apache2", "/usr/lib/apache2/modules")
MIME_TYPES = ("/etc/apache2/mime.types", "/etc/mime.types")


def apache_paths(environ=None, system: str | None = None) -> tuple[str, str]:
    """The Apache binary and the folder of its modules."""
    environ = os.environ if environ is None else environ
    binary, modules = DEFAULTS.get(system or platform.system(), LINUX)
    return environ.get("APACHE_BIN") or binary, environ.get("APACHE_MODULES") or modules


def module_lines(modules: str) -> str:
    """A LoadModule line for each needed module that is a file there; one that is built into the binary has none."""
    return "\n".join(f"LoadModule {name} {modules}/{file}" for name, file in NEEDED.items() if (Path(modules) / file).is_file())


def types_line(candidates=MIME_TYPES) -> str:
    return next((f'TypesConfig "{path}"' for path in candidates if Path(path).is_file()), "")
CONF = """ServerName 127.0.0.1
Listen 127.0.0.1:{port}
{modules}
ServerRoot "{work}"
DefaultRuntimeDir "{work}"
PidFile "{work}/pid"
DocumentRoot "{folder}"
DirectoryIndex index.html
{types}
AddType audio/mp4 .m4a
ErrorLog "{work}/errors"
LogLevel warn
KeepAlive On
MaxKeepAliveRequests 0
MaxRequestWorkers 256
ServerLimit 256
StartServers 16
<Directory "{folder}">
  AllowOverride All
  Options FollowSymLinks
  Require all granted
</Directory>
"""
NEEDED = {"mpm_prefork_module": "mod_mpm_prefork.so", "unixd_module": "mod_unixd.so", "authz_core_module": "mod_authz_core.so", "dir_module": "mod_dir.so",
          "mime_module": "mod_mime.so", "headers_module": "mod_headers.so", "rewrite_module": "mod_rewrite.so", "alias_module": "mod_alias.so",
          "setenvif_module": "mod_setenvif.so", "autoindex_module": "mod_autoindex.so"}


class Apache:
    """Serves whatever the folder holds at that moment; put() exchanges the whole content, as an upload does."""

    def __init__(self, folder: Path, port: int) -> None:
        self.work = Path(tempfile.mkdtemp(prefix="apache-")).resolve()
        self.root, self.base = self.work / "site", f"http://127.0.0.1:{port}"
        self.put(folder)
        conf = self.work / "conf"
        binary, modules = apache_paths()
        conf.write_text(CONF.format(port=port, modules=module_lines(modules), types=types_line(), work=self.work, folder=self.root))
        # A session of its own: when Apache stops it ends its whole process group, which would be ours too.
        self.stopped = False
        try:
            self.process = subprocess.Popen([binary, "-f", str(conf), "-DFOREGROUND"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            shutil.rmtree(self.work, ignore_errors=True)
            raise Refused("Apache does not start") from None
        atexit.register(self.stop)
        for _ in range(100):
            # Something else may answer on the port: only an Apache that is still ours counts.
            if self.process.poll() is not None:
                break
            if not (self.work / "pid").exists():  # Apache writes it when it is up
                time.sleep(.05)
                continue
            try:
                urllib.request.urlopen(self.base + "/LICENCES.txt", timeout=1).read()
            except urllib.error.HTTPError:
                pass
            except OSError:
                time.sleep(.05)
                continue
            if self.process.poll() is None:
                return
            break
        log = self.work / "errors"
        last = "\n".join(log.read_text("utf-8", errors="replace").splitlines()[-5:]) if log.exists() else ""
        self.stop()
        raise Refused("Apache does not start: " + redact(last))

    def put(self, folder: Path) -> None:
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.copytree(folder, self.root)

    def signal_group(self, number: int) -> None:
        """Apache's workers are in its group, and a stopped parent can leave them."""
        try:
            os.killpg(self.process.pid, number)
        except OSError:
            pass

    def stop(self) -> None:
        if self.stopped:
            return
        self.stopped = True
        if self.process.poll() is None:
            self.process.terminate()
            self.signal_group(signal.SIGTERM)
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.signal_group(signal.SIGKILL)
                self.process.wait()
        shutil.rmtree(self.work, ignore_errors=True)


class StandIn:
    """Answers GET /ADDRESS for an address of another host. wrong changes single answers: address -> {status, type, body, location}."""

    def __init__(self, port: int, licence: str = "https://creativecommons.org/licenses/by/3.0/") -> None:
        self.wrong: dict[str, dict] = {}
        self.asked: list[tuple[float, str, dict]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                address = unquote(self.path[1:])
                outer.asked.append((time.monotonic(), address, dict(self.headers)))
                answer = {"status": 200, "type": "text/html", "body": "<p>a page</p>"}
                if "storage.jamendo.com" in address:
                    answer = {"status": 206, "type": "audio/mpeg", "body": "ID3" + "x" * 500}
                elif "images.unsplash.com" in address:
                    answer = {"status": 200, "type": "image/webp", "body": "RIFFxxxxWEBP"}
                elif "www.jamendo.com/track/" in address:
                    answer["body"] = f'<a rel="license" href="{licence.replace("https", "http")}">licence</a>'
                answer |= outer.wrong.get(address, {})
                self.send_response(answer["status"])
                self.send_header("Content-Type", answer["type"])
                if "location" in answer:
                    self.send_header("Location", answer["location"])
                self.end_headers()
                self.wfile.write(answer["body"].encode())

            def log_message(self, *_: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def main() -> int:
    if len(sys.argv) not in (4, 5):
        raise SystemExit(__doc__)
    folder = Path(sys.argv[1]).resolve()
    if not folder.is_dir():
        raise Refused(f"no such folder: {folder.name}")
    for number in (signal.SIGTERM, signal.SIGINT):  # before anything starts, so that no Apache is left behind
        signal.signal(number, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    others = StandIn(int(sys.argv[3]))
    site = None
    try:
        if len(sys.argv) == 5:
            others.wrong = json.loads(Path(sys.argv[4]).read_text("utf-8"))
        site = Apache(folder, int(sys.argv[2]))
        print(f"site {site.base}  others {others.base}  stop with Ctrl-C", flush=True)
        site.process.wait()
    except KeyboardInterrupt:
        pass
    finally:
        if site:
            site.stop()
        others.stop()
    return 0


if __name__ == "__main__":
    def guarded() -> int:
        try:
            return main()
        except Refused as stop:
            print(f"refused: {stop}")
            return 2
    raise SystemExit(run_tool("local_server", guarded))
