#!/usr/bin/env bash
# The owner's lines for the move of the night to Google Cloud. Runs in Cloud Shell, from main:
#   bash <(curl -fsSL https://raw.githubusercontent.com/Siyuan-Zhu/Siyuan-Zhu/main/deploy/cloud-clock/move.sh) prove
#
#   prove    the free check and two rehearsals, each with the check before it; and the day's song, page and link once, as soon as the page is chosen.
#            It stops at the first thing that isn't good. Started again, it goes on where it stopped and repeats nothing that was paid.
#   again    the same after a repair, although the last rehearsal was not good. Never more than three rehearsals in all.
#   switch   from the next night on Google makes the edition. The backup on GitHub stays.
#   back     GitHub makes the edition again.
#
# Shows fixed words of the jobs' own logs, never a key.
set -uo pipefail
PROJECT=git-readme-features
REGION=us-east1
RAW=https://raw.githubusercontent.com/Siyuan-Zhu/Siyuan-Zhu/main
WORDS='^\[(engine|rehearsal|cloud_night|parts|cloud_parts|night-music)\]|[;[:space:]]status=(ready|blocked)|edition_pictures='
ENDS='[;[:space:]]status=(ready|blocked)|rehearsed on stored|made no edition|not prepared|have their switches|music is started|not handed|stopped at|refused|off:'
MOST=3   # rehearsals; each pays about as much as a night. Google keeps the count too (scripts/prepare_cloud_rehearsal.py)
GOOD=2   # rehearsals that the switch needs
KEPT=30d # how long Google keeps a log, so how far back an earlier rehearsal is found
name="" said=""

g() { gcloud "$@" --project "$PROJECT" --quiet </dev/null; }
new_york() { TZ=America/New_York date "$1"; }
LATER="Wait five minutes, then paste the same line again. It pays nothing twice. If you see this a second time, send it to us."
OURS="Please don't paste it again. We look at it and write to you."
stop() { printf '\nSTOPPED: %s\n%s\nSend us everything this window shows.\n' "$1" "$2"; exit 1; }   # what happened, and what to do now

alone() {   # all windows of one Cloud Shell share the home folder
  exec 9>"$HOME/.zeitgeist-move" && flock -n 9 || stop "This is already running in another window. Nothing was started here." "If you can't see that window, it is still working without you. Then paste the same line again in an hour."
}
start() {   # job, and what the engine is to do. Leaves the new start's name in $name, empty when Google didn't say that it began
  name="$(g run jobs execute "zeitgeist-$1" --region "$REGION" ${2:+--args "$2"} --format 'value(name)')" || true
}
end_of() { g run jobs executions describe "$1" --region "$REGION" --format 'value(status.completionTime,status.succeededCount)' 2>/dev/null | grep '^20'; }
well() {   # whether a start that has ended did so without a fault. No answer is not a bad end
  local try end
  for try in $(seq 8); do
    end="$(end_of "$1")" && { [ "$(awk '{print $2}' <<<"$end")" = 1 ]; return; }
    sleep 10
  done
  stop "Google does not say how $1 ended." "$LATER"
}
newest() { g run jobs executions list --job "zeitgeist-$1" --region "$REGION" --limit 1 --format 'value(name)'; }
words_of() {
  g logging read "resource.type=\"cloud_run_job\" AND labels.\"run.googleapis.com/execution_name\"=\"$1\"" --freshness "$KEPT" --limit 300 \
    --format 'value(textPayload,jsonPayload)' 2>/dev/null | tac | grep -E "$WORDS"
}
watch() {   # a start, and the words that its log ends with. Leaves the log in $said. The log can come a little after the end
  local ended="" try
  for try in $(seq 480); do
    end_of "$1" >/dev/null && ended=yes && break
    printf .
    sleep 15
  done
  echo
  [ -n "$ended" ] || stop "Google has not said how $1 ended." "$LATER"
  for try in $(seq 12); do
    said="$(words_of "$1")"
    grep -qE "$2" <<<"$said" && break
    sleep 10
  done
  sed 's/^[[:space:]]*/  for us: /; s/[[:space:]]*$//' <<<"$said"
}
rehearsals() {   # the starts that got as far as paying, newest first
  g logging read 'resource.type="cloud_run_job" AND textPayload:"[rehearsal] ready"' --freshness "$KEPT" --limit 20 --format 'value(labels."run.googleapis.com/execution_name")'
}
settle() {   # waits for what the engine is still doing: a window that was closed doesn't end it
  local each all
  all="$(g run jobs executions list --job zeitgeist-engine --region "$REGION" --limit 10 --format 'value(name,status.completionTime)')" || stop "Google did not answer. Nothing was started." "$LATER"
  for each in $(awk 'NF == 1 {print $1}' <<<"$all"); do
    printf '\n== %s is still at work. Waiting for its end\n' "$each"
    watch "$each" "$ENDS"
  done
}
rehearsed() {   # it ended well, made its edition, and kept the pictures with which a later start could push it
  local log try
  well "$1" || return 1
  for try in $(seq 6); do   # a line of the log can come late
    log="$(words_of "$1")"
    grep -q 'rehearsed on stored posts' <<<"$log" && grep -q 'edition_pictures=' <<<"$log" && break
    sleep 10
  done
  grep -q 'rehearsed on stored posts' <<<"$log" && grep -qE 'edition_pictures=kept([[:space:]]|$)' <<<"$log"
}
count() {   # leaves how many rehearsals ran, how many were good and whether the newest was
  local all each
  settle
  all="$(rehearsals)" || stop "Google did not answer. Nothing was started." "$LATER"
  ran=0 good=0 newest_good=yes
  for each in $all; do
    ran=$((ran + 1))
    if rehearsed "$each"; then good=$((good + 1)); elif [ "$ran" = 1 ]; then newest_good=no; fi
  done
}

