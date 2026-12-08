# techblog-rag on GCP (D-G05). 두 번에 나눠 apply 한다:
#   1차: 이미지 변수 없이 -> API, 버킷, Artifact Registry, 서비스 계정, 권한
#   2차: 이미지를 올린 뒤 mcp_image, agent_image, rag_corpus 를 주고 -> Cloud Run 서비스 2개
data "google_project" "this" {}

locals {
  bucket = var.bucket_name != "" ? var.bucket_name : "${var.project_id}-techblog-rag"
  services = toset([
    "aiplatform.googleapis.com", # RAG Engine, Gemini, 랭킹 API(RAG Engine 경유)
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com", # 이미지 빌드 (gcloud builds submit)
    "storage.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com", # ID 토큰 발급
    "logging.googleapis.com",
    "billingbudgets.googleapis.com",
    "firestore.googleapis.com", # 사용자별 일일 횟수 (D-G10)
  ])
}

resource "google_project_service" "apis" {
  for_each           = local.services
  service            = each.value
  disable_on_destroy = false
}

# ---------- 저장소 ----------
resource "google_storage_bucket" "docs" {
  name                        = local.bucket
  location                    = upper(var.region)
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true # 원본은 로컬 ../data 에 있으므로 destroy 때 같이 지운다
  depends_on                  = [google_project_service.apis]
}

resource "google_artifact_registry_repository" "images" {
  repository_id = "techblog"
  location      = var.region
  format        = "DOCKER"
  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"
    most_recent_versions { keep_count = 5 }
  }
  depends_on = [google_project_service.apis]
}

# ---------- 서비스 계정 (최소 권한) ----------
resource "google_service_account" "mcp" {
  account_id   = "techblog-mcp"
  display_name = "techblog MCP server (RAG Engine 검색)"
}

resource "google_service_account" "agent" {
  account_id   = "techblog-agent"
  display_name = "techblog ADK agent (Gemini 호출 + MCP 호출)"
}

# MCP: RAG Engine 검색(retrieveContexts)과 랭킹. 미리 정의된 역할 중 가장 좁은 것이 aiplatform.user.
resource "google_project_iam_member" "mcp_aiplatform" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.mcp.email}"
}

# 에이전트: Gemini 호출만. aiplatform.user 는 코퍼스 수정·삭제까지 되므로 predict 하나만 담은 사용자 정의 역할을 쓴다.
resource "google_project_iam_custom_role" "model_invoker" {
  role_id     = "techblogModelInvoker"
  title       = "techblog Gemini invoker"
  description = "Vertex AI 모델 호출(generateContent)만"
  permissions = ["aiplatform.endpoints.predict"]
}

resource "google_project_iam_member" "agent_model" {
  project = var.project_id
  role    = google_project_iam_custom_role.model_invoker.id
  member  = "serviceAccount:${google_service_account.agent.email}"
}

# RAG Engine 이 import 때 버킷을 읽는다. 서비스 에이전트는 첫 코퍼스를 만들 때 생긴다.
resource "google_storage_bucket_iam_member" "rag_reads_bucket" {
  count  = var.grant_rag_service_agent_bucket_read ? 1 : 0
  bucket = google_storage_bucket.docs.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:service-${data.google_project.this.number}@gcp-sa-vertex-rag.iam.gserviceaccount.com"
}

# ---------- Cloud Run ----------
resource "google_cloud_run_v2_service" "mcp" {
  count               = var.mcp_image != "" ? 1 : 0
  name                = "techblog-mcp"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false
  template {
    service_account = google_service_account.mcp.email
    scaling {
      min_instance_count = 0
      max_instance_count = 2
    }
    containers {
      image = var.mcp_image
      resources {
        limits   = { cpu = "1", memory = "512Mi" }
        cpu_idle = true
      }
      env {
        name  = "PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "REGION"
        value = var.region
      }
      env {
        name  = "RAG_CORPUS"
        value = var.rag_corpus
      }
      env {
        name  = "RERANK"
        value = var.mcp_rerank ? "1" : "0"
      }
    }
  }
  depends_on = [google_project_service.apis]
}

# MCP 는 인증 필요: 에이전트 서비스 계정만 호출할 수 있다 (allUsers 없음).
resource "google_cloud_run_v2_service_iam_member" "agent_invokes_mcp" {
  count    = var.mcp_image != "" ? 1 : 0
  name     = google_cloud_run_v2_service.mcp[0].name
  location = var.region
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.agent.email}"
}

