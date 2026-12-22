# Cloud clock

## What it does

A small Cloud Run job starts the daily workflow on GitHub. Cloud Scheduler runs it at 03:47 New York time, the hour the Mac used, and again at 04:20. The second run first checks whether a run of the workflow has started since 03:45 and does nothing if one has. When the edition is already out, a start finds it, ends in about a minute and pays for nothing. The job reads a GitHub token from the Secret Manager secret `github-dispatch-token`, which is created by hand. It prints one line (`dispatched 204`, `already started` or `failed <status>`) and never prints the token.

The Terraform here also defines the `git-readme-features-site-kept` bucket (private, versioned) and the `site-publish` service account that the GitHub environment `site-publish` uses through the existing workload identity pool.

The second start covers a night that never started. It does not repeat a night that started and failed: the engine refuses a second try of the same code on the same day.

## Set it up (David, once)

1. **Make the GitHub token.** On GitHub: Settings, Developer settings, Fine-grained tokens. Only this repository, with one permission: Actions, read and write. Put it in Secret Manager's web form as a new secret named `github-dispatch-token`. Never type it into a command or a chat. Note the day it ends: on that day the clock stops starting the edition.
2. **Open Google Cloud Shell** and run:

```
git clone --depth 1 https://github.com/Siyuan-Zhu/Siyuan-Zhu && Siyuan-Zhu/deploy/cloud-clock/setup.sh
```

3. **Read the plan and type yes.** The script stops by itself when the plan would delete something or change more of the existing GitHub provider than the one added attribute. Nobody else runs it.

Running it again is safe. Terraform's state is kept in the private bucket `git-readme-features-terraform-state`.

## Undo

Pause both timers. The Mac's start and GitHub's own timer stay as they are.

```
gcloud scheduler jobs pause zeitgeist-clock-first --location us-east1
gcloud scheduler jobs pause zeitgeist-clock-second --location us-east1
```
