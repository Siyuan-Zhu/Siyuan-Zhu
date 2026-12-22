#!/usr/bin/env bash
# The owner's one command for the cloud clock and the private bucket. Made for Google Cloud Shell, where gcloud and terraform are
# there and signed in. It shows the plan, stops when the plan is not the expected one, and applies only after a typed yes.
# Running it again is safe: what exists stays. The GitHub token is never asked for here; it is entered in Secret Manager's web form.
set -euo pipefail

PROJECT="${PROJECT:-git-readme-features}"
IMAGE_REGION="us-central1"
REPOSITORY="zeitgeist-runtime"
STATE_BUCKET="${PROJECT}-terraform-state"
SECRET="github-dispatch-token"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

say() { printf '\n%s\n' "$*"; }
stop() { printf '\nStopped: %s\n' "$*" >&2; exit 1; }

for tool in gcloud terraform python3; do
  command -v "$tool" >/dev/null || stop "$tool is not here. Use Google Cloud Shell."
done
gcloud projects describe "$PROJECT" --format='value(projectId)' >/dev/null || stop "this sign-in cannot see the project $PROJECT."

say "1 of 5  Switching on the services it needs"
gcloud services enable run.googleapis.com cloudscheduler.googleapis.com secretmanager.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com iam.googleapis.com storage.googleapis.com --project "$PROJECT" --quiet

say "2 of 5  Looking for the GitHub token in Secret Manager (its value is not read)"
state="$(gcloud secrets versions describe latest --secret "$SECRET" --project "$PROJECT" --format='value(state)' 2>/dev/null || true)"
[ "$(printf '%s' "$state" | tr '[:lower:]' '[:upper:]')" = "ENABLED" ] || \
  stop "no enabled secret named $SECRET. Make it in the web form first (README, step 1), then run this again."

say "3 of 5  Building the clock's image"
gcloud artifacts repositories describe "$REPOSITORY" --location "$IMAGE_REGION" --project "$PROJECT" >/dev/null 2>&1 || \
  gcloud artifacts repositories create "$REPOSITORY" --repository-format docker --location "$IMAGE_REGION" --project "$PROJECT" --quiet
name="${IMAGE_REGION}-docker.pkg.dev/${PROJECT}/${REPOSITORY}/zeitgeist-clock"
tag="$(cat "$HERE/Dockerfile" "$HERE/clock.py" "$HERE/requirements.txt" | sha256sum | cut -c1-12)"
gcloud artifacts docker images describe "$name:$tag" --project "$PROJECT" >/dev/null 2>&1 || \
  gcloud builds submit "$HERE" --project "$PROJECT" --tag "$name:$tag" --quiet
digest="$(gcloud artifacts docker images describe "$name:$tag" --project "$PROJECT" --format='value(image_summary.digest)')"
[ -n "$digest" ] || stop "the image was not found after the build."

say "4 of 5  Making the plan"
gcloud storage buckets describe "gs://$STATE_BUCKET" >/dev/null 2>&1 || \
  gcloud storage buckets create "gs://$STATE_BUCKET" --project "$PROJECT" --location us-east1 --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update "gs://$STATE_BUCKET" --versioning --quiet
cd "$HERE/terraform"
terraform init -input=false -reconfigure -backend-config="bucket=$STATE_BUCKET" >/dev/null
plan="$(mktemp)"
trap 'rm -f "$plan"' EXIT
terraform plan -input=false -out="$plan" -var "project=$PROJECT" -var "clock_image=$name@$digest"
terraform show -json "$plan" | python3 -I "$HERE/check_plan.py" || stop "this is not the expected plan. Nothing was changed by it."

say "5 of 5  Your yes"
read -r -p "Type yes to make what the plan shows: " answer
[ "$answer" = "yes" ] || stop "nothing was applied."
terraform apply -input=false "$plan"
say "Done. The clock starts the edition at 03:47 New York time from the next night. To switch it off: gcloud scheduler jobs pause zeitgeist-clock-first --location us-east1 (and the same for zeitgeist-clock-second)."
