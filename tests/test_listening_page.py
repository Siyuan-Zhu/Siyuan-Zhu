"""The listening page check and the check of both published surfaces (README on GitHub, readmeproject.app/<date>/).

No network: every test gives a fake fetch that answers by address.
"""
from html import escape
import io
import socket
import ssl
import urllib.error
import urllib.request

import pytest

from src.site_publish.listening_page import MAX_BYTES, SITE, Answer, fetch_once, page_url, valid_date, verify_page

DAY = "2026-12-20"
AUDIO = "https://prod-1.storage.jamendo.com/?trackid=2327649&format=mp32"


def page(day=DAY, word="Commensality", audio=AUDIO, canonical=None, when=None, ready=True):
    bar = f'<div class="bar" data-state="{"ready" if ready else "late"}" data-seconds="185"></div>' if audio else ""
    sound = f'<audio class="plain" preload="metadata" src="{escape(audio)}"></audio>' if audio else ""
    return (f'<!doctype html><html><head><title>{escape(word)} · 20 December 2026</title>'
            f'<link rel="canonical" href="{canonical or SITE + "/" + day + "/"}"></head><body>{bar}{sound}'
            f'<footer><time class="fdate caps" datetime="{when or day}">20 December 2026</time></footer></body></html>').encode()


def fetcher(answers):
    asked, limits = [], []
    def fetch(url, headers, limit=MAX_BYTES):
        asked.append((url, dict(headers)))
        limits.append(limit)
        found = answers.get(url)
        if isinstance(found, Exception):
            raise found
        return found if found is not None else Answer(404, {}, b"")
    fetch.asked, fetch.limits = asked, limits
    return fetch


SOUND = Answer(206, {"content-type": "audio/mpeg"}, b"ID")


def test_a_music_page_for_the_date_is_music():
    fetch = fetcher({page_url(DAY): Answer(200, {}, page()), AUDIO: SOUND})
    got = verify_page(DAY, "Commensality", fetch)
    assert got.state == "music", got.reason
    assert fetch.asked[1] == (AUDIO, {"Range": "bytes=0-1023"})


def test_a_page_without_audio_is_a_quiet_night():
    got = verify_page(DAY, "Commensality", fetcher({page_url(DAY): Answer(200, {}, page(audio=None))}))
    assert got.state == "quiet", got.reason


@pytest.mark.parametrize("answer, why", [
    (Answer(404, {}, b""), "404"),
    (Answer(301, {"location": SITE + "/"}, b""), "301"),
    (TimeoutError("slow"), "TimeoutError"),
])
def test_no_page_is_missing(answer, why):
    got = verify_page(DAY, "Commensality", fetcher({page_url(DAY): answer}))
    assert got.state == "missing" and why in got.reason


TWICE = page().replace(b"</footer>", b'<time datetime="2026-12-19">19</time></footer>')


@pytest.mark.parametrize("html, why", [
    (page(canonical=SITE + "/2026-12-19/"), "canonical"),
    (page(when="2026-12-19"), "date"),
    (TWICE, "date"),
    (page().replace(b"</head>", b'<link rel="canonical" href="https://readmeproject.app/2026-12-20/"></head>'), "canonical"),
    (page(word="Another"), "word"),
    (page(ready=False), "ready"),
    (page().replace(b"</body>", b'<audio class="plain" src="' + AUDIO.encode() + b'"></audio></body>'), "audio"),
    (page(audio="http://prod-1.storage.jamendo.com/?trackid=2327649&format=mp32"), "audio"),
    (page(audio="https://example.com/a.mp3"), "audio"),
    (page(audio="https://prod-1.storage.jamendo.com:8443/?trackid=2327649&format=mp32"), "audio"),
    (page(audio="https://PROD-1.STORAGE.JAMENDO.COM/?trackid=2327649&format=mp32"), "audio"),
    (page(audio="https://u:p@prod-1.storage.jamendo.com/?trackid=2327649&format=mp32"), "audio"),
    (page(audio="https://evil.com\\@prod-1.storage.jamendo.com/?trackid=2327649&format=mp32"), "audio"),
    (page(audio="https://prod-1.storage.jamendo.com/x\\@evil"), "audio"),
    (page(audio="https://prod-1.storage.jamendo.com/?trackid=2327649&format=mp32&from=a b"), "audio"),
])
def test_a_page_of_another_night_or_with_bad_parts_is_wrong(html, why):
    got = verify_page(DAY, "Commensality", fetcher({page_url(DAY): Answer(200, {}, html), AUDIO: SOUND}))
    assert got.state == "wrong" and why in got.reason, got.reason


