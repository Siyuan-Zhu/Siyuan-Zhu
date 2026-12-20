# Cloud clock

## What it does

A small Cloud Run job starts the daily workflow on GitHub. Cloud Scheduler runs it at 02:05 New York time and again at 02:40. The 02:40 run first checks whether a run of the workflow has started since 02:00 and does nothing if one has. The job reads a GitHub token from the Secret Manager secret `github-dispatch-token`, which is created by hand. It prints one line (`dispatched 204`, `already started` or `failed <status>`) and never prints the token.

The Terraform here also defines the `git-readme-features-site-kept` bucket (private, versioned) and the `site-publish` service account that the GitHub environment `site-publish` uses through the existing workload identity pool.

## Plan

Build and push the image with Cloud Build, then run a plan only:

```
gcloud builds submit deploy/cloud-clock --project git-readme-features \
  --tag us-central1-docker.pkg.dev/git-readme-features/zeitgeist-runtime/zeitgeist-clock:1
cd deploy/cloud-clock/terraform
terraform init && terraform plan -var clock_image=us-central1-docker.pkg.dev/git-readme-features/zeitgeist-runtime/zeitgeist-clock@DIGEST
```

The plan imports the existing GitHub provider. It should show one change to it: the added attribute `attribute.repository_environment`. Any other change to the provider means the file no longer matches it, so stop there.

## Apply

David runs `terraform apply`. Nobody else applies it.
