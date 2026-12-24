#!/usr/bin/env python3
"""Copy the engine's four service keys, or with the word page the five keys of the night's music, page and link, from this GitHub run into the owner's
Secret Manager, once, without showing them.

The spending policy accepts only the present Gemini and picture-service keys, so the engine in Google Cloud needs these and not new ones. The run's sign-in may
add a version to exactly the secrets of its own list and can't read any. It prints each name with "copied" or with the number of the refusal, never a value. Exit 1 when
one is missing here or fails.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.state_store import exchange_github_oidc_token

PROJECT = "git-readme-features"
# The same names as in cloud_night.KEYS and cloud_parts.KEYS, which a test compares. They aren't imported: those programs need packages, and GitHub's machine
# for this copy has Python alone, so that no foreign code runs beside the keys.
WHICH = {"engine": {"GEMINI_API_KEY": "engine-gemini", "BFL_API_KEY": "engine-bfl", "UNSPLASH_ACCESS_KEY": "engine-unsplash", "APIFY_TOKEN": "engine-apify"},
         "page": {"JAMENDO_CLIENT_ID": "page-jamendo", "HOSTINGER_API_TOKEN": "page-hostinger", "SITE_HIDDEN_PATH": "page-hidden-path",
                  "PRIVATE_WORDS": "page-private-words", "PULSE_VOTE_SALT": "page-vote-salt"}}


def main(env=os.environ, opener=urllib.request.urlopen, sign_in=exchange_github_oidc_token, keys=WHICH["engine"]) -> int:
    values = {name: env.get(name, "") for name in keys}   # as they are: the policy knows two of them by their fingerprint
    if missing := [keys[name] for name, value in values.items() if not value.strip()]:
        print("[copy_keys] nothing copied, missing here: " + ", ".join(missing))
        return 1
    try:
        token = sign_in(env)
    except Exception as fault:
        print(f"[copy_keys] nothing copied, the sign-in failed: {type(fault).__name__}")
        return 1
    failed = 0
    for name, value in values.items():
        body = json.dumps({"payload": {"data": base64.b64encode(value.encode("utf-8")).decode("ascii")}}).encode("ascii")
        try:
            opener(urllib.request.Request(f"https://secretmanager.googleapis.com/v1/projects/{PROJECT}/secrets/{keys[name]}:addVersion", data=body, method="POST",
                                          headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"}), timeout=30).close()
            print(f"[copy_keys] {keys[name]}: copied")
        except Exception as fault:   # an answer could repeat what was sent, so only its number or its kind is told
            failed += 1
            print(f"[copy_keys] {keys[name]}: not copied, {fault.code if isinstance(fault, urllib.error.HTTPError) else type(fault).__name__}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(keys=WHICH[sys.argv[1] if len(sys.argv) > 1 else "engine"]))