check() {
  printf '\n== Free check, a few minutes\n'
  start engine check
  if [ -z "$name" ]; then   # Google can refuse a start in the first minutes after a change of rights
    echo "Google did not start it. Trying again in two minutes."
    sleep 120
    start engine check
  fi
  [ -n "$name" ] || stop "Google did not start the free check. Nothing was paid." "$LATER"
  watch "$name" "$ENDS"
  grep -q 'status=ready' <<<"$said" && well "$name" || stop "The free check found a fault. No rehearsal was started." "$OURS"
  grep -qE 'month_spare_nights=[1-9]' <<<"$said" || stop "The month has no room for a rehearsal. None was started." "$OURS"
}
rehearse() {
  printf '\n== Rehearsal %s, up to 35 minutes\n' "$((ran + 1))"
  start engine rehearse
  [ -n "$name" ] || stop "Google did not say whether the rehearsal started." "$OURS"
  watch "$name" "$ENDS"
  rehearsed "$name" || stop "This rehearsal did not end well. It cost at most about as much as one night, and no other one was started." "$OURS"
  echo "This rehearsal is good."
}

page_due() {   # the page is chosen and the music may start. Not when Google can't say whether the song was started before
  local before
  before="$(newest music)" && [ -z "$before" ] || return
  curl -fsSo /dev/null "$RAW/data/page_choice/$day.json" 2>/dev/null && [ "$(curl -fsS "$RAW/config/music_by_itself.txt" 2>/dev/null)" = on ]
}
page() {   # the edition is out, so the engine makes and pays nothing: it leaves the day's switches, which song, page and link need
  local before
  printf '\n== Song, page and link of %s\n' "$day"
  start engine night
  [ -n "$name" ] || return 1
  watch "$name" "$ENDS"
  grep -q 'have their switches' <<<"$said" && well "$name" || return 1
  before="$(newest music)" && [ -z "$before" ] || return 1   # nobody has started the song meanwhile
  start music
  [ -n "$name" ] || return 1
  watch "$name" 'music: (success|failure|skipped|cancelled)|stopped at|refused|: off'
  echo "The page and the link follow by themselves. More on them at the end."
}
how_the_page_went() {
  local part try
  for part in page link; do
    printf '\n== The %s\n' "$part"
    for try in $(seq 40); do name="$(newest "$part")"; [ -n "$name" ] && break; sleep 15; done
    if [ -z "$name" ]; then echo "Google did not start the $part."; continue; fi
    watch "$name" 'success|failure|cancelled|stopped at|refused'
    if grep -q ': off' <<<"$said"; then echo "The $part's job is switched off. Nothing was made."
    elif well "$name"; then echo "The $part's job ended without a fault. We look at the site ourselves."; else echo "The $part did not end well."; fi
  done
}

