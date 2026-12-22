"""The first thing that runs in the engine's container: fetches main, reads the repository variables and hands over to scripts/cloud_night.py of
that checkout. So a change of the engine or of a switch needs no new container.

  start.py check       the readiness check, and whether the token may write to the repository. No paid call, nothing written
  start.py night       the night's edition, published
  start.py rehearse    a whole paid night beside the public one: each time a new store, with a staging_cloud_ name, and its commit stays in this
                       container. It is real in two places: what it pays counts in the month's record, and its alerts go to the owner's log, where
                       they name the test repository. The packed files of the night go to the private bucket like any night's

Prints fixed words and numbers, never a key, an address with a token or an answer.
"""
import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request

REPOSITORY = "Siyuan-Zhu/Siyuan-Zhu"
REHEARSAL = {"TARGET_REPOSITORY": "Siyuan-Zhu/readme-live-sandbox"}   # the engine lets only this name write to a store with a staging_ name
PROJECT = "git-readme-features"
WORK = Path("/work")


def variables(token, opener=urllib.request.urlopen):
    """The repository variables, all pages of them."""
    found, page = {}, 1
    while True:
        request = urllib.request.Request(f"https://api.github.com/repos/{REPOSITORY}/actions/variables?per_page=30&page={page}",
                                         headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "zeitgeist-engine"})
        with opener(request, timeout=30) as answer:
            given = json.loads(answer.read())
        found |= {each["name"]: each["value"] for each in given["variables"]}
        if not given["variables"] or len(found) >= given["total_count"]:
            return found
        page += 1


def git(*words, cwd=None, env=None):
    subprocess.run(["git", *words], cwd=cwd, env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)


def checkout(token, rehearsal, work=WORK, git=git):
    """main as GitHub's own run gets it: its newest commit, with the token in the checkout's private settings. For a rehearsal the place that it
    publishes to is an empty repository beside it in this container."""
    home = work / "profile"
    setting = "http.https://github.com/.extraheader"
    header = "Authorization: Basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()   # as GitHub's own checkout does it
    asked = {**os.environ, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": setting, "GIT_CONFIG_VALUE_0": header}
    git("clone", "--quiet", "--depth", "1", "--branch", "main", f"https://github.com/{REPOSITORY}", str(home), env=asked)
    if rehearsal:
        git("init", "--quiet", "--bare", str(work / "published.git"))
        git("remote", "set-url", "origin", str(work / "published.git"), cwd=home)
        git("fetch", "--quiet", "--unshallow", f"https://github.com/{REPOSITORY}", "main", cwd=home, env=asked)
        git("push", "--quiet", "origin", "HEAD:refs/heads/main", cwd=home)
    else:
        git("config", setting, header, cwd=home)
    return home


def main(argv, env=os.environ, run=subprocess.run, checkout=checkout, variables=variables, now=None):
    if len(argv) != 1 or argv[0] not in ("check", "night", "rehearse"):
        print("[engine] refused: check, night or rehearse")
        return 2
    token = env.get("ENGINE_GITHUB_TOKEN", "").strip()
    given = {name: value for name, value in env.items() if name != "ENGINE_GITHUB_TOKEN"} | {"TARGET_REPOSITORY": REPOSITORY}
    step = "the token"
    try:
        if not token:
            raise ValueError
        step = "the repository variables"
        switches = variables(token)
        step = "the checkout"
        home = checkout(token, argv[0] == "rehearse")
        step = "the packages"
        run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-r", "requirements.txt"], cwd=home, env=given, check=True, timeout=600,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if argv[0] == "check":
            step = "the right to write to the repository"
            git("push", "--dry-run", "origin", "HEAD:refs/heads/main", cwd=home)
    except Exception as fault:
        print(f"[engine] stopped at {step}: {type(fault).__name__}")
        return 1
    if argv[0] == "rehearse":
        store = f"staging_cloud_{(now or datetime.now(timezone.utc)):%Y%m%d%H%M%S}_"
        given, switches = given | REHEARSAL, switches | {"TARGET_REPO_SLUG": REHEARSAL["TARGET_REPOSITORY"], "FIRESTORE_COLLECTION_PREFIX": store}
        prepared = run([sys.executable, "scripts/prepare_cloud_rehearsal.py"], cwd=home,
                       env=given | {"FIRESTORE_COLLECTION_PREFIX": store, "GCP_PROJECT_ID": PROJECT, "FIRESTORE_DATABASE_ID": switches.get("FIRESTORE_DATABASE_ID", "(default)")})
        if prepared.returncode:
            return prepared.returncode
    return run([sys.executable, "scripts/cloud_night.py", argv[0]], cwd=home,
               env=given | {"SWITCHES": json.dumps(switches)}).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
