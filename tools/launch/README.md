# Launch tools

These tools make the listening page for a night, check it, and rehearse it on one machine. They run on Linux (the nightly workflow on ubuntu) and on macOS. They never upload anything.

Each tool ends its output with one status line: `[tool] ok` or `[tool] refused=CODE`. A workflow reads that line.

## The tools

- `make_first.py` builds the folders PAGE, QUIET, HIDDEN and HIDDEN-QUIET for a night, with a seal for each. Its other tasks are `facts`, `touch`, `verify` and `doctor`.
- `make_first.py doctor` checks the machine: the library libraqm, the fonts, brotli and Apache. It prints one line for each: `OK name` or `FIX name` with the way to mend it. It exits 2 if one is missing. With `--public` it also checks SITE_HIDDEN_PATH and PRIVATE_WORDS_FILE.
- `make_half.py` makes the private half record of a past night again.
- `check_live.py` asks the live site (or a local stand-in) for a folder's pages and says if they are as sealed.
- `local_server.py` runs Apache and a stand-in for the other hosts on this machine.
- `visitors.py` sends a few visitors to a page, only when the owner has asked for it.
- `folders.py` holds what the tools share: the files of a folder, its seal, and the status line.
- `PRIVACY-NOTE.md` is the text of the privacy page. `tone.m4a` is our own generated tone. `placeholder/` is the page for the front address.

## Settings

- `SITE_HIDDEN_PATH`: the path of the hidden test page, 32 characters of 0-9 and a-f. `--hidden-path` wins over it. With neither, a path is made at random. A wrong value is refused and never shown.
- `PRIVATE_WORDS_FILE`: the path of a file of private words, one on each line. The workflow writes it at run time. A build refuses (exit 2) if it is not set, cannot be read or holds no word.
- `APACHE_BIN` and `APACHE_MODULES`: the Apache binary and its module folder. If unset: macOS `/usr/sbin/httpd` and `/usr/libexec/apache2`; Linux `/usr/sbin/apache2` and `/usr/lib/apache2/modules`.
- `LAUNCH_REPO` and `LAUNCH_COMMIT`: used by the tests. The repository to take the builder from (default: this checkout) and the commit (default: HEAD).
- `LAUNCH_HALF_PHOTO`: used by one test. The path of the photograph of 17 December 2026. Without it that test is skipped.
- `JAMENDO_CLIENT_ID`: only for `--live`.

`--repo` sets the checkout to build from. The default is the checkout the tool lives in.

## What a machine needs

- Linux: `apt install libraqm0 brotli apache2`.
- macOS: `brew install libraqm brotli`, and start with `DYLD_LIBRARY_PATH=/opt/homebrew/lib`.

## Tests

`pytest tests/test_launch_tools.py`. Tests that draw a page are skipped when libraqm is missing. Tests that need Apache are skipped when its binary is missing. Two tests need the full history of the repository and are skipped in a shallow clone.
