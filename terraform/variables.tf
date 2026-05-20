variable "project_id" {
  description = "GCP project ID"
  type        = string
  default     = "communities-adhesion-agent"
}

variable "region" {
  description = "GCP region for all resources"
  type        = string
  default     = "us-central1"
}

variable "image" {
  description = "Full container image URI, e.g. gcr.io/communities-adhesion-agent/agent-node:latest"
  type        = string
  default = "gcr.io/communities-adhesion-agent/agent-node:latest"
}

variable "gcs_bucket" {
  description = "GCS bucket name containing documents to validate"
  type        = string
  default = "communities-adhesion-agent-french-doc-validator-docs"
}

variable "agent_resource" {
  description = "Vertex AI Agent Engine resource name, e.g. projects/PROJECT/locations/LOCATION/reasoningEngines/ID"
  type        = string
  # default = "projects/927256329380/locations/us-central1/reasoningEngines/4725890641937039360"
  default = "projects/927256329380/locations/us-central1/reasoningEngines/7085776846679179264"
}

variable "allow_unauthenticated" {
  description = "Expose the Cloud Run service publicly (set false for internal-only)"
  type        = bool
  default     = true
}
