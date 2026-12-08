output "bucket" { value = google_storage_bucket.docs.name }
output "registry" { value = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}" }
# 공개 주소는 web 하나. 나머지는 비공개(IAM)
output "web_url" { value = local.run_ready ? google_cloud_run_v2_service.svc["web"].uri : "" }
output "service_urls" { value = { for k, v in google_cloud_run_v2_service.svc : k => v.uri } }
output "service_accounts" {
  value = { for k, v in {
    mcp      = google_service_account.mcp, agent = google_service_account.agent,
    verifier = google_service_account.verifier, web = google_service_account.web
  } : k => v.email }
}
