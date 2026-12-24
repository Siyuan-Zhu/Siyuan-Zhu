#!/usr/bin/env bash
# The owner's one command for the cloud clock and the private bucket. Made for Google Cloud Shell, where gcloud and terraform are
# there and signed in. It shows the plan, stops when the plan is not the expected one, and applies only after a typed yes.
# Running it again is safe: what exists stays. The engine's GitHub token is asked for once, unseen, and goes straight into Secret Manager:
# not on the screen, not into the command history, not into a file. The clock's token was entered in Secret Manager's web form.
set -euo pipefail

PROJECT="${PROJECT:-git-readme-features}"
IMAGE_REGION="us-central1"
REPOSITORY="zeitgeist-runtime"
STATE_BUCKET="${PROJECT}-terraform-state"
SECRET="github-dispatch-token"
ENGINE_SECRET="engine-github-token"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

say() { printf '\n%s\n' "$*"; }
stop() { printf '\nStopped: %s\n' "$*" >&2; exit 1; }
PATH="$HOME/bin:$PATH"   # where the owner keeps Terraform, because Cloud Shell has none (README, step 2)

for tool in gcloud terraform python3; do
  command -v "$tool" >/dev/null || stop "$tool is not here. Use Google Cloud Shell."
done

# Terraform cannot reach Google over IPv6 from Cloud Shell, and one IPv4 address alone can refuse. With all the IPv4 addresses that Google names for a
# service in the list of hosts, Terraform takes the next one when one refuses. Only in Cloud Shell, whose list goes away with the machine.
google_over_ipv4() {
  local hosts="${HOSTS_FILE:-/etc/hosts}" others service addresses pins=""
  others="$(grep -vE '^[0-9.]+[[:space:]]+[a-z0-9]+\.googleapis\.com[[:space:]]*$' "$hosts")" || return 0
  printf '%s\n' "$others" | sudo tee "$hosts" >/dev/null   # an earlier run's addresses would be found again
  for service in storage run cloudscheduler secretmanager iam cloudresourcemanager serviceusage artifactregistry oauth2 www; do
    addresses="$(getent ahostsv4 "$service.googleapis.com" | awk -v name="$service.googleapis.com" '!seen[$1]++ {print $1, name}')"
    [ -n "$addresses" ] || say "No IPv4 address was found for $service.googleapis.com. If something stops below, run this again."
    pins+="$addresses"$'\n'
  done
  printf '%s\n%s' "$others" "$pins" | sudo tee "$hosts" >/dev/null
}
[ "${CLOUD_SHELL:-}" != "true" ] || google_over_ipv4 || say "The addresses were not written. If Terraform cannot reach Google below, that is why."

# again COMMAND: up to three tries, for a step that changes nothing and that a lost connection can stop.
again() {
  "$@" || { sleep 10; "$@"; } || { sleep 30; "$@"; }
}

# ask QUESTION: puts the answer into answer. What was typed on the terminal before the question is not for it.
ask() {
  while [ -t 0 ] && read -r -t 0; do read -r _ || break; done
  read -r -p "$1" answer
}

gcloud projects describe "$PROJECT" --format='value(projectId)' >/dev/null || stop "this sign-in cannot see the project $PROJECT."

say "1 of 5  Switching on the services it needs"
gcloud services enable run.googleapis.com cloudscheduler.googleapis.com secretmanager.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com iam.googleapis.com storage.googleapis.com --project "$PROJECT" --quiet

say "2 of 5  Looking for the two GitHub tokens in Secret Manager (their values are not read)"
there() {
  local state
  state="$(gcloud secrets versions describe latest --secret "$1" --project "$PROJECT" --format='value(state)' 2>/dev/null || true)"
  [ "$(printf '%s' "$state" | tr '[:lower:]' '[:upper:]')" = "ENABLED" ]
}
there "$SECRET" || stop "no enabled secret named $SECRET. Make it in the web form first (README, step 1), then run this again."
if [ "${NEW_ENGINE_TOKEN:-}" = "yes" ] || ! there "$ENGINE_SECRET"; then
  printf 'Paste the engine token from GitHub and press Enter. Nothing will show while you paste: '
  read -r -s token || true
  printf '\n'
  # A fine-grained token of GitHub's. Anything else is most likely a wrong paste, and it is not kept.
  [[ "${token:-}" =~ ^github_pat_[A-Za-z0-9_]{20,255}$ ]] || stop "that is not a fine-grained GitHub token, which begins with github_pat_ (README, step 1). Nothing was kept. Copy the token again and run this again."
  gcloud secrets describe "$ENGINE_SECRET" --project "$PROJECT" >/dev/null 2>&1 || \
    gcloud secrets create "$ENGINE_SECRET" --replication-policy automatic --project "$PROJECT" --quiet
  printf '%s' "$token" | gcloud secrets versions add "$ENGINE_SECRET" --data-file=- --project "$PROJECT" --quiet || \
    stop "Secret Manager did not take the token, for the reason above. Run this again."
  unset token
  say "The token is in Secret Manager."
