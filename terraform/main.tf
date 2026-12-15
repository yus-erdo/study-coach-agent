terraform {
  required_version = ">= 1.6.0"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

# 1. Least-Privilege Service Account for Study Coach Agent Runtime
resource "google_service_account" "study_coach_sa" {
  account_id   = "${var.service_name}-sa"
  display_name = "Study Coach Agent Least-Privilege Runtime SA"
}

locals {
  runtime_roles = [
    "roles/aiplatform.user",              # Vertex AI Gemini & Memory Bank access
    "roles/secretmanager.secretAccessor", # Fetch API keys / DB secrets at runtime
    "roles/cloudtrace.agent",             # Export OpenTelemetry distributed traces
    "roles/logging.logWriter",            # Write structured JSON logs
    "roles/monitoring.metricWriter",      # Publish operational metrics
    "roles/dlp.user",                     # Optional Cloud DLP PII redaction
  ]
}

resource "google_project_iam_member" "runtime_iam" {
  for_each = toset(local.runtime_roles)
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.study_coach_sa.email}"
}

# 2. Artifact Registry Repository for Versioned Agent Containers
resource "google_artifact_registry_repository" "agent_repo" {
  location      = var.region
  repository_id = "${var.service_name}-repo"
  description   = "Container registry for Study Coach Agent"
  format        = "DOCKER"
}

# 3. Google Cloud Secret Manager (Zero Hardcoded Secrets)
resource "google_secret_manager_secret" "gemini_api_key" {
  secret_id = "${var.service_name}-gemini-api-key"
  replication {
    auto {}
  }
}

# 4. Cloud Run Service with Canary Traffic Split & Secret Manager Injection
resource "google_cloud_run_v2_service" "study_coach" {
  name     = var.service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.study_coach_sa.email

    scaling {
      min_instance_count = 0
      max_instance_count = var.max_instances
    }

    containers {
      image = var.container_image

      ports {
        container_port = 8080
      }

      env {
        name  = "APP_ENV"
        value = var.app_env
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.region
      }
      env {
        name  = "USE_SECRET_MANAGER"
        value = "TRUE"
      }
      env {
        name  = "ENABLE_CLOUD_TRACE"
        value = "TRUE"
      }
      env {
        name  = "USE_CLOUD_DLP"
        value = var.use_cloud_dlp ? "TRUE" : "FALSE"
      }
      env {
        name = "GOOGLE_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.gemini_api_key.secret_id
            version = "latest"
          }
        }
      }
    }
  }

  # Canary / Safe Rollout traffic configuration
  traffic {
    type    = "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST"
    percent = var.canary_traffic_percent
  }
}
