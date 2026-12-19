---
name: verify
description: Check a change to this project by running it the way it is used, from a fresh clone, on made-up data, with no key and no screen. Use before you call any change done, before a pull request is merged, and before anything is published.
---

# Verify a change by running it

Passing tests are not enough. A change is done when the part that changed has run, something that must fail has failed, and the output or a picture has been shown to the person who asked.

## 1. Install

Python 3.11 or later and git. No account, no key.

```bash
git clone --depth 1 https://github.com/Siyuan-Zhu/Siyuan-Zhu.git profile && cd profile
python3 -m venv ../venv && ../venv/bin/pip install -q -r requirements.txt
```

To check a branch, add `--branch NAME` to the clone. To check work that is not committed, start in that checkout instead.

## 2. Run it

```bash
PYTHON=$(cd .. && pwd)/venv/bin/python bash .claude/skills/verify/walk.sh ../walk
```

This takes about 20 seconds. It copies the checkout to `../walk/copy` and works there, because making an edition overwrites the README and the pictures. Every program starts with an empty environment and the live switches off. It ends with `ALL RIGHT`, or with `SOMETHING IS WRONG` and exit code 1. Name one or more parts after the folder to run only those.

| Part | What runs | What must be refused | Look at |
|---|---|---|---|
| `edition` | a day's edition from sample posts, the README, its links, a visitor's move and vote, the plate as a link to the site | a README changed by hand, a missing picture, a wrong date, a site that shows another day | `edition-light.webp`, `copy/README.md` |
| `plates` | all eight photo layouts, light and dark | a word too long for the narrow layout | `plates/sheet.png` |
| `page` | the listening page of one night, and the question if the site shows it | a night without its dark plate, a redirect, yesterday's front page | `page-wide.png`, `page-phone.png` |
| `night` | a music night with scripted answers, then with no earlier night, then with a model that fails | nothing: both bad nights must still end with a piece | `night*.log` |

Open the pictures and look at them. The script proves that they were made, not that they are good. If it prints `NOT SEEN`, there was no browser. Install one (on Debian: `apt-get update && apt-get install -y chromium`) or set `BROWSER` to a Chrome or Chromium, and run `page` again.

## 3. Walk through your change

1. Run the part that your change touches. Compare it with the same part on `main`.
2. If your change is behind a switch, run it with the switch off and with it on. Off must change nothing.
3. Try one thing that your change must refuse, and read the message. If nothing in the table covers it, add a `right` or `refuse` line to `walk.sh` in the same pull request.
4. Run the tests of the files you changed: `../venv/bin/python -m pytest -q tests/test_NAME.py`. The whole suite runs on GitHub with every push.
5. Show what you saw: the lines of `walk.sh`, the picture, and the message of the thing that failed.

## What this does not show

- No model is asked. The word, the choice of layout and the choice of music are scripted or samples.
- The plates use drawn photographs. The music never plays, because its address is made up.
- The spend guard, the database and the music library are not reached. A change to those needs a run in the private sandbox repository, which the owner starts or approves.

## Slow or unreliable

- The whole suite has about 11,000 tests and takes 13 to 22 minutes on GitHub. The tests that use a browser take most of it.
- Page tests with a browser can fail on a busy machine. Run one browser at a time.
- `tests/test_art_director.py` and `tests/test_engrave.py` measure real seconds in three places, so a busy machine can fail them.
- The page is photographed on port 8809. If that port is taken, the picture shows something else.
- A new environment line in `daily_zeitgeist.yml` must also stand in `private_run.yml` and `comparison_run.yml`, or the tests refuse it.
