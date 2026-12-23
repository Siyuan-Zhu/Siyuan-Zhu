# The night's music, director, page and link as jobs in this project (deploy/parts, scripts/cloud_parts.py). Each has its own account and its own keys, and starts the
# next one when it ends. The director's job is made now, so that the setup needn't run again when the art director comes; until then it only starts the page. No timer starts any of them. The engine's account may start the music: scripts/cloud_night.py does so once START_PARTS is on, with the owner's yes.
locals {
  # What each part may read. A test compares this with the keys that its job names in the workflow file. The director's stand here ahead of its job:
  # the model's, the two that building a page asks for, and all four of the edition's for the refresh of the spend ledger, which reads each account.
  part_keys = {
    music    = ["engine-gemini", "engine-bfl", "engine-unsplash", "engine-apify", "page-jamendo"]
    director = ["engine-gemini", "engine-bfl", "engine-unsplash", "engine-apify", "page-jamendo"]
    page     = ["page-hostinger", "page-hidden-path", "page-private-words", "page-jamendo", "engine-unsplash"]
    link     = ["page-vote-salt"]
  }
  part_accounts = {
    music    = google_service_account.music.email
    director = google_service_account.director.email
    page     = google_service_account.site_publish.email
    link     = google_service_account.link.email
  }
  part_reads = { for pair in flatten([for part, keys in local.part_keys : [for key in keys : { part = part, key = key }]]) : "${pair.part}/${pair.key}" => pair }

  # setup.sh makes these five empty; the GitHub workflow "Page keys" copies the keys into them. So no value passes through Terraform.
  page_keys = toset(["page-jamendo", "page-hostinger", "page-hidden-path", "page-private-words", "page-vote-salt"])
}

resource "google_service_account" "music" {
  account_id   = "zeitgeist-music"
  display_name = "Zeitgeist music job"
}

resource "google_service_account" "director" {
  account_id   = "zeitgeist-director"
  display_name = "Zeitgeist director job"
}

resource "google_service_account" "link" {
  account_id   = "zeitgeist-link"
  display_name = "Zeitgeist link job"
}

resource "google_secret_manager_secret_iam_member" "part_reads_key" {
  for_each  = local.part_reads
  project   = var.project
  secret_id = each.value.key
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${local.part_accounts[each.value.part]}"
}

# The link is written to the profile, so this account alone of the four has the GitHub token.
resource "google_secret_manager_secret_iam_member" "link_reads_token" {
  secret_id = data.google_secret_manager_secret.engine_github_token.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.link.email}"
}

# Only a run of this repository in the GitHub environment site-publish may add a version, and it can't read one.
resource "google_secret_manager_secret_iam_member" "page_keys_are_copied" {
  for_each   = local.page_keys
  project    = var.project
  secret_id  = each.key
  role       = "roles/secretmanager.secretVersionAdder"
  member     = "principalSet://iam.googleapis.com/projects/${data.google_project.this.number}/locations/global/workloadIdentityPools/${var.wif_pool_name}/attribute.repository_environment/${var.github_repo}@site-publish"
  depends_on = [google_iam_workload_identity_pool_provider.github]
}

# The private store. The page's account has this right already (main.tf).
resource "google_project_iam_member" "part_store" {
  for_each = toset(["music", "director", "link"])
  project  = var.project
  role     = "roles/datastore.user"
  member   = "serviceAccount:${local.part_accounts[each.key]}"
}

