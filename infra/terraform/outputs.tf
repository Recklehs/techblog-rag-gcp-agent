output "bucket" { value = google_storage_bucket.docs.name }
output "registry" { value = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}" }
output "mcp_url" { value = length(google_cloud_run_v2_service.mcp) > 0 ? "${google_cloud_run_v2_service.mcp[0].uri}/mcp" : "" }
output "agent_url" { value = length(google_cloud_run_v2_service.agent) > 0 ? google_cloud_run_v2_service.agent[0].uri : "" }
output "mcp_service_account" { value = google_service_account.mcp.email }
output "agent_service_account" { value = google_service_account.agent.email }
