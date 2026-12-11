# techblog-rag on GCP (D-G05, D-G11). 두 번에 나눠 apply 한다:
#   1차: 이미지 변수 없이 -> API, 버킷, Artifact Registry, 서비스 계정 4개, 권한, Firestore
#   2차: 이미지를 올린 뒤 이미지 4개, oauth_client_id, rag_corpus 를 주고 -> Cloud Run 서비스 4개
data "google_project" "this" {}

locals {
  bucket = var.bucket_name != "" ? var.bucket_name : "${var.project_id}-techblog-rag"
  services = toset([
    "aiplatform.googleapis.com",      # RAG Engine, Gemini
    "vectorsearch.googleapis.com",    # RAG Engine Serverless 벡터 DB (Agent Retrieval / Vector Search 2.0)
    "discoveryengine.googleapis.com", # Vertex 랭킹 API (RankService, discoveryengine.rankingConfigs.rank)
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

# ---------- 서비스 계정 (최소 권한, D-G11) ----------
# web(공개) -> agent(비공개) -> mcp(비공개), agent -> verifier(비공개, A2A)
resource "google_service_account" "mcp" {
  account_id   = "techblog-mcp"
  display_name = "techblog MCP server (RAG Engine 검색)"
  depends_on   = [google_project_service.apis]
}

resource "google_service_account" "agent" {
  account_id   = "techblog-agent"
  display_name = "techblog 답변 에이전트 (Gemini + MCP·verifier 호출)"
  depends_on   = [google_project_service.apis]
}

resource "google_service_account" "verifier" {
  account_id   = "techblog-verifier"
  display_name = "techblog 근거 검증 에이전트 (Gemini 만)"
  depends_on   = [google_project_service.apis]
}

resource "google_service_account" "web" {
  account_id   = "techblog-web"
  display_name = "techblog 화면 서버 (Firestore 횟수 + agent 호출)"
  depends_on   = [google_project_service.apis]
}

# MCP: RAG Engine 검색(retrieveContexts)은 aiplatform.user, Vertex 랭킹 API(RankService)는 discoveryengine.viewer 필요.
resource "google_project_iam_member" "mcp_aiplatform" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.mcp.email}"
}

resource "google_project_iam_member" "mcp_discoveryengine" {
  project = var.project_id
  role    = "roles/discoveryengine.viewer"
  member  = "serviceAccount:${google_service_account.mcp.email}"
}

# 두 에이전트: Gemini 호출만. aiplatform.user 는 코퍼스 수정·삭제까지 되므로 predict 하나만 담은 사용자 정의 역할을 쓴다.
resource "google_project_iam_custom_role" "model_invoker" {
  role_id     = "techblogModelInvoker"
  title       = "techblog Gemini invoker"
  description = "Vertex AI 모델 호출(generateContent)만"
  permissions = ["aiplatform.endpoints.predict"]
  depends_on  = [google_project_service.apis]
}

resource "google_project_iam_member" "model_invoker" {
  for_each = { agent = google_service_account.agent.email, verifier = google_service_account.verifier.email }
  project  = var.project_id
  role     = google_project_iam_custom_role.model_invoker.id
  member   = "serviceAccount:${each.value}"
}

# web: 일일 횟수 문서 읽기·쓰기 (D-G10)
resource "google_project_iam_member" "web_firestore" {
  project = var.project_id
  role    = "roles/datastore.user"
  member  = "serviceAccount:${google_service_account.web.email}"
}

# RAG Engine 이 import 때 버킷을 읽고(objectViewer) import_result_sink 결과 로그를 쓴다(objectCreator).
resource "google_storage_bucket_iam_member" "rag_reads_bucket" {
  count  = var.grant_rag_service_agent_bucket_read ? 1 : 0
  bucket = google_storage_bucket.docs.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:service-${data.google_project.this.number}@gcp-sa-vertex-rag.iam.gserviceaccount.com"
}

resource "google_storage_bucket_iam_member" "rag_writes_results" {
  count  = var.grant_rag_service_agent_bucket_read ? 1 : 0
  bucket = google_storage_bucket.docs.name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:service-${data.google_project.this.number}@gcp-sa-vertex-rag.iam.gserviceaccount.com"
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

# ---------- Cloud Run 4개 (D-G11) ----------
# 이미지 4개와 OAuth 클라이언트 ID 가 모두 있을 때만 만든다(2차 apply).
locals {
  run_ready = alltrue([for v in [var.mcp_image, var.agent_image, var.verifier_image, var.web_image, var.oauth_client_id] : v != ""])
  # Cloud Run 주소 규칙(https://<서비스>-<프로젝트 번호>.<리전>.run.app): 서비스끼리 서로의 주소를 순환 없이 넘긴다
  run_url = { for n in ["mcp", "agent", "verifier", "web"] : n => "https://techblog-${n}-${data.google_project.this.number}.${var.region}.run.app" }
  run_services = {
    mcp = {
      image = var.mcp_image, sa = google_service_account.mcp.email, memory = "512Mi", max = 2
      env   = { PROJECT_ID = var.project_id, REGION = var.region, RAG_CORPUS = var.rag_corpus, RERANK = var.mcp_rerank ? "1" : "0" }
    }
    verifier = {
      image = var.verifier_image, sa = google_service_account.verifier.email, memory = "512Mi", max = 2
      env = { PUBLIC_URL = local.run_url.verifier, AGENT_MODEL = var.agent_model, GOOGLE_GENAI_USE_VERTEXAI = "TRUE",
      GOOGLE_CLOUD_PROJECT = var.project_id, GOOGLE_CLOUD_LOCATION = var.model_location }
    }
    agent = {
      image = var.agent_image, sa = google_service_account.agent.email, memory = "1Gi", max = 2
      env = { MCP_URL = "${local.run_url.mcp}/mcp", VERIFIER_URL = local.run_url.verifier, VERIFY_TIMEOUT = "45",
        AGENT_MODEL = var.agent_model, GOOGLE_GENAI_USE_VERTEXAI = "TRUE", GOOGLE_CLOUD_PROJECT = var.project_id,
      GOOGLE_CLOUD_LOCATION = var.model_location }
    }
    web = {
      image = var.web_image, sa = google_service_account.web.email, memory = "512Mi", max = 2
      env = { AGENT_URL = local.run_url.agent, OAUTH_CLIENT_ID = var.oauth_client_id, GOOGLE_CLOUD_PROJECT = var.project_id,
        USER_DAILY_LIMIT = tostring(var.user_daily_limit), GLOBAL_DAILY_LIMIT = tostring(var.global_daily_limit),
      ALLOWED_EMAILS = var.allowed_emails }
    }
  }
}

resource "google_cloud_run_v2_service" "svc" {
  for_each            = local.run_ready ? local.run_services : {}
  name                = "techblog-${each.key}"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL" # 접근은 IAM(run.invoker)으로 막는다. web 만 allUsers
  deletion_protection = false
  template {
    service_account = each.value.sa
    timeout         = "150s"
    scaling {
      min_instance_count = 0
      max_instance_count = each.value.max
    }
    containers {
      image = each.value.image
      resources {
        limits            = { cpu = "1", memory = each.value.memory }
        cpu_idle          = true
        startup_cpu_boost = true # 콜드 스타트 기동 가속(기동 구간만 2 vCPU, 유휴 시 0원으로 축소)
      }
      dynamic "env" {
        for_each = each.value.env
        content {
          name  = env.key
          value = env.value
        }
      }
    }
  }
  depends_on = [google_project_service.apis, google_firestore_database.default]
}

# 서비스 간 호출 권한: 호출하는 쪽 서비스 계정 -> 받는 쪽 서비스의 run.invoker
locals {
  base_invokers = {
    agent_to_mcp      = { svc = "mcp", member = "serviceAccount:${google_service_account.agent.email}" }
    agent_to_verifier = { svc = "verifier", member = "serviceAccount:${google_service_account.agent.email}" }
    web_to_agent      = { svc = "agent", member = "serviceAccount:${google_service_account.web.email}" }
    public_web        = { svc = "web", member = "allUsers" } # 앱이 Google 로그인·일일 횟수를 직접 확인한다(D-G10)
  }
  eval_invokers = var.eval_invoker_member != "" ? {
    eval_to_agent    = { svc = "agent", member = var.eval_invoker_member }
    eval_to_verifier = { svc = "verifier", member = var.eval_invoker_member }
  } : {}
  invokers = merge(local.base_invokers, local.eval_invokers)
}

resource "google_cloud_run_v2_service_iam_member" "invoker" {
  for_each = local.run_ready ? local.invokers : {}
  name     = google_cloud_run_v2_service.svc[each.value.svc].name
  location = var.region
  role     = "roles/run.invoker"
  member   = each.value.member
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