@pytest.mark.parametrize("sound", [Answer(403, {}, b""), Answer(206, {"content-type": "text/html"}, b"<html>"), Answer(206, {"content-type": "audio/mpeg"}, b""),
                                   TimeoutError("slow")])
def test_music_that_does_not_answer_with_sound_is_wrong(sound):
    got = verify_page(DAY, "Commensality", fetcher({page_url(DAY): Answer(200, {}, page()), AUDIO: sound}))
    assert got.state == "wrong" and "sound" in got.reason


def test_the_music_request_reads_only_a_little():
    fetch = fetcher({page_url(DAY): Answer(200, {}, page()), AUDIO: SOUND})
    verify_page(DAY, "Commensality", fetch)
    assert fetch.limits == [MAX_BYTES, 4096]


def test_a_broken_answer_is_missing_or_wrong_and_never_raises():
    import http.client
    got = verify_page(DAY, "Commensality", fetcher({page_url(DAY): http.client.IncompleteRead(b"x")}))
    assert got.state == "missing"
    got = verify_page(DAY, "Commensality", fetcher({page_url(DAY): Answer(200, {}, page()), AUDIO: http.client.BadStatusLine("x")}))
    assert got.state == "wrong"


def test_the_music_host_is_the_page_builder_s():
    from src.sound.edition import JAMENDO_HOST
    from src.site_publish import listening_page
    assert listening_page.JAMENDO_HOST == JAMENDO_HOST


def test_a_page_too_big_is_wrong():
    got = verify_page(DAY, "Commensality", fetcher({page_url(DAY): Answer(200, {}, page() + b" " * 2_000_001)}))
    assert got.state == "wrong" and "big" in got.reason


@pytest.mark.parametrize("bad", ["2026-12-20/../x", "2026-02-30", "20261220", " 2026-12-20", "2026-12-20\n", ""])
def test_the_address_is_built_only_from_a_real_date(bad):
    with pytest.raises(ValueError):
        valid_date(bad)
    with pytest.raises(ValueError):
        page_url(bad)


def test_the_site_is_the_one_the_page_builder_knows():
    from src.sound.listen_page import SITE as built
    assert SITE == built and page_url(DAY) == "https://readmeproject.app/2026-12-20/"


# check_published.py

def load_check():
    from scripts import check_published
    return check_published


def readme(day=DAY, word="Commensality", link=True, href=None, alt_text=None):
    alt = escape(alt_text if alt_text is not None else f"{word} — Making room together around a winter table.")
    listen = f' · <a href="{href or page_url(day)}">Listen</a>' if link else ""
    return (f'<img src="./assets/daily_pulse_light.webp?v={day}-dcfb7527#gh-light-mode-only" width="100%" alt="{alt}">'
            f'<img src="./assets/daily_pulse_dark.webp?v={day}-dcfb7527#gh-dark-mode-only" width="100%" alt="{alt}">\n'
            f'<p align="left"><sub>Photo by <a href="https://unsplash.com/@x">X</a> · <a href="./docs/resonance.md">RESONANCE</a>{listen}</sub></p>')


def run(capsys, text, answers, *extra, readmes=None, slept=None):
    check = load_check()
    texts = iter(readmes or [text])
    last = {"text": text}
    def read_readme():
        last["text"] = next(texts, last["text"])
        return last["text"]
    code = check.main([DAY, *extra], fetch=fetcher(answers), read_readme=read_readme, sleep=(slept.append if slept is not None else lambda s: None))
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1 and out[0].startswith(f"[published] {DAY} readme: ") and " · site: " in out[0]
    return code, out[0]


MUSIC = {page_url(DAY): Answer(200, {}, page()), AUDIO: SOUND}
QUIET = {page_url(DAY): Answer(200, {}, page(audio=None))}


def test_both_surfaces_with_the_link_is_green(capsys):
    code, line = run(capsys, readme(), MUSIC)
    assert code == 0 and line.endswith(" · green") and "dcfb7527" in line and "readmeproject.app/2026-12-20/" in line


def test_a_quiet_night_without_a_link_is_green_only_while_the_switch_is_off(capsys):
    code, line = run(capsys, readme(link=False), QUIET, "--expect-link", "no")
    assert code == 0 and line.endswith(" · green") and "quiet" in line
    code, line = run(capsys, readme(link=False), QUIET)
    assert code == 1 and "no link to the listening page" in line