# The repository variables of a night, one file a day. The edition's job writes it, and the parts only read it. So a part that went wrong can't turn a switch
# or name another bucket for the ones after it.
resource "google_storage_bucket" "night_switches" {
  name                        = "${var.project}-night-switches"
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

resource "google_storage_bucket_iam_member" "engine_writes_switches" {
  bucket = google_storage_bucket.night_switches.name
  role   = "roles/storage.objectUser"
  member = "serviceAccount:${google_service_account.engine.email}"
}

resource "google_storage_bucket_iam_member" "parts_read_switches" {
  for_each = local.part_accounts
  bucket   = google_storage_bucket.night_switches.name
  role     = "roles/storage.objectViewer"
  member   = "serviceAccount:${each.value}"
}

# What the art director asks and hears is written down as it happens, so a run that stopped can go on without paying twice. In the private bucket its account
# reaches this one folder only, and it can't list the bucket: it reads files whose names it knows.
resource "google_storage_bucket_iam_member" "director_keeps" {
  bucket = google_storage_bucket.site_kept.name
  role   = "roles/storage.objectUser"
  member = "serviceAccount:${google_service_account.director.email}"

  condition {
    title      = "the art director's own folder"
    expression = "resource.name.startsWith(\"projects/_/buckets/${google_storage_bucket.site_kept.name}/objects/director/\")"
  }
}

resource "google_cloud_run_v2_job" "music" {
  name     = "zeitgeist-music"
  location = var.region

  template {
    template {
      service_account = google_service_account.music.email
      max_retries     = 0
      timeout         = "4200s" # GitHub gives the job 45 minutes

      containers {
        image = var.parts_image
        args  = ["music"]

        resources {
          limits = {
            cpu    = "4"
            memory = "8Gi"
          }
        }

        env {
          name  = "NEXT_JOB"
          value = google_cloud_run_v2_job.director.id
        }
        env {
          name  = "SWITCHES_BUCKET"
          value = google_storage_bucket.night_switches.name
        }
      }
    }
  }
}

resource "google_cloud_run_v2_job" "director" {
  name     = "zeitgeist-director"
  location = var.region

  template {
    template {
      service_account = google_service_account.director.email
      max_retries     = 0
      timeout         = "5400s" # room for several rounds of building pages and looking at them; the workflow file sets the real limit

      containers {
        image = var.parts_image
        args  = ["director"]

        # Pages in a browser, several rounds of them. Files count as memory here.
        resources {
          limits = {
            cpu    = "4"
            memory = "16Gi"
          }
        }

        env {
          name  = "NEXT_JOB"
          value = google_cloud_run_v2_job.page.id
        }
        env {
          name  = "SWITCHES_BUCKET"
          value = google_storage_bucket.night_switches.name
        }
      }
    }
  }
}

resource "google_cloud_run_v2_job" "page" {
  name     = "zeitgeist-page"
  location = var.region

  template {
    template {
      service_account = google_service_account.site_publish.email
      max_retries     = 0
      timeout         = "11700s" # GitHub gives the job 180 minutes

      containers {
        image = var.parts_image
        args  = ["page"]

        # As much as GitHub's machine has. Files count as memory here.
        resources {
          limits = {
            cpu    = "4"
            memory = "16Gi"
          }
        }

        env {
          name  = "NEXT_JOB"
          value = google_cloud_run_v2_job.link.id
        }
        env {
          name  = "SWITCHES_BUCKET"
          value = google_storage_bucket.night_switches.name
        }
      }
    }
  }
}

resource "google_cloud_run_v2_job" "link" {
  name     = "zeitgeist-link"
  location = var.region

  template {
    template {
      service_account = google_service_account.link.email
      max_retries     = 0
      timeout         = "1800s" # GitHub gives the job 15 minutes

      containers {
        image = var.parts_image
        args  = ["link"]

        resources {
          limits = {
            cpu    = "2"
            memory = "4Gi"
          }
        }

        env {
          name  = "SWITCHES_BUCKET"
          value = google_storage_bucket.night_switches.name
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

  depends_on = [google_secret_manager_secret_iam_member.link_reads_token]
}

# Each part may start one job, the next one, and only as it stands here: roles/run.invoker does not hold the right to change its settings for a run.
resource "google_cloud_run_v2_job_iam_member" "engine_starts_music" {
  project  = var.project
  location = var.region
  name     = google_cloud_run_v2_job.music.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.engine.email}"
}

resource "google_cloud_run_v2_job_iam_member" "music_starts_director" {
  project  = var.project
  location = var.region
  name     = google_cloud_run_v2_job.director.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.music.email}"
}

resource "google_cloud_run_v2_job_iam_member" "director_starts_page" {
  project  = var.project
  location = var.region
  name     = google_cloud_run_v2_job.page.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.director.email}"
}

resource "google_cloud_run_v2_job_iam_member" "page_starts_link" {
  project  = var.project
  location = var.region
  name     = google_cloud_run_v2_job.link.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.site_publish.email}"
}
