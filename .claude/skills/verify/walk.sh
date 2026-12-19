#!/usr/bin/env bash
# Runs the project on made-up data in a throwaway copy. No key, no account, no paid call.
#   bash .claude/skills/verify/walk.sh OUT [edition|plates|page|night]...     (no part named: all four)
# OUT must not exist yet. The copy, the logs and the pictures go there; this checkout is not touched.
set -u
OUT=${1:?usage: walk.sh OUT [edition|plates|page|night]...}; shift
[ -e "$OUT" ] && { echo "OUT exists already: $OUT"; exit 2; }
HERE=$(cd "$(dirname "$0")/../../.." && pwd)
PY=${PYTHON:-python3}
PARTS=("$@"); [ ${#PARTS[@]} -eq 0 ] && PARTS=(edition plates page night)
mkdir -p "$OUT/copy" "$OUT/home" && OUT=$(cd "$OUT" && pwd)
tar -C "$HERE" --exclude=./.git --exclude='./.venv*' --exclude=__pycache__ -cf - . | tar -C "$OUT/copy" -xf -
cd "$OUT/copy" || exit 2
bad=0

# Every program starts with an empty environment, so a key on this machine cannot reach it.
clean() {
  env -i PATH="$PATH" HOME="$OUT/home" PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 STATE_STORE_BACKEND=json \
    ZEITGEIST_STATE_DIR="$OUT/state" ZEITGEIST_OFFLINE_DEMO=1 ZEITGEIST_LIVE_COLLECT=0 ZEITGEIST_LIVE_LLM=0 \
    ZEITGEIST_LIVE_UNSPLASH=0 "$@"
}
# right NAME COMMAND...: must end with 0.   refuse NAME TEXT COMMAND...: must not, and must say TEXT.
right() {
  local name=$1; shift
  if clean "$@" >"$OUT/$name.log" 2>&1; then echo "ok      $name: $(tail -1 "$OUT/$name.log" | cut -c1-150)"
  else echo "WRONG   $name should work"; tail -15 "$OUT/$name.log"; bad=1; fi
}
refuse() {
  local name=$1 text=$2; shift 2
  if clean "$@" >"$OUT/$name.log" 2>&1; then echo "WRONG   $name should be refused and was not"; bad=1
  elif grep -qF -- "$text" "$OUT/$name.log"; then echo "ok      $name: refused, \"$text\""
  else echo "WRONG   $name failed for another reason"; tail -15 "$OUT/$name.log"; bad=1; fi
}

edition() {
  local links=(scripts/validate_release_links.py --repo-root . --require-publication-manifest --output-json "$OUT/links.json")
  right edition "$PY" scripts/run_daily_zeitgeist.py --repo-root .
  right readme "$PY" scripts/build_readme.py --check --repo-root .
  right links "$PY" "${links[@]}" --expected-repo-slug Siyuan-Zhu/Siyuan-Zhu
  right visitor "$PY" scripts/verify_staging_interactions.py --repo-root . --output-json "$OUT/visitor.json"
  cp assets/daily_pulse_light.webp "$OUT/edition-light.webp"; cp assets/daily_pulse_dark.webp "$OUT/edition-dark.webp"
  cp README.md "$OUT/README.before"; echo "changed by hand" >> README.md
  refuse readme-changed "out of sync" "$PY" scripts/build_readme.py --check --repo-root .
  right plate-opens-page "$PY" .claude/skills/verify/plate_link.py
  refuse plate-of-another-day "the light plate opens no page" "$PY" .claude/skills/verify/plate_link.py --day 2026-01-01
  cp "$OUT/README.before" README.md; mv assets/daily_pulse_light.webp "$OUT/away.webp"
  refuse picture-missing "broken relative asset link" "$PY" "${links[@]}" --expected-repo-slug Siyuan-Zhu/Siyuan-Zhu
  mv "$OUT/away.webp" assets/daily_pulse_light.webp
  refuse date-wrong "Invalid isoformat string" "$PY" scripts/run_daily_zeitgeist.py --repo-root . --date not-a-date
}
plates() {
  right plates "$PY" .claude/skills/verify/plates.py "$OUT/plates"
  refuse plates-word-too-long "S1_WALL cannot hold this word" "$PY" .claude/skills/verify/plates.py "$OUT/plates-long" \
    --need S1_WALL --word Pneumonoultramicroscopicsilicovolcanoconiosis
}
page() {
  local plate=() browser= server
  [ -f "$OUT/plates/S1_PLATE.webp" ] || right page-picture "$PY" .claude/skills/verify/plates.py "$OUT/plates"
  [ -f "$OUT/plates/S1_PLATE.webp" ] && plate=("$OUT/plates/S1_PLATE.webp")
  right page "$PY" .claude/skills/verify/page.py "$OUT/page" ${plate[@]+"${plate[@]}"}
  for name in "${BROWSER:-}" google-chrome chromium chromium-browser "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"; do
    [ -n "$name" ] && command -v "$name" >/dev/null && { browser=$name; break; }
  done
  if [ -z "$browser" ]; then echo "NOT SEEN page: no browser here, set BROWSER to one"
  else
    "$PY" -m http.server 8809 --bind 127.0.0.1 -d "$OUT/page/site" >/dev/null 2>&1 & server=$!
    sleep 1
    # A headless window is never narrower than 500 px, so the phone is a frame of 390 px inside one.
    echo '<body style="margin:0"><iframe src="http://127.0.0.1:8809/" width="390" height="844" style="border:0"></iframe>' > "$OUT/phone.html"
    for seen in "wide 1440,1000 http://127.0.0.1:8809/" "phone 500,844 file://$OUT/phone.html"; do
      read -r name size address <<< "$seen"
      right "page-$name" "$browser" --headless=new --no-sandbox --disable-gpu --hide-scrollbars --force-prefers-reduced-motion --virtual-time-budget=9000 \
        --user-data-dir="$OUT/browser" --window-size="$size" --screenshot="$OUT/page-$name.png" "$address"
    done
    kill "$server"; wait "$server" 2>/dev/null; rm -rf "$OUT/browser"
  fi
  right live "$PY" .claude/skills/verify/live.py "$OUT/live" right
  refuse live-redirect "/2030-02-03/: the page answers 302" "$PY" .claude/skills/verify/live.py "$OUT/live-redirect" redirect
  refuse live-yesterday "/: the page is not the one of this edition" "$PY" .claude/skills/verify/live.py "$OUT/live-yesterday" yesterday
  refuse page-plate-missing "no edition can be shown" "$PY" .claude/skills/verify/page.py "$OUT/page-refused" --lose-a-plate
}
night() {
  right night "$PY" .claude/skills/verify/night.py right
  right night-alone "$PY" .claude/skills/verify/night.py alone
  right night-model-down "$PY" .claude/skills/verify/night.py down
}

for part in "${PARTS[@]}"; do
  case $part in edition|plates|page|night) "$part" ;; *) echo "no such part: $part"; bad=1 ;; esac
done
echo "files: $OUT"; [ $bad -eq 0 ] && echo "ALL RIGHT" || echo "SOMETHING IS WRONG"
exit $bad
