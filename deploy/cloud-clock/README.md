# Cloud clock

## What it does

A small Cloud Run job starts the daily workflow on GitHub. Cloud Scheduler runs it at 02:05 New York time and again at 02:40. The 02:40 run first checks whether a run of the workflow has started since 02:00 and does nothing if one has. The job reads a GitHub token from the Secret Manager secret `github-dispatch-token`, which is created by hand. It prints one line (`dispatched 204`, `already started` or `failed <status>`) and never prints the token.

The Terraform here also defines the `git-readme-features-site-kept` bucket (private, versioned) and the `site-publish` service account that the GitHub environment `site-publish` uses through the existing workload identity pool.

## Plan

Build and push the image, then run a plan only:

```
cd deploy/cloud-clock/terraform
terraform init && terraform plan -var clock_image=IMAGE -var wif_pool_name=POOL -var wif_provider_name=PROVIDER
```

Before planning, check that the provider maps the attribute named in `wif_principal_attribute` and restricts tokens to the repository.

## Apply

David runs `terraform apply`. Nobody else applies it.
