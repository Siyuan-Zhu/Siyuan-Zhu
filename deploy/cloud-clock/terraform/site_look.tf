# A second place to look at the site from. The page's publisher runs on GitHub; when GitHub gets no answer from the site, it puts a list of paths
# and fingerprints into this bucket and starts this job, which writes one word back. The job's account can reach this bucket and nothing else.
resource "google_storage_bucket" "site_look" {
  name                        = "${var.project}-site-look"
  location                    = "us-east1"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  # Without this Google keeps what was deleted for seven more days.
  soft_delete_policy {
    retention_duration_seconds = 0
  }

  lifecycle_rule {
    condition {
      age = 2
    }
    action {
      type = "Delete"
    }
  }
}

resource "google_service_account" "site_look" {
  account_id   = "site-look"
  display_name = "Site look job"
}

resource "google_storage_bucket_iam_member" "site_look_reads" {
  bucket = google_storage_bucket.site_look.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.site_look.email}"
}

resource "google_storage_bucket_iam_member" "site_look_writes" {
  bucket = google_storage_bucket.site_look.name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${google_service_account.site_look.email}"
}

resource "google_storage_bucket_iam_member" "site_publish_reads_look" {
  bucket = google_storage_bucket.site_look.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.site_publish.email}"
}

resource "google_storage_bucket_iam_member" "site_publish_writes_look" {
  bucket = google_storage_bucket.site_look.name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${google_service_account.site_publish.email}"
}

resource "google_cloud_run_v2_job" "site_look" {
  name     = "site-look"
  location = var.region

  template {
    template {
      service_account = google_service_account.site_look.email
      max_retries     = 0
      timeout         = "1800s"

      containers {
        image = var.look_image

        env {
          name  = "LOOK_BUCKET"
          value = google_storage_bucket.site_look.name
        }
      }
    }
  }
}

resource "google_cloud_run_v2_job_iam_member" "site_publish_starts_look" {
  project  = var.project
  location = var.region
  name     = google_cloud_run_v2_job.site_look.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.site_publish.email}"
}
