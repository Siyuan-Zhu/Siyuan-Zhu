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

from scripts import cloud_parts
from scripts.cloud_night import KEYS, PROJECT
from src.state_store import exchange_github_oidc_token

WHICH = {"engine": KEYS, "page": {name: kept for name, kept in cloud_parts.KEYS.items() if name not in KEYS}}


def main(env=os.environ, opener=urllib.request.urlopen, sign_in=exchange_github_oidc_token, keys=KEYS) -> int:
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
