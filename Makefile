# 실행 순서는 README "실행 순서". 클라우드를 부르는 타깃에는 [클라우드] 표시.
# 설정: cp config.env.example config.env 후 값 채우기.
-include config.env
export PROJECT_ID REGION BUCKET RAG_CORPUS EMBEDDING_MODEL AGENT_MODEL RANKER_MODEL MCP_RERANK BILLING_ACCOUNT \
       CAP_AIPLATFORM_KRW CAP_RUN_KRW \
       PRICE_EMBED_PER_1K_CHARS_USD PRICE_RANK_PER_1K_QUERIES_USD PRICE_VS_STORAGE_GIB_HOUR_USD \
       PRICE_VS_READ_PER_100K_USD PRICE_VS_WRITE_PER_100K_USD USD_KRW \
       PRICE_GEMINI_IN_PER_1M_USD PRICE_GEMINI_OUT_PER_1M_USD OAUTH_CLIENT_ID USER_DAILY_LIMIT GLOBAL_DAILY_LIMIT ALLOWED_EMAILS EVAL_INVOKER_MEMBER
# 비용 큰 단계(caps, rag-import, eval-run, answer-eval): make rag-import YES=--yes (없으면 예상 비용만 출력)
YES    ?=

TF      = terraform -chdir=infra/terraform
TAG    ?= $(shell date +%Y%m%d-%H%M%S)
REG     = $(REGION)-docker.pkg.dev/$(PROJECT_ID)/techblog
# 이미지 하나 빌드: $(call build,<Dockerfile>,<이름>)
build = gcloud builds submit --project $(PROJECT_ID) --region $(REGION) --config scripts/cloudbuild.yaml \
	  --substitutions _DOCKERFILE=$(1),_IMAGE=$(REG)/$(2):$(TAG) .
TFVARS  = -var project_id=$(PROJECT_ID) -var region=$(REGION) -var bucket_name=$(BUCKET) \
          -var billing_account=$(BILLING_ACCOUNT) -var budget_amount=$(BUDGET_AMOUNT) -var budget_currency=$(BUDGET_CURRENCY)

.PHONY: budget caps caps-plan caps-update caps-status setup test prepare tf-init tf-base upload rag-mode rag-create rag-grant rag-import rag-status rag-query \
        web-build images deploy answer-eval eval-run eval-compare local-mcp local-verifier local-agent local-web cleanup cleanup-yes destroy check-env

check-env:
	@test -n "$(PROJECT_ID)" -a "$(PROJECT_ID)" != "your-project-id" || (echo "config.env 의 PROJECT_ID 를 채울 것" && exit 1)

## ---- 로컬 (클라우드 호출 없음) ----
setup:                ## 의존성 설치 (Python 3.12)
	uv sync
web-build:            ## 화면 빌드 (web/frontend -> web/static, Node 필요)
	cd web/frontend && npm ci && npm run build
test: web-build       ## 단위·로컬 통합 테스트
	uv run pytest -q
prepare:              ## ../data -> build/docs/{v1,addon}/<post_id>.txt, mcp_server/posts_meta.json
	uv run python ingest/prepare_docs.py
tf-init:
	$(TF) init
eval-compare:         ## 비교표 (eval/out/runs_ragengine.json 필요)
	uv run python -m eval.compare

## ---- [클라우드] 순서대로 ----
budget: check-env     ## 0) 전체 알림 예산만 (₩13,000, 실제·예측 50/90/100%)
	gcloud services enable billingbudgets.googleapis.com cloudresourcemanager.googleapis.com --project $(PROJECT_ID)
	$(TF) apply $(TFVARS) -target=google_billing_budget.monthly
caps-plan: check-env  ## 0) 지출 상한 예산 2개 내용 보기 (클라우드 호출 없음)
	uv run python scripts/spend_caps.py plan
caps: check-env       ## 0) 지출 상한: aiplatform ₩9,000, run ₩1,500 (tf-base 보다 먼저, $10 크레딧 내 ~$2 버퍼)
	gcloud services enable billingbudgets.googleapis.com cloudresourcemanager.googleapis.com --project $(PROJECT_ID)
	uv run python scripts/spend_caps.py create $(YES)
caps-update: check-env ## 0) 이미 만든 지출 상한 금액을 현재 설정값(₩9,000 / ₩1,500)으로 조정
	uv run python scripts/spend_caps.py update $(YES)
caps-status: check-env
	uv run python scripts/spend_caps.py status
tf-base: check-env    ## 1) API, 버킷, Artifact Registry, 서비스 계정, 예산(billing_account 주면)
	$(TF) apply $(TFVARS)
rag-mode: check-env   ## 2) RAG Engine 을 Serverless 모드로 (코퍼스 만들기 전에 반드시)
	uv run python -m ingest.rag_setup mode
rag-create: check-env ## 3) 코퍼스 생성 -> 출력된 이름을 config.env RAG_CORPUS 에
	uv run python -m ingest.rag_setup create