fi

# Cloud Shell has a command named terraform that only prints how to install it.
[[ "$(terraform version 2>/dev/null || true)" == "Terraform v"* ]] || stop "terraform is not installed here. Install version 1.6 or later from HashiCorp (README, step 2), then run this again."

say "3 of 5  Building the images of the clock, the site look, the engine and the night's other parts"
gcloud artifacts repositories describe "$REPOSITORY" --location "$IMAGE_REGION" --project "$PROJECT" >/dev/null 2>&1 || \
  gcloud artifacts repositories create "$REPOSITORY" --repository-format docker --location "$IMAGE_REGION" --project "$PROJECT" --quiet
images="${IMAGE_REGION}-docker.pkg.dev/${PROJECT}/${REPOSITORY}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# The project's Compute Engine account builds the images, and it may hold no rights for that. This names them and changes none.
no_build() {
  local number member
  number="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"
  member="serviceAccount:${number}-compute@developer.gserviceaccount.com"
  cat >&2 <<TEXT

If Google wrote above that the account ${member#serviceAccount:} has no access, it needs these three rights:

gcloud storage buckets add-iam-policy-binding gs://${PROJECT}_cloudbuild --member $member --role roles/storage.objectViewer
gcloud artifacts repositories add-iam-policy-binding $REPOSITORY --location $IMAGE_REGION --project $PROJECT --member $member --role roles/artifactregistry.writer
gcloud projects add-iam-policy-binding $PROJECT --member $member --role roles/logging.logWriter --condition None

Wait two minutes after them.
TEXT
  stop "the image was not built. Run this again once Google's reason above is settled."
}

# built NAME FOLDER: the image of this folder, built when it is not there yet. Prints its address with its digest.
built() {
  local name="$images/$1" tag digest
  tag="$(cd "$2" && cat Dockerfile $(ls | grep -v '^Dockerfile') | sha256sum | cut -c1-12)"
  gcloud artifacts docker images describe "$name:$tag" --project "$PROJECT" >/dev/null 2>&1 || \
    gcloud builds submit "$2" --timeout 1800 --project "$PROJECT" --tag "$name:$tag" --quiet >&2 || no_build
  digest="$(gcloud artifacts docker images describe "$name:$tag" --project "$PROJECT" --format='value(image_summary.digest)')"
  [ -n "$digest" ] || stop "the image $1 was not found after the build."
  printf '%s@%s' "$name" "$digest"
}

mkdir "$work/clock" "$work/look" "$work/engine" "$work/parts"
cp "$HERE/Dockerfile" "$HERE/clock.py" "$HERE/requirements.txt" "$work/clock"
cp "$HERE/../site-look/Dockerfile" "$HERE/../../src/site_publish/look.py" "$work/look"
cp "$HERE/../engine/Dockerfile" "$HERE/../engine/start.py" "$HERE/../../requirements.txt" "$HERE/../../requirements-ci.lock" "$work/engine"
cp "$HERE/../parts/Dockerfile" "$HERE/../parts/start.py" "$HERE/../../requirements.txt" "$HERE/../../requirements-ci.lock" "$HERE/../../requirements-music.txt" "$work/parts"
clock_image="$(built zeitgeist-clock "$work/clock")"
look_image="$(built site-look "$work/look")"
engine_image="$(built zeitgeist-engine "$work/engine")"
parts_image="$(built zeitgeist-parts "$work/parts")"

say "4 of 5  Making the plan"
gcloud storage buckets describe "gs://$STATE_BUCKET" >/dev/null 2>&1 || \
  gcloud storage buckets create "gs://$STATE_BUCKET" --project "$PROJECT" --location us-east1 --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update "gs://$STATE_BUCKET" --versioning --quiet
cd "$HERE/terraform"
locked='When it says "state lock", keep these lines for the repair.'
again terraform init -input=false -reconfigure -backend-config="bucket=$STATE_BUCKET" >/dev/null || stop "Terraform could not start, for the reason above. Run this again later."

# Terraform leaves errored.tfstate when it could not write its list of what it made to the bucket. Without that list, the next plan would make things twice.
save_list() {
  [ -s errored.tfstate ] || return 0
  again terraform state push errored.tfstate || stop "Terraform could not save its list of what it made. Keep this window open and run $HERE/setup.sh again in a few minutes, which saves the list first. $locked"
  mv errored.tfstate "$work/saved.tfstate"
}
save_list
plan="$work/plan"
made=""
for try in 1 2 3; do
  again terraform plan -input=false -parallelism=4 -out="$plan" -var "project=$PROJECT" -var "clock_image=$clock_image" -var "look_image=$look_image" -var "engine_image=$engine_image" -var "parts_image=$parts_image" || \
    stop "the plan could not be made, for the reason above. Nothing was changed. Run this again later. $locked"
  terraform show -json "$plan" | python3 -I "$HERE/check_plan.py" || \
    stop "this is not the expected plan. Nothing of it was made. When a line above says \"would delete and create\", an earlier run was cut off while it made that thing: delete nothing, and keep these lines for the repair."

  say "5 of 5  Your yes"
  ask "Type yes to make what the plan shows: " || answer=""
  [ "$answer" = "yes" ] || stop "nothing of this plan was applied."
  # Empty places for the engine's four service keys and the five of music, page and link. The GitHub workflows "Engine keys" and "Page keys" fill them later.
  for name in engine-gemini engine-bfl engine-unsplash engine-apify page-jamendo page-hostinger page-hidden-path page-private-words page-vote-salt; do
    gcloud secrets describe "$name" --project "$PROJECT" >/dev/null 2>&1 || \
      gcloud secrets create "$name" --replication-policy automatic --project "$PROJECT" --quiet
  done
  if terraform apply -input=false -parallelism=4 "$plan"; then
    made="all"
    break
  fi
  save_list
  [ "$try" = 3 ] || say "The plan was not made in full, for the reason above. What is made stays. Next comes a plan for the rest, and it asks for your yes again."
done
[ -n "$made" ] || stop "a part is still missing after three tries, for the reason above. What is made stays. When the reason is a connection, run this again later. When it says \"already exists\", keep these lines for the repair."
say "Everything in the plan is made. The clock starts the edition at 03:47 New York time from the next night, unless you paused it. To switch it off: gcloud scheduler jobs pause zeitgeist-clock-first --location us-east1 (and the same for zeitgeist-clock-second). The engine's own timer, zeitgeist-engine-night, is made paused."

missing=""
there engine-gemini || missing+="
https://github.com/Siyuan-Zhu/Siyuan-Zhu/actions/workflows/engine_keys.yml (the edition's four keys)"
there page-hostinger || missing+="
https://github.com/Siyuan-Zhu/Siyuan-Zhu/actions/workflows/page_keys.yml (the five of music, page and link)"
[ -z "$missing" ] || say "One step is left, on GitHub: copy the keys. Open each page below, choose Run workflow, then approve the run if GitHub asks:$missing"
ask "When every run is green, press Enter for the free check. To check another time, type later: " answer || answer="later"
check=(gcloud run jobs execute zeitgeist-engine --region us-east1 --project "$PROJECT" --args check --wait)
[ -z "$answer" ] || { say "The free check has not run yet. To run it: ${check[*]}"; exit 0; }
since="$(date -u +%Y-%m-%dT%H:%M:%SZ)"   # an earlier check's reasons are not this one's
if "${check[@]}"; then
  say "Ready: the engine can make an edition here. It makes none until its timer is switched on."
else
  reasons=""
  for wait in 5 10 20 0; do   # the log can come a little after the job's end
    reasons="$(gcloud logging read "resource.type=\"cloud_run_job\" AND resource.labels.job_name=\"zeitgeist-engine\" AND timestamp>=\"$since\"" \
      --project "$PROJECT" --limit 200 --order asc --format 'value(textPayload,jsonPayload)' || true)"
    [ -z "$reasons" ] || break
    sleep "$wait"
  done
  say "${reasons:-The log is still empty. Look at the job zeitgeist-engine in Cloud Run.}"
  stop "the free check failed. Nothing public changed and nothing was paid. When the last lines above name the token, the variables, the checkout or the right to write, make a new token and run: NEW_ENGINE_TOKEN=yes $0
For any other reason, keep those lines for the repair."
fi