def test_a_quiet_night_is_linked_like_a_music_night(capsys):
    """David, 20 Dec: the picture opens the night's page every night it answers, music or not (PR 228)."""
    code, line = run(capsys, readme(), QUIET)
    assert code == 0 and line.endswith(" · green") and "link to readmeproject.app/2026-12-20/" in line


def test_the_plate_link_is_read_as_the_night_s_link(capsys):
    plate = ('<a href="https://readmeproject.app/2026-12-20/" title="Commensality · 20 December 2026"><picture>'
             '<source media="(prefers-color-scheme: dark)" srcset="./assets/daily_pulse_dark.webp?v=2026-12-20-dcfb7527">'
             '<img src="./assets/daily_pulse_light.webp?v=2026-12-20-dcfb7527" width="100%" '
             'alt="Commensality — Making room together around a winter table."></picture></a>')
    code, line = run(capsys, plate, QUIET)
    assert code == 0 and "edition 2026-12-20 dcfb7527, link to readmeproject.app/2026-12-20/" in line


def test_wait_sees_the_link_arrive_on_a_quiet_night(capsys):
    slept = []
    code, line = run(capsys, None, QUIET, "--wait", "90", readmes=[readme(link=False), readme()], slept=slept)
    assert code == 0 and line.endswith(" · green") and slept == [30]


@pytest.mark.parametrize("text, answers, surface", [
    (readme(day="2026-12-19"), MUSIC, "readme:"),
    (readme(link=False), MUSIC, "readme:"),
    (readme(href=SITE + "/2026-12-19/"), MUSIC, "readme:"),
    (readme(href=SITE + "/"), MUSIC, "readme:"),
    (readme(), {}, "site:"),
    (readme(link=False), {}, "site:"),
    (readme(word="Another"), MUSIC, "word"),
])
def test_a_missing_or_mismatched_surface_is_red_and_named(capsys, text, answers, surface):
    code, line = run(capsys, text, answers)
    assert code == 1 and line.endswith(" · red") and surface in line.split(" · red")[0], line


def test_a_dead_link_is_red_on_the_readme(capsys):
    code, line = run(capsys, readme(), {})
    assert code == 1 and "dead link" in line


def test_wait_sees_the_link_arrive(capsys):
    slept = []
    code, line = run(capsys, None, MUSIC, "--wait", "90", readmes=[readme(link=False), readme(link=False), readme()], slept=slept)
    assert code == 0 and line.endswith(" · green") and slept == [30, 30]


def test_wait_ends_red_when_the_link_never_comes(capsys):
    slept = []
    code, line = run(capsys, readme(link=False), MUSIC, "--wait", "70", slept=slept)
    assert code == 1 and "no link" in line and slept == [30, 30, 10]


def test_wait_also_waits_for_a_late_edition(capsys):
    code, line = run(capsys, None, MUSIC, "--wait", "60", readmes=[readme(day="2026-12-19", word="Yesterday", link=False), readme()])
    assert code == 0 and line.endswith(" · green")


def test_a_readme_that_stops_answering_while_waiting_is_unreadable(capsys):
    check = load_check()
    answers = iter([readme(link=False)])
    def read_readme():
        try:
            return next(answers)
        except StopIteration:
            raise OSError("403 rate limit") from None
    code = check.main([DAY, "--wait", "60"], fetch=fetcher(MUSIC), read_readme=read_readme, sleep=lambda s: None)
    line = capsys.readouterr().out.strip()
    assert code == 1 and "unreadable" in line and line.endswith(" · red")


@pytest.mark.parametrize("bad", ["2026-13-45", "x", "2026-12-20/../a"])
def test_a_bad_date_is_a_red_line_not_a_traceback(capsys, bad):
    check = load_check()
    code = check.main([bad], fetch=fetcher(MUSIC), read_readme=lambda: readme(), sleep=lambda s: None)
    out = capsys.readouterr().out.strip().splitlines()
    assert code == 1 and len(out) == 1 and out[0].startswith("[published] ") and out[0].endswith(" · red")


@pytest.mark.parametrize("argv", [[DAY, "--wait", "-5"], [DAY, "--wait", "x"], [DAY, "--expect-link", "maybe"], []])
def test_bad_arguments_are_a_red_line(capsys, argv):
    code = load_check().main(argv, fetch=fetcher(MUSIC), read_readme=lambda: readme(), sleep=lambda s: None)
    out = capsys.readouterr().out.strip().splitlines()
    assert code == 1 and len(out) == 1 and out[0].startswith("[published] ") and out[0].endswith(" · red")


