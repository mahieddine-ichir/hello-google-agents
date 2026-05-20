data "google_project" "project" {}

locals {
  gcs_service_agent      = "service-${data.google_project.project.number}@gs-project-accounts.iam.gserviceaccount.com"
  compute_sa             = "${data.google_project.project.number}-compute@developer.gserviceaccount.com"
  eventarc_service_agent = "service-${data.google_project.project.number}@gcp-sa-eventarc.iam.gserviceaccount.com"
}

# Eventarc service agent needs storage.admin on the bucket to register the GCS notification
resource "google_storage_bucket_iam_member" "eventarc_storage_admin" {
  bucket = var.gcs_bucket
  role   = "roles/storage.admin"
  member = "serviceAccount:${local.eventarc_service_agent}"
}

# GCS service agent must be able to publish Pub/Sub messages (Eventarc GCS trigger requirement)
resource "google_project_iam_member" "gcs_pubsub_publisher" {
  project = var.project_id
  role    = "roles/pubsub.publisher"
  member  = "serviceAccount:${local.gcs_service_agent}"
}

# Compute SA must be able to invoke the Cloud Run service (Eventarc calls it on behalf of this SA)
resource "google_cloud_run_v2_service_iam_member" "eventarc_invoker" {
  project  = var.project_id
  location = var.region
  name     = "agent-api"
  role     = "roles/run.invoker"
  member   = "serviceAccount:${local.compute_sa}"
}

resource "google_eventarc_trigger" "adhesion_gcs_trigger" {
  name            = "adhesion-gcs-trigger"
  location        = var.region
  service_account = local.compute_sa

  matching_criteria {
    attribute = "type"
    value     = "google.cloud.storage.object.v1.finalized"
  }

  matching_criteria {
    attribute = "bucket"
    value     = var.gcs_bucket
  }

  destination {
    cloud_run_service {
      service = "agent-api"
      region  = var.region
      path    = "/gcs-trigger"
    }
  }

  depends_on = [
    google_project_iam_member.gcs_pubsub_publisher,
    google_cloud_run_v2_service_iam_member.eventarc_invoker,
    google_storage_bucket_iam_member.eventarc_storage_admin,
  ]
}
