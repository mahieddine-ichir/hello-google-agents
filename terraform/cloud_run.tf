resource "google_cloud_run_v2_service" "agent" {
  name     = "agent-python"
  location = var.region

  template {
    service_account = google_service_account.agent_sa.email

    scaling {
      min_instance_count = 0
      max_instance_count = 3
    }

    containers {
      image = var.image

      env {
        name  = "PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "LOCATION"
        value = var.region
      }
      env {
        name  = "GCS_BUCKET"
        value = var.gcs_bucket
      }
      env {
        name  = "AGENT_RESOURCE"
        value = var.agent_resource
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        # Only allocate CPU during request processing (serverless billing)
        cpu_idle = false
      }

      ports {
        container_port = 8080
      }

      startup_probe {
        http_get {
          path = "/health"
        }
        initial_delay_seconds = 5
        period_seconds        = 5
        failure_threshold     = 3
      }
    }
  }
}

resource "google_cloud_run_v2_service_iam_member" "public_invoker" {
  count    = var.allow_unauthenticated ? 1 : 0
  project  = google_cloud_run_v2_service.agent.project
  location = google_cloud_run_v2_service.agent.location
  name     = google_cloud_run_v2_service.agent.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

output "service_url" {
  description = "Public URL of the deployed agent API"
  value       = google_cloud_run_v2_service.agent.uri
}

output "service_account_email" {
  description = "Service account email used by the Cloud Run service"
  value       = google_service_account.agent_sa.email
}
