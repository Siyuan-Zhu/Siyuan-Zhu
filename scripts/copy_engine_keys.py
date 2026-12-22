#!/usr/bin/env python3
"""Copy the engine's four service keys from this GitHub run into the owner's Secret Manager, once, without showing them.

The spending policy accepts only the present Gemini and picture-service keys, so the engine in Google Cloud needs these and not new ones. The run's sign-in may
add a version to exactly these four secrets and can't read any. It prints each name with "copied" or with the number of the refusal, never a value. Exit 1 when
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

from scripts.cloud_night import KEYS, PROJECT
from src.state_store import exchange_github_oidc_token


def main(env=os.environ, opener=urllib.request.urlopen, sign_in=exchange_github_oidc_token) -> int:
    values = {name: env.get(name, "") for name in KEYS}   # as they are: the policy knows two of them by their fingerprint
    if missing := [KEYS[name] for name, value in values.items() if not value.strip()]:
        print("[engine_keys] nothing copied, missing here: " + ", ".join(missing))
        return 1
    try:
        token = sign_in(env)
    except Exception as fault:
        print(f"[engine_keys] nothing copied, the sign-in failed: {type(fault).__name__}")
        return 1
    failed = 0
    for name, value in values.items():
        body = json.dumps({"payload": {"data": base64.b64encode(value.encode("utf-8")).decode("ascii")}}).encode("ascii")
        try:
            opener(urllib.request.Request(f"https://secretmanager.googleapis.com/v1/projects/{PROJECT}/secrets/{KEYS[name]}:addVersion", data=body, method="POST",
                                          headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"}), timeout=30).close()
            print(f"[engine_keys] {KEYS[name]}: copied")
        except Exception as fault:   # an answer could repeat what was sent, so only its number or its kind is told
            failed += 1
            print(f"[engine_keys] {KEYS[name]}: not copied, {fault.code if isinstance(fault, urllib.error.HTTPError) else type(fault).__name__}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
