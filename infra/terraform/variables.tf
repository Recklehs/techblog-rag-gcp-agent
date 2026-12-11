variable "project_id" {
  type        = string
  description = "GCP 프로젝트 ID"
}

variable "region" {
  type        = string
  default     = "us-central1" # RAG Engine Serverless 모드는 us-central1 전용 (D-G01)
  description = "리전"
}

variable "bucket_name" {
  type        = string
  default     = ""
  description = "원문 파일 버킷. 비우면 <project_id>-techblog-rag"
}

variable "mcp_image" {
  type        = string
  default     = ""
  description = "MCP 서버 이미지. 이미지 4개 중 하나라도 비면 Cloud Run 서비스를 만들지 않는다(1차 apply 는 버킷·레지스트리·계정만)"
}

variable "agent_image" {
  type        = string
  default     = ""
  description = "답변 에이전트 이미지"
}

variable "rag_corpus" {
  type        = string
  default     = ""
  description = "projects/<번호>/locations/us-central1/ragCorpora/<id> (rag_setup create 결과)"
}

variable "agent_model" {
  type    = string
  default = "gemini-3.8-flash"
}

variable "mcp_rerank" {
  type        = bool
  default     = false
  description = "MCP 서버에서 Vertex 랭킹 API 재정렬을 켤지 (eval 결과를 보고 정한다)"
}

variable "grant_rag_service_agent_bucket_read" {
  type        = bool
  default     = false
  description = "RAG Engine 서비스 에이전트에 버킷 읽기 권한. 서비스 에이전트는 첫 코퍼스를 만들 때 생기므로 그 뒤 true 로 다시 apply"
}

variable "verifier_image" {
  type        = string
  default     = ""
  description = "근거 검증 에이전트 이미지 (D-G11)"
}

variable "web_image" {
  type        = string
  default     = ""
  description = "화면 서버 이미지 (D-G10)"
}

variable "oauth_client_id" {
  type        = string
  default     = ""
  description = "Google 로그인용 OAuth 웹 클라이언트 ID (콘솔에서 만든다, README 수동 단계). 비우면 Cloud Run 서비스를 만들지 않는다"
}

variable "user_daily_limit" {
  type    = number
  default = 10
}

variable "global_daily_limit" {
  type        = number
  default     = 60
  description = "질문 1회 약 ₩14(보통)~₩24(많을 때) 기준 하루 최대 약 ₩870~₩1,420 (D-G11)"
}

variable "allowed_emails" {
  type        = string
  default     = ""
  description = "쉼표로 구분한 허용 이메일. 비우면 확인된 Google 계정 누구나(횟수 제한 안에서)"
}

variable "billing_account" {
  type        = string
  default     = ""
  description = "결제 계정 ID. 주면 예산 알림을 만든다"
}

variable "budget_amount" {
  type        = number
  default     = 12000
  description = "월 알림 예산 (budget_currency 단위, 정수). 기본: Google Developer Program 월 크레딧($10 ≈ ₩13,436) 안쪽 버퍼"
}

variable "budget_currency" {
  type        = string
  default     = "KRW"
  description = "결제 계정 통화와 같아야 한다(다르면 생성 실패)"
}

variable "model_location" {
  type        = string
  default     = "global"
  description = "Gemini 호출 위치. 최신 모델은 global 엔드포인트에 먼저 나오는 경우가 많다. us-central1 에서 되는지 확인되면 바꿔도 된다"
}

variable "eval_invoker_member" {
  type        = string
  default     = ""
  description = "로컬 평가(answer_eval) 주체에게 비공개 agent·verifier 의 run.invoker 를 줄 때 지정 (예: user:you@gmail.com). 프로젝트 Owner/Editor 면 비워도 됨"
}