def test_an_incomplete_readme_read_is_red(capsys):
    import http.client
    check = load_check()
    def broken():
        raise http.client.IncompleteRead(b"x")
    assert check.main([DAY], fetch=fetcher(MUSIC), read_readme=broken, sleep=lambda s: None) == 1
    assert "unreadable" in capsys.readouterr().out


@pytest.mark.parametrize("extra", [
    '<a href="https://READMEPROJECT.app/2026-12-19/">x</a>',
    "<a href='https://readmeproject.app/2026-12-19/'>x</a>",
    "[x](https://readmeproject.app/2026-12-19/)",
    '<a href="//readmeproject.app/2026-12-19/">x</a>',
])
def test_every_form_of_a_link_to_the_site_is_seen(capsys, extra):
    code, line = run(capsys, readme(link=False) + extra, QUIET)
    assert code == 1 and "readme:" in line


@pytest.mark.parametrize("extra", [
    f'<a href="https://evil.example/?r={SITE}/{DAY}/">Listen</a>',
    f'<a href="https://notreadmeproject.app/{DAY}/">Listen</a>',
])
def test_a_link_inside_another_address_is_not_the_link(capsys, extra):
    code, line = run(capsys, readme(link=False) + extra, MUSIC)
    assert code == 1 and "no link" in line


def test_the_same_link_twice_is_red(capsys):
    code, line = run(capsys, readme() + f' <a href="{page_url(DAY)}">again</a>', MUSIC)
    assert code == 1 and "wrong address" in line


def test_many_links_are_shown_short(capsys):
    code, line = run(capsys, readme(link=False) + "".join(f' <a href="{SITE}/x{n}/">x</a>' for n in range(50)), QUIET)
    assert code == 1 and "+47 more" in line and len(line) < 800


@pytest.mark.parametrize("alt", ["", " — no word"])
def test_a_readme_without_the_edition_word_is_red(capsys, alt):
    empty = {page_url(DAY): Answer(200, {}, page(word="", audio=None))}
    code, line = run(capsys, readme(link=False, alt_text=alt), empty)
    assert code == 1 and "no edition word" in line.split(" · site: ")[0]


def test_the_page_check_refuses_an_empty_word():
    got = verify_page(DAY, "", fetcher({page_url(DAY): Answer(200, {}, page(word="", audio=None))}))
    assert got.state == "wrong"


def test_a_commented_out_link_is_not_a_link(capsys):
    code, line = run(capsys, readme(link=False) + f"<!-- <a href=\"{page_url(DAY)}\">Listen</a> -->", MUSIC)
    assert code == 1 and "no link" in line


def test_readme_text_cannot_add_a_line(capsys):
    forged = readme(href=SITE + "/x&#10;[published] 2026-12-20 readme: ok · site: ok · green")
    code, line = run(capsys, forged, MUSIC)
    assert code == 1 and line.endswith(" · red")


def test_with_the_switch_off_a_missing_link_is_named_and_not_red(capsys):
    code, line = run(capsys, readme(link=False), MUSIC, "--expect-link", "no")
    assert code == 0 and "switch off" in line


def test_an_unreadable_readme_is_red(capsys):
    check = load_check()
    def broken():
        raise OSError("api down")
    code = check.main([DAY], fetch=fetcher(MUSIC), read_readme=broken, sleep=lambda s: None)
    line = capsys.readouterr().out.strip()
    assert code == 1 and line.startswith(f"[published] {DAY} readme: unreadable") and line.endswith(" · red")


# the real request, against a local server

@pytest.fixture
def local():
    import http.server
    import threading
    routes = {}
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            status, headers, body = routes.get(self.path, (404, {}, b""))
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *args):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", routes
    server.shutdown()


def test_fetch_once_never_follows_a_redirect(local):
    base, routes = local
    routes["/a"] = (302, {"Location": base + "/b"}, b"")
    routes["/b"] = (200, {}, b"followed")
    answer = fetch_once(base + "/a", {})
    assert answer.status == 302 and answer.body == b""


def test_fetch_once_reads_at_most_its_limit_plus_one(local):
    base, routes = local
    routes["/big"] = (200, {"Content-Type": "text/html"}, b"x" * 50_000)
    assert len(fetch_once(base + "/big", {}, limit=1000).body) == 1001


