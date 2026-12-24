"""The tests start git with its own defaults, whatever the machine they run on has set for itself."""
import os
import time

from tests.test_generated_publication_retry import git


def test_git_notices_a_file_that_was_replaced_with_one_of_the_same_size_and_time(tmp_path):
    # With core.trustctime off or core.checkStat minimal, git takes this file for unchanged and a commit leaves it out. That happened
    # to the take-down test: the restored pictures and the fresh checkout were written in one second, and git's index in the next.
    git(tmp_path, "init", "-b", "main")
    git(tmp_path, "config", "user.name", "Fixture")
    git(tmp_path, "config", "user.email", "fixture@example.invalid")
    picture = tmp_path / "picture"
    picture.write_text("blue.")
    git(tmp_path, "add", "."); git(tmp_path, "commit", "-m", "blue")
    before = picture.stat()
    os.utime(tmp_path / ".git/index", ns=(before.st_mtime_ns + 5 * 10 ** 9,) * 2)   # it looks inside only when its index is not newer
    while int(picture.stat().st_ctime) == int(before.st_ctime):   # a file's time can lag time.time() a little
        time.sleep(.02)
        picture.write_text("green")
        os.utime(picture, ns=(before.st_mtime_ns,) * 2)
    assert git(tmp_path, "diff", "--name-only") == "picture"
