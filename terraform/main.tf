terraform {
  required_version = ">= 1.6"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.0"
    }
  }

  # Local state — fine for a dev/tutorial setup.
  # Swap this block for a `backend "gcs" {}` when moving to shared/production use.
}

provider "google" {
  project = var.project_id
  region  = var.region
}
