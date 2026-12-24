"""The pages that the art director gets to see: built by the night's own code, with the browser replaced."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from PIL import Image

from src.site_publish import director_pages
from src.site_publish.director_pages import OFFERED, pages, picture
from src.sound.compose import Candidate
from tests.listen_records import night
from tests.test_moves_browser.make_site import photograph

DAY = "2030-02-03"


def as_file(image: Image.Image, kind: str) -> bytes:
    data = io.BytesIO()
    image.save(data, kind)
    return data.getvalue()


class PagesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.record = Path(folder.name), night("S1_BLEED", DAY)
        self.photograph = as_file(photograph(), "JPEG")
        for name, ending, tone in (("light", "", 236), ("dark", "-dark", 24)):
            plate = as_file(Image.new("RGB", (1200, 960), (tone, tone, tone)), "WEBP")
            (self.folder / f"{DAY}{ending}.webp").write_bytes(plate)
            self.record["plates"][name] = hashlib.sha256(plate).hexdigest()
        self.asked = []

    def build(self, *names, offered=OFFERED, marks=None, found=(), said=0, **more):
        """pages() with these candidates, a browser that says what is given, and measurements that find what is given."""
        def browser(words, env, **_):
            self.asked.append((words, env))
            running = mock.MagicMock(pid=0, returncode=said)
            running.__enter__.return_value = running
            running.communicate.return_value = (None, "no Chrome")
            if isinstance(said, Exception):
                running.communicate.side_effect = said
                return running
            seen = Path(words[-1])
            seen.mkdir()
            for size, shape in (("wide", (1440, 1200)), ("phone", (390, 900))):
                Image.new("RGB", shape, (40, 40, 40)).save(seen / f"{size}-shown.png")
            (seen / "measured.json").write_text(json.dumps({"sizes": {"wide": {"marks": {"space": "aside"}}}}))
            return running
        with mock.patch.object(director_pages, "candidates", return_value=[Candidate(name, None, "") for name in names]), \
                mock.patch.object(director_pages.subprocess, "Popen", browser), mock.patch.object(director_pages.os, "killpg") as self.killed, mock.patch.object(director_pages, "faults", side_effect=lambda *given: self.asked.append(given) or found):
            return pages(self.record, self.folder, self.photograph, marks or {"moves": {"kind": "none"}}, self.folder / f"work{len(self.asked)}", offered, **more)

    def test_a_page_that_passed_comes_with_its_composition_and_its_picture(self):
        (page,), refused = self.build("space: whole")
        self.assertEqual((page.name, page.composition, refused), ("space: whole", "beside", {}))
        with Image.open(io.BytesIO(page.picture)) as sheet:
            self.assertEqual(sheet.size, (1200 + 24 + 347, 750))

    def test_only_accepted_pages_are_built_unless_every_one_is_asked_for(self):
        self.assertEqual([page.name for page in self.build("space: whole", "space: aside", "space: light")[0]], ["space: whole"])
        self.assertEqual(len(self.build("space: whole", "space: aside", offered=None)[0]), 2)

    def test_a_page_with_a_fault_is_refused_with_what_was_found(self):
        self.assertEqual(self.build("space: whole", found=["phone: whole: no word"]), ([], {"space: whole": ["phone: whole: no word"]}))

    def test_a_page_that_the_launch_builder_would_refuse_for_its_weight_is_never_shown(self):
        with mock.patch.object(director_pages, "MOST_BYTES", 1000):
            good, refused = self.build("space: whole")
        self.assertEqual((good, self.asked), ([], []))   # and no browser is started for it
        self.assertRegex(refused["space: whole"][0], r"^it weighs \d+ kB, the most is 1 kB\Z")
        launch = (Path(__file__).parents[1] / "tools/launch/make_first.py").read_text("utf-8")
        self.assertIn(f"LIMIT = {director_pages.MOST_BYTES:_}", launch)

    def test_a_page_that_fell_back_is_never_shown_as_the_one_that_was_asked_for(self):
        good, refused = self.build("space: whole", "space: light")   # a photograph without its light
        with mock.patch.object(director_pages, "fell_back", return_value=True):
            self.assertEqual(self.build("space: light", offered=None)[1], {"space: light": ["it fell back to the whole photograph"]})
        self.assertIn("space: whole", [page.name for page in good])

    def test_one_page_that_fails_leaves_the_others(self):
        real = director_pages.build_site

        def build_site(*given, spaces, **more):
            if spaces.get(DAY) == "edge":
                raise RuntimeError("no")
            return real(*given, spaces=spaces, **more)
        with mock.patch.object(director_pages, "build_site", build_site):
            good, refused = self.build("space: whole", "space: edge")
        self.assertEqual(([page.name for page in good], refused), (["space: whole"], {"space: edge": ["RuntimeError: no"]}))

    def test_a_browser_that_fails_or_hangs_refuses_the_page(self):
        self.assertEqual(self.build("space: whole", said=1)[1], {"space: whole": ["ValueError: it could not be measured: no Chrome"]})
        self.assertIn("TimeoutExpired", self.build("space: whole", said=subprocess.TimeoutExpired("node", 1))[1]["space: whole"][0])
        self.killed.assert_called_once()   # node's browser goes with it
        self.assertEqual(self.build("space: whole", seconds=0)[1], {"space: whole": ["no time left"]})

    def test_the_browser_gets_no_key(self):
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "x", "CHROME": "/chrome"}):
            self.build("space: whole")
        self.assertLessEqual(set(self.asked[0][1]), {"PATH", "HOME", "TMPDIR", "CHROME"})

    def test_marks_are_measured_only_when_somebody_made_them(self):
        self.build("space: whole")
        self.assertIsNone(self.asked[1][1])
        self.build("space: whole", marks={"focus": [.7, .2], "keep": [[.6, .1, .8, .3]], "heart": [[.6, .1, .8, .3]], "tones": [0, .2, .6], "moves": {"kind": "none"}})
        self.assertEqual((self.asked[3][1].keep, self.asked[3][2]), (((.6, .1, .8, .3),), (1200, 800)))

    def test_with_a_dress_only_the_scenes_are_built(self):
        dress = json.loads((Path(__file__).parents[1] / "data/page_choice/2026-12-22.json").read_text())["dress"]
        good, refused = self.build("space: whole", "space: corner", marks={"moves": {"kind": "none"}, "dress": dress})
        self.assertEqual({*(page.name for page in good), *refused}, {"space: corner"})

    def test_a_record_that_the_night_would_leave_out_is_refused(self):
        self.record["plates"]["light"] = "0" * 64
        with self.assertRaises(ValueError):
            self.build("space: whole")

    def test_the_picture_is_the_first_screen(self):
        for size, shape in (("wide", (1440, 1500)), ("phone", (390, 1200))):
            sheet = Image.new("RGB", shape, (0, 0, 200))
            sheet.paste((200, 0, 0), (0, 0, shape[0], 900 if size == "wide" else 844))
            sheet.save(self.folder / f"{size}-shown.png")
        with Image.open(io.BytesIO(picture(self.folder))) as sheet:
            for x in (600, 1400):
                self.assertGreater(sheet.getpixel((x, 740))[0], 150)

    def test_under_it_stands_the_same_screen_while_the_piece_is_loud(self):
        for size, shape in (("wide", (1440, 900)), ("phone", (390, 844))):
            for kind, tone in (("shown", (20, 20, 20)), ("loud", (240, 200, 20))):
                Image.new("RGB", shape, tone).save(self.folder / f"{size}-{kind}.png")
        with Image.open(io.BytesIO(picture(self.folder))) as sheet:
            self.assertEqual(sheet.size, (1571, 750 + 24 + 375))
            self.assertEqual([sheet.getpixel((300, y))[0] > 200 for y in (400, 1000)], [False, True])


if __name__ == "__main__":
    unittest.main()
