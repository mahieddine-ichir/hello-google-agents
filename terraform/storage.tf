resource "google_storage_bucket" "docs" {
  name          = var.gcs_bucket
  location      = var.region
  force_destroy = true

  uniform_bucket_level_access = true
}
