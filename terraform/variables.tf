variable "project_id" {
  description = "Target Google Cloud project ID"
  type        = string
}

variable "region" {
  description = "Google Cloud region for Cloud Run and Artifact Registry"
  type        = string
  default     = "us-central1"
}

variable "service_name" {
  description = "Base name for the Cloud Run service and supporting resources"
  type        = string
  default     = "study-coach-agent"
}

variable "app_env" {
  description = "Deployment environment (staging or production)"
  type        = string
  default     = "staging"
}

variable "container_image" {
  description = "Immutable container image URI built by CI/CD"
  type        = string
}

variable "max_instances" {
  description = "Maximum autoscaling container instances"
  type        = number
  default     = 5
}

variable "canary_traffic_percent" {
  description = "Percentage of traffic routed to the latest revision during canary rollout"
  type        = number
  default     = 100
}

variable "use_cloud_dlp" {
  description = "Enable Google Cloud DLP API for PII redaction in logs and memory"
  type        = bool
  default     = false
}