rag-grant: check-env  ## 4) RAG 서비스 에이전트에 버킷 읽기 권한
	$(TF) apply $(TFVARS) -var grant_rag_service_agent_bucket_read=true
upload: check-env prepare  ## 5) 원문 파일을 버킷으로
	gcloud storage rsync -r build/docs gs://$(BUCKET)/docs --project $(PROJECT_ID)
rag-import: check-env ## 6) 가져오기 (512토큰, 겹침 0, 청크 9만 넘으면 멈춤)
	uv run python -m ingest.rag_setup import $(YES)
rag-status: check-env
	uv run python -m ingest.rag_setup status
rag-query: check-env  ## 예: make rag-query Q="카프카 무중단 전환"
	uv run python -m ingest.rag_setup query "$(Q)"
eval-run: check-env   ## 7) 116문항 검색 (재정렬 끔/켬) -> 그다음 make eval-compare
	uv run python -m eval.run_eval $(YES)
images: check-env prepare  ## 8) Cloud Build 로 이미지 4개 (mcp, verifier, agent, web)
	$(call build,mcp_server/Dockerfile,mcp)
	$(call build,verifier/Dockerfile,verifier)
	$(call build,agent/Dockerfile,agent)
	$(call build,web/Dockerfile,web)
	@echo "make deploy TAG=$(TAG)"
deploy: check-env     ## 9) Firestore + Cloud Run 4개 (make deploy TAG=<images 출력>, OAUTH_CLIENT_ID 필요)
	@test -n "$(OAUTH_CLIENT_ID)" || (echo "config.env 의 OAUTH_CLIENT_ID 를 채울 것 (README 콘솔 수동 단계)" && exit 1)
	$(TF) apply $(TFVARS) -var grant_rag_service_agent_bucket_read=true -var rag_corpus=$(RAG_CORPUS) \
	  -var mcp_image=$(REG)/mcp:$(TAG) -var verifier_image=$(REG)/verifier:$(TAG) \
	  -var agent_image=$(REG)/agent:$(TAG) -var web_image=$(REG)/web:$(TAG) \
	  -var agent_model=$(AGENT_MODEL) -var mcp_rerank=$(if $(MCP_RERANK),$(MCP_RERANK),false) -var oauth_client_id=$(OAUTH_CLIENT_ID) \
	  -var user_daily_limit=$(USER_DAILY_LIMIT) -var global_daily_limit=$(GLOBAL_DAILY_LIMIT) \
	  -var allowed_emails="$(ALLOWED_EMAILS)" -var eval_invoker_member="$(EVAL_INVOKER_MEMBER)"
answer-eval: check-env ## 10) 답변 품질 20문항 (배포된 agent, 초안 vs 검증 후 최종안 비교) -> eval/out/answer_eval.md
	AGENT_URL=$$($(TF) output -json service_urls | python3 -c 'import json,sys;print(json.load(sys.stdin).get("agent",""))') \
	ID_TOKEN=$$(gcloud auth print-identity-token) uv run python -m eval.answer_eval $(YES)

## ---- 로컬에서 클라우드 리소스로 붙여 보기 [클라우드] ----
local-mcp: check-env  ## MCP 서버 (http://127.0.0.1:8080/mcp). 재정렬은 배포와 같이 MCP_RERANK 를 따른다
	RERANK=$(if $(filter true,$(MCP_RERANK)),1,0) uv run python -m mcp_server.server
VERTEX_ENV = GOOGLE_GENAI_USE_VERTEXAI=TRUE GOOGLE_CLOUD_PROJECT=$(PROJECT_ID) GOOGLE_CLOUD_LOCATION=global
local-verifier: check-env ## 근거 검증 에이전트 A2A 서버 (http://127.0.0.1:8090, 카드 /.well-known/agent-card.json)
	cd verifier && $(VERTEX_ENV) uv run python main.py
local-agent: check-env ## 답변 에이전트 ADK API (http://127.0.0.1:8000). local-mcp, local-verifier 필요. 개발 UI 는 ADK_WEB=1
	cd agent && ADK_WEB=$(ADK_WEB) $(VERTEX_ENV) MCP_URL=http://127.0.0.1:8080/mcp VERIFIER_URL=http://127.0.0.1:8090 \
	  uv run python main.py
local-web: check-env web-build  ## 채팅 화면 (http://127.0.0.1:8081, 횟수는 메모리). local-agent 필요
	cd web && QUOTA_BACKEND=memory AGENT_URL=http://127.0.0.1:8000 uv run python web.py

## ---- 정리 [클라우드] ----
cleanup: check-env    ## 지울 코퍼스·컬렉션·인덱스 보여주기만 (dry run)
	uv run python -m ingest.cleanup
cleanup-yes: check-env ## 인덱스 -> 코퍼스 삭제, 남은 컬렉션 확인
	uv run python -m ingest.cleanup --yes
destroy: check-env    ## Cloud Run 4개, Firestore, 버킷(파일 포함), 레지스트리, 서비스 계정 삭제. 코퍼스는 cleanup-yes 로 먼저
	$(TF) destroy $(TFVARS)
