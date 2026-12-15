output "service_url" {
  description = "Deployed Cloud Run endpoint URL for Study Coach Agent"
  value       = google_cloud_run_v2_service.study_coach.uri
}

output "service_account_email" {
  description = "Least-privilege runtime Service Account email"
  value       = google_service_account.study_coach_sa.email
}

output "artifact_registry_repo" {
  description = "Artifact Registry repository name"
  value       = google_artifact_registry_repository.agent_repo.name
}

output "gemini_api_key_secret_id" {
  description = "Secret Manager secret ID for Gemini API key injection"
  value       = google_secret_manager_secret.gemini_api_key.secret_id
}