def test_fetch_once_gives_an_error_status_as_an_answer(local):
    base, routes = local
    routes["/gone"] = (410, {}, b"gone")
    assert fetch_once(base + "/gone", {}).status == 410


def test_the_readme_is_read_raw_from_the_api_with_the_token(monkeypatch):
    check = load_check()
    seen = {}
    class Reply:
        status = 200
        def read(self, n):
            return b"text"
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
    def opened(request, timeout):
        seen.update(url=request.full_url, headers={k.lower(): v for k, v in request.header_items()}, timeout=timeout)
        return Reply()
    monkeypatch.setenv("GH_TOKEN", "t0ken")
    monkeypatch.setattr(check, "_open", opened)
    assert check.read_readme_from_github() == "text"
    assert seen["url"] == "https://api.github.com/repos/Siyuan-Zhu/Siyuan-Zhu/contents/README.md?ref=main"
    assert seen["headers"]["accept"] == "application/vnd.github.raw" and seen["headers"]["authorization"] == "Bearer t0ken"


def test_a_strange_repository_name_is_refused(monkeypatch):
    check = load_check()
    monkeypatch.setenv("TARGET_REPO_SLUG", "a/b/../c")
    with pytest.raises(ValueError):
        check.read_readme_from_github()


def test_the_workflow_hands_the_date_and_the_link_rule_through_the_environment(monkeypatch, capsys):
    monkeypatch.setenv("NIGHT_CHECKED", DAY)
    monkeypatch.setenv("EXPECT_LINK", "no")
    check = load_check()
    code = check.main([], fetch=fetcher(MUSIC), read_readme=lambda: readme(link=False), sleep=lambda s: None)
    assert code == 0 and DAY in capsys.readouterr().out



# 21 Dec: the link run from GitHub said only "the page did not answer (URLError)" while the page answered 200 from the Mac. The class of
# the wrapped fault and its errno tell a refused or reset connection, a name lookup, a timeout and a TLS failure apart.

@pytest.mark.parametrize("raised, said", [
    (lambda: urllib.error.URLError(ConnectionResetError(104, "Connection reset by peer")), "URLError ConnectionResetError errno 104"),
    (lambda: urllib.error.URLError(socket.gaierror(-3, "Temporary failure in name resolution")), "URLError gaierror errno -3"),
    (lambda: urllib.error.URLError(ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")),
     "URLError SSLCertVerificationError errno 1"),
    (lambda: urllib.error.URLError("timed out"), "URLError timed out"),
    (lambda: TimeoutError("The read operation timed out"), "TimeoutError"),
    (lambda: urllib.error.URLError("https://readmeproject.app/secret path"), "URLError"),
])
def test_a_page_that_does_not_answer_says_how(raised, said):
    def fetch(url, headers, limit=0):
        raise raised()
    page = verify_page("2026-12-21", "Interstice", fetch)
    assert (page.state, page.reason) == ("missing", f"the page did not answer ({said})")



def test_the_text_of_a_refusal_is_read(monkeypatch):
    refusal = urllib.error.HTTPError("u", 403, "no", {}, io.BytesIO(b"<title>Checking your browser before accessing</title>"))
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", lambda self, request, timeout: (_ for _ in ()).throw(refusal))
    assert verify_page("2026-12-21", "Interstice").answered is False


def test_answered_is_true_when_the_answer_is_about_the_page():
    def raising(url, headers, limit=0):
        raise urllib.error.URLError(ConnectionResetError(104, "reset"))
    def status(code):
        return lambda url, headers, limit=0: Answer(code, {}, b"")
    assert verify_page("2026-12-21", "Interstice", raising).answered is False
    assert verify_page("2026-12-21", "Interstice", status(404)).answered is True
    assert verify_page("2026-12-21", "Interstice", status(403)).answered is True   # a plain refusal: a broken page of ours gives it too


@pytest.mark.parametrize("reply", [Answer(429, {}, b""), *(Answer(status, {}, b"<title>Checking your browser before accessing. Just a moment...</title>") for status in (200, 403, 503))])
def test_a_host_that_tests_its_visitors_says_nothing_about_the_page(reply):
    page = verify_page("2026-12-21", "Interstice", lambda url, headers, limit=0: reply)
    assert (page.state, page.reason, page.answered) == ("missing", f"the page did not answer (the host tests its visitors, {reply.status})", False)