take_stock() {
  count
  [ "$newest_good" = yes ] || [ "$1" = again ] || stop "The last rehearsal did not end well. Nothing was started." "$OURS"
}
prove() {
  day="$(new_york +%F)"
  edition="$(curl -fsS "$RAW/assets/pulse_manifest.json")"   # whole first: a grep that stops reading would make curl fail
  grep -q "\"date\": \"$day\"" <<<"$edition" || stop "The edition of $day is not out yet. Nothing was started." "Paste the same line again in an hour."
  [ "$(new_york +%-H)" -ge 5 ] && [ "$(new_york +%-H)" -lt 18 ] || stop "This runs between 5 AM and 6 PM New York time. Nothing was started." "Paste the same line again then."
  take_stock "$1"
  [ "$good" -ge "$GOOD" ] || echo "This takes about 75 minutes. Keep this window open. If it closes, paste the same line again: it goes on where it stopped."
  while [ "$good" -lt "$GOOD" ]; do
    if page_due; then page || echo "This part did not end well. The rehearsals go on without it."; fi
    [ "$ran" -lt "$MOST" ] || stop "$MOST rehearsals have run and $good were good. No other one was started." "$OURS"
    [ "$(new_york +%-H)" -lt 18 ] || stop "It is past 6 PM in New York. No other rehearsal was started." "Paste the same line again tomorrow, after 5 AM."
    check
    before="$ran"
    take_stock "$1"   # another window may have rehearsed meanwhile
    [ "$ran" = "$before" ] || continue
    rehearse
    ran=$((ran + 1)) good=$((good + 1))
  done
  if page_due; then page || echo "This part did not end well."; fi
  [ -z "$(newest music)" ] || how_the_page_went
  printf '\nFINISHED: %s good rehearsals. You are done for now.\n' "$good"
  [ -n "$(newest music)" ] || echo "Song, page and link are still to come, once the page is chosen. We write to you then."
  echo "Send us everything this window shows, and wait for our next line."
}

timers() { g scheduler jobs list --location "$REGION" --format 'value(name.basename(),state)' | grep -E '^zeitgeist-(clock|engine)'; }
timer() {   # a timer, the state it is to have, and the word that brings it there. Asks only when it isn't there yet, and looks afterwards
  local now
  now="$(timers | awk -v name="$1" '$1 == name {print $2}')"
  [ -n "$now" ] || stop "Google does not say what the timers do." "$LATER"
  [ "$now" = "$2" ] || g scheduler jobs "$3" "$1" --location "$REGION" >/dev/null
  [ "$(timers | awk -v name="$1" '$1 == name {print $2}')" = "$2" ]
}
turn() {   # the timer to pause, the timer to start
  local hour; hour="$(new_york +%-H)"
  [ "$hour" -lt 2 ] || [ "$hour" -ge 5 ] || stop "A night is being made. Nothing was changed." "Paste the same line again after 5 AM New York time."
  timer "$1" PAUSED pause || stop "$1 could not be paused, so nothing was switched." "$LATER"
  timer "$2" ENABLED resume || stop "$1 is paused, but $2 is not on yet." "Paste the same line again now."
  echo "The timers now:"
  timers | sed 's/^/  /'
  echo "PAUSED at $1 is right: that start rests now."
}

main() {
  command -v gcloud >/dev/null || stop "This is not Google Cloud Shell. Nothing was started." "Open Cloud Shell, the same place as last time, and paste the line there."
  case "${1:-}" in
    prove | again)
      alone
      prove "$1" ;;
    switch)
      alone
      count
      [ "$good" -ge "$GOOD" ] && [ "$newest_good" = yes ] || stop "Two good rehearsals are not there yet. Nothing was changed." "$OURS"
      turn zeitgeist-clock-first zeitgeist-engine-night
      echo "DONE: Google makes the edition from the next night on. Send us everything this window shows." ;;
    back)
      turn zeitgeist-engine-night zeitgeist-clock-first
      echo "DONE: GitHub makes the edition again from the next night on. Send us everything this window shows." ;;
    *) stop "The line is not whole: its last word has to be prove, again, switch or back. Nothing was started." "Copy the whole line and paste it again." ;;
  esac
}

main "$@"   # last, so that half a download does nothing