# ---------- 횟수 제한 저장소 (D-G10) ----------
# Native 모드 (default) DB: 프로젝트당 무료 DB 는 하나뿐이고 무료 사용량(하루 읽기 5만·쓰기 2만)이 이 DB 에 붙는다.
resource "google_firestore_database" "default" {
  name                    = "(default)"
  location_id             = var.region
  type                    = "FIRESTORE_NATIVE"
  delete_protection_state = "DELETE_PROTECTION_DISABLED"
  deletion_policy         = "DELETE" # destroy 때 같이 지운다(횟수 기록뿐)
  depends_on              = [google_project_service.apis]
}

resource "google_project_iam_member" "agent_firestore" {
  project = var.project_id
  role    = "roles/datastore.user"
  member  = "serviceAccount:${google_service_account.agent.email}"
}

resource "google_cloud_run_v2_service" "agent" {
  count               = var.agent_image != "" && var.mcp_image != "" && var.oauth_client_id != "" ? 1 : 0
  name                = "techblog-agent"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false
  template {
    service_account = google_service_account.agent.email
    scaling {
      min_instance_count = 0
      max_instance_count = 2
    }
    containers {
      image = var.agent_image
      resources {
        limits   = { cpu = "1", memory = "1Gi" }
        cpu_idle = true
      }
      env {
        name  = "MCP_URL"
        value = "${google_cloud_run_v2_service.mcp[0].uri}/mcp"
      }
      env {
        name  = "AGENT_MODEL"
        value = var.agent_model
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "TRUE"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.model_location
      }
      env {
        name  = "OAUTH_CLIENT_ID"
        value = var.oauth_client_id
      }
      env {
        name  = "USER_DAILY_LIMIT"
        value = tostring(var.user_daily_limit)
      }
      env {
        name  = "GLOBAL_DAILY_LIMIT"
        value = tostring(var.global_daily_limit)
      }
      env {
        name  = "ALLOWED_EMAILS"
        value = var.allowed_emails
      }
    }
  }
  depends_on = [google_project_service.apis]
}

resource "google_cloud_run_v2_service_iam_member" "agent_public" {
  count    = var.agent_public && length(google_cloud_run_v2_service.agent) > 0 ? 1 : 0
  name     = google_cloud_run_v2_service.agent[0].name
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# ---------- 로그 ----------
# Cloud Run 의 표준 출력은 Cloud Logging 으로 자동 수집된다(서비스 계정 권한 불필요). 보존 기간을 짧게 둔 버킷으로 보낸다.
resource "google_logging_project_bucket_config" "techblog" {
  project        = var.project_id
  location       = "global"
  bucket_id      = "techblog-run"
  retention_days = 30
}

resource "google_logging_project_sink" "run" {
  name                   = "techblog-run"
  destination            = "logging.googleapis.com/${google_logging_project_bucket_config.techblog.id}"
  filter                 = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=~\"^techblog-\""
  unique_writer_identity = true
}

# ---------- 비용 ----------
resource "google_billing_budget" "monthly" {
  count           = var.billing_account != "" ? 1 : 0
  billing_account = var.billing_account
  display_name    = "techblog-rag ${var.project_id}"
  budget_filter {
    projects = ["projects/${data.google_project.this.number}"]
    # 크레딧을 빼지 않은 총사용액으로 본다. 크레딧을 포함하면 크레딧이 다 쓰일 때까지 지출이 0 으로 보여 알림이 늦다.
    credit_types_treatment = "EXCLUDE_ALL_CREDITS"
  }
  amount {
    specified_amount {
      currency_code = var.budget_currency
      units         = tostring(floor(var.budget_amount))
    }
  }
  # 실제 지출(CURRENT_SPEND)과 월말 예측(FORECASTED_SPEND) 둘 다 50·90·100%
  dynamic "threshold_rules" {
    for_each = setproduct([0.5, 0.9, 1.0], ["CURRENT_SPEND", "FORECASTED_SPEND"])
    content {
      threshold_percent = threshold_rules.value[0]
      spend_basis       = threshold_rules.value[1]
    }
  }
  # depends_on 없음: -target 이 API 9개를 함께 끌고 오므로. billingbudgets API 는 make budget 이 gcloud 로 켠다
}
