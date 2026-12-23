terraform {
  required_version = ">= 1.6.0" # the import block below names its id with variables

  # The state is kept in a private bucket, so it does not live on one computer. setup.sh gives the bucket's name.
  backend "gcs" {
    prefix = "cloud-clock"
  }

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.14.0"
    }
  }
}

provider "google" {
  project = var.project
  region  = var.region
}

data "google_project" "this" {
  project_id = var.project
}

# The token secret is created by hand. Terraform only reads it.
data "google_secret_manager_secret" "dispatch_token" {
  project   = var.project
  secret_id = "github-dispatch-token"
}

resource "google_service_account" "clock" {
  account_id   = "zeitgeist-clock"
  display_name = "Zeitgeist clock job"
}

resource "google_secret_manager_secret_iam_member" "clock_reads_token" {
  project   = var.project
  secret_id = data.google_secret_manager_secret.dispatch_token.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.clock.email}"
}

resource "google_cloud_run_v2_job" "clock" {
  name     = "zeitgeist-clock"
  location = var.region

  template {
    template {
      service_account = google_service_account.clock.email
      max_retries     = 0
      timeout         = "120s"

      containers {
        image = var.clock_image

        env {
          name  = "GITHUB_REPO"
          value = var.github_repo
        }
        env {
          name  = "GOOGLE_CLOUD_PROJECT"
          value = var.project
        }
      }
    }
  }
}

resource "google_service_account" "scheduler" {
  account_id   = "zeitgeist-clock-scheduler"
  display_name = "Zeitgeist clock scheduler"
}

# The second start sets a variable for its run. That needs run.jobs.runWithOverrides, which roles/run.invoker does not hold.
resource "google_cloud_run_v2_job_iam_member" "scheduler_invokes" {
  project  = var.project
  location = var.region
  name     = google_cloud_run_v2_job.clock.name
  role     = "roles/run.jobsExecutorWithOverrides"
  member   = "serviceAccount:${google_service_account.scheduler.email}"
}

locals {
  run_url = "https://run.googleapis.com/v2/projects/${var.project}/locations/${var.region}/jobs/${google_cloud_run_v2_job.clock.name}:run"
}

# A start that fails is not tried again: that is Google's default. No timer here says so itself, because the provider never sends a 0, and every later plan
# would want to add it again.
resource "google_cloud_scheduler_job" "clock_main" {
  name      = "zeitgeist-clock-first"
  region    = var.region
  schedule  = "47 3 * * *"
  time_zone = "America/New_York"

  http_target {
    http_method = "POST"
    uri         = local.run_url

    oauth_token {
      service_account_email = google_service_account.scheduler.email
    }
  }

  # The owner pauses and starts it. A later setup leaves it as it is.
  lifecycle {
    ignore_changes = [paused]
  }
}

# The job skips itself when a run has started since 03:45.
resource "google_cloud_scheduler_job" "clock_backup" {
  name      = "zeitgeist-clock-second"
  region    = var.region
  schedule  = "20 4 * * *"
  time_zone = "America/New_York"

  http_target {
    http_method = "POST"
    uri         = local.run_url
    headers = {
      "Content-Type" = "application/json"
    }
    body = base64encode(jsonencode({
      overrides = {
        containerOverrides = [{
          env = [{ name = "ONLY_IF_NOT_STARTED", value = "1" }]
        }]
      }
    }))

    oauth_token {
      service_account_email = google_service_account.scheduler.email
    }
  }

  # The owner pauses and starts it. A later setup leaves it as it is.
  lifecycle {
    ignore_changes = [paused]
  }
}

resource "google_storage_bucket" "site_kept" {
  name                        = "git-readme-features-site-kept"
  location                    = "us-east1"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  versioning {
    enabled = true
  }

  lifecycle_rule {
    condition {
      days_since_noncurrent_time = 30
    }
    action {
      type = "Delete"
    }
  }
}

resource "google_service_account" "site_publish" {
  account_id   = "site-publish"
  display_name = "Site publish (GitHub environment site-publish)"
}

resource "google_storage_bucket_iam_member" "site_publish_objects" {
  bucket = google_storage_bucket.site_kept.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.site_publish.email}"
}

resource "google_project_iam_member" "site_publish_datastore" {
  project = var.project
  role    = "roles/datastore.user"
  member  = "serviceAccount:${google_service_account.site_publish.email}"
}

# The existing GitHub provider, brought under terraform with one attribute added. The four existing attributes and
# the condition are kept exactly as they are, so the bindings that use them keep working. The new attribute joins the
# repository and the GitHub environment: only a job of this repository running in environment site-publish matches it.
import {
  to = google_iam_workload_identity_pool_provider.github
  id = "projects/${var.project}/locations/global/workloadIdentityPools/${var.wif_pool_name}/providers/${var.wif_provider_name}"
}

resource "google_iam_workload_identity_pool_provider" "github" {
  project                            = var.project
  workload_identity_pool_id          = var.wif_pool_name
  workload_identity_pool_provider_id = var.wif_provider_name
  display_name                       = "GitHub Actions OIDC Provider"
  attribute_condition                = "assertion.repository_owner == 'Siyuan-Zhu'"
  attribute_mapping = {
    "google.subject"                   = "assertion.sub"
    "attribute.actor"                  = "assertion.actor"
    "attribute.repository"             = "assertion.repository"
    "attribute.repository_owner"       = "assertion.repository_owner"
    "attribute.repository_environment" = "assertion.repository + '@' + (has(assertion.environment) ? assertion.environment : '')"
  }
  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_service_account_iam_member" "site_publish_wif" {
  service_account_id = google_service_account.site_publish.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/projects/${data.google_project.this.number}/locations/global/workloadIdentityPools/${var.wif_pool_name}/attribute.repository_environment/${var.github_repo}@site-publish"
  depends_on         = [google_iam_workload_identity_pool_provider.github]
}
