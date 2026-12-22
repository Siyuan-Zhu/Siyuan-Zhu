output "clock_service_account_email" {
  value = google_service_account.clock.email
}

output "site_publish_service_account_email" {
  value = google_service_account.site_publish.email
}

output "site_kept_bucket" {
  value = google_storage_bucket.site_kept.name
}

output "site_look_bucket" {
  value = google_storage_bucket.site_look.name
}

output "site_look_job" {
  value = google_cloud_run_v2_job.site_look.id
}
