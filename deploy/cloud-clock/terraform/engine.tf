# The engine's job: makes the night's edition in this project and publishes it to the profile (deploy/engine, scripts/cloud_night.py). Its timer is made
# paused. While it is paused, GitHub makes the edition, started by the clock above. The switch: pause zeitgeist-clock-first, then resume
# zeitgeist-engine-night. zeitgeist-clock-second stays on: it makes the edition when the engine made none, and its green run starts the night's page.
locals {
  # setup.sh makes these four empty; the GitHub workflow "Engine keys" copies the keys into them. So no value passes through Terraform.
  engine_keys = toset(["engine-gemini", "engine-bfl", "engine-unsplash", "engine-apify"])
}

# Made by hand in Secret Manager's form: a GitHub token that may write to this one repository and read its variables.
data "google_secret_manager_secret" "engine_github_token" {
  project   = var.project
  secret_id = "engine-github-token"
}

resource "google_service_account" "engine" {
  account_id   = "zeitgeist-engine"
  display_name = "Zeitgeist engine job"
}

resource "google_secret_manager_secret_iam_member" "engine_reads_key" {
  for_each  = local.engine_keys
  project   = var.project
  secret_id = each.key
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.engine.email}"
}

resource "google_secret_manager_secret_iam_member" "engine_reads_token" {
  secret_id = data.google_secret_manager_secret.engine_github_token.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.engine.email}"
}

# Only a run of this repository in the GitHub environment engine-keys may add a version, and it can't read one.
resource "google_secret_manager_secret_iam_member" "keys_are_copied" {
  for_each   = local.engine_keys
  project    = var.project
  secret_id  = each.key
  role       = "roles/secretmanager.secretVersionAdder"
  member     = "principalSet://iam.googleapis.com/projects/${data.google_project.this.number}/locations/global/workloadIdentityPools/${var.wif_pool_name}/attribute.repository_environment/${var.github_repo}@engine-keys"
  depends_on = [google_iam_workload_identity_pool_provider.github]
}

# The private store, and the log that the owner's alerts read.
resource "google_project_iam_member" "engine" {
  for_each = toset(["roles/datastore.user", "roles/logging.logWriter"])
  project  = var.project
  role     = each.key
  member   = "serviceAccount:${google_service_account.engine.email}"
}

# What a repair needs after a night that failed: the receipt and the pictures. GitHub keeps the same for seven days.
resource "google_storage_bucket" "engine_recovery" {
  name                        = "${var.project}-engine-recovery"
  location                    = "us-east1"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  soft_delete_policy {
    retention_duration_seconds = 0
  }

  lifecycle_rule {
    condition {
      age = 14
    }
    action {
      type = "Delete"
    }
  }
}

resource "google_storage_bucket_iam_member" "engine_keeps" {
  bucket = google_storage_bucket.engine_recovery.name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${google_service_account.engine.email}"
}

resource "google_cloud_run_v2_job" "engine" {
  name     = "zeitgeist-engine"
  location = var.region

  template {
    template {
      service_account = google_service_account.engine.email
      max_retries     = 0
      timeout         = "1800s"   # five minutes each for the checkout and the packages, 14 for the night, and room for the last steps

      containers {
        image = var.engine_image

        resources {
          limits = {
            cpu    = "4"
            memory = "8Gi"
          }
        }

        env {
          name  = "RECOVERY_BUCKET"
          value = google_storage_bucket.engine_recovery.name
        }
        env {
          name = "ENGINE_GITHUB_TOKEN"
          value_source {
            secret_key_ref {
              secret  = data.google_secret_manager_secret.engine_github_token.secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }

  depends_on = [google_secret_manager_secret_iam_member.engine_reads_token]
}

resource "google_cloud_run_v2_job_iam_member" "scheduler_invokes_engine" {
  project  = var.project
  location = var.region
  name     = google_cloud_run_v2_job.engine.name
  role     = "roles/run.jobsExecutorWithOverrides"
  member   = "serviceAccount:${google_service_account.scheduler.email}"
}

resource "google_cloud_scheduler_job" "engine_night" {
  name      = "zeitgeist-engine-night"
  region    = var.region
  schedule  = "47 3 * * *"
  time_zone = "America/New_York"
  paused    = true

  retry_config {
    retry_count = 0
  }

  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/projects/${var.project}/locations/${var.region}/jobs/${google_cloud_run_v2_job.engine.name}:run"
    headers = {
      "Content-Type" = "application/json"
    }
    body = base64encode(jsonencode({
      overrides = {
        containerOverrides = [{
          args = ["night"]
        }]
      }
    }))

    oauth_token {
      service_account_email = google_service_account.scheduler.email
    }
  }

  # The switch: the owner starts and pauses it. A later setup leaves it as it is.
  lifecycle {
    ignore_changes = [paused]
  }
}
