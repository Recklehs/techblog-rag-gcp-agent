# 의사결정 기록 (gcp-agent)

techblog-rag 의 `docs/decisions.md`(D-001~D-015)와 같은 형식. 번호는 D-G01 부터 쓴다.
문서 확인일은 모두 2026-12-08. Vertex AI 문서는 "Gemini Enterprise Agent Platform" 으로 개편되어 docs.cloud.google.com/gemini-enterprise-agent-platform/... 에 있다.

---

## D-G01. 리전 us-central1, RAG Engine 은 Serverless 모드 (2026-12-08)

**결정**: us-central1. 코퍼스를 만들기 전에 프로젝트의 RAG Engine 배포 모드를 Serverless 로 바꾼다(`make rag-mode`, 스크립트 첫 단계). `rag_setup.py create` 는 Serverless 가 아니면 거부한다.

**이유**
- 모드를 고르지 않으면 Spanner 모드(Basic 등급, Spanner 100 processing units + 백업)가 기본이다. 켜져 있는 동안 계속 과금된다. 데모·평가용으로는 맞지 않는다.
- Serverless 는 관리·오케스트레이션 무료, 벡터 DB 는 RAG 관리 Vector Search 2.0(쓴 만큼)이다. 문서가 "시작하기에 가장 저렴하고 권장"이라고 한다.
- 제약: Preview, us-central1 전용(허용 목록 불필요), CMEK 미지원, RagManagedDb 를 벡터 DB 로 못 쓴다. 모드를 바꿔도 데이터는 옮겨지거나 지워지지 않고 모드별로 따로 있다.

**버린 대안**: Spanner Basic(상시 과금), 직접 만든 pgvector(이미 techblog-rag 에 있음. 이 프로젝트의 목적은 관리형 스택 경험과 같은 평가셋 비교).

**정리**: `make cleanup`(dry run) → `make cleanup-yes`(코퍼스 삭제). Spanner 모드를 쓴 적이 있으면 `ingest/cleanup.py --spanner-unprovision`.
**출처**: deployment-modes, serverless-mode, switching-modes, rag-engine-billing 페이지.

## D-G02. SDK: google-cloud-aiplatform 의 `agentplatform` 모듈 (2026-12-08)

**결정**: `from agentplatform import rag` (GA 기능), 모드 전환만 `from agentplatform.preview import rag` (Serverless 클래스가 preview 에만 있음). google-cloud-aiplatform 2.11.0.
**이유**: `vertexai.rag` 와 `vertexai.preview.rag` 는 import 할 때 deprecated 경고를 낸다("agentplatform client 로 옮길 것"). 같은 패키지 안의 `agentplatform.rag` 는 `vertexai.rag` 와 함수 모양이 같아 문서 예제를 그대로 옮길 수 있다.
**버린 대안**: `agentplatform.Client(...).rag` (새 클라이언트 방식, 문서 예제가 아직 섞여 있어 나중에 옮긴다).

## D-G03. 임베딩: text-multilingual-embedding-002, 청크 256토큰·겹침 0 (2026-12-08, 청크 크기는 D-G08 로 변경됨)

**결정**: `publishers/google/models/text-multilingual-embedding-002`. 청킹은 RAG Engine 고정 크기 256토큰, 겹침 0. → **변경됨: 512토큰·겹침 0 (D-G08)**.
**이유**
- 평가셋 116문항 중 50문항(43%)이 한국어 질문 → 영어 글이다. 다국어 모델이 필요하다.
- RAG Engine 지원 목록(use-embedding-models)은 text-embedding-005(기본, 영어 중심), text-embedding-004, text-multilingual-embedding-002, 그리고 Model Garden 에 직접 배포하는 multilingual-e5 계열이다. **gemini-embedding-001 은 이 목록에 없다**(모델 자체는 GA). 지원이 확인되면 새 코퍼스로 비교한다.
- 256/0 은 techblog-rag 의 확정 청크 설정(D-008, s256o0_nohdr)과 크기를 맞춘 것이다. 단 토크나이저가 다르므로(기준선은 Qwen3) 청크 경계가 같지는 않다.
- 파일 머리에 제목 한 줄을 넣었다(첫 청크에만 들어감). 기준선은 머리말 없음(nohdr)이 더 좋았으므로 결과 해석 때 감안한다.
**주의**: 임베딩 모델은 코퍼스를 만든 뒤 바꿀 수 없다.

## D-G04. 원문은 글 하나당 파일 하나, post_id 는 파일 이름 (2026-12-08)

**결정**: `gs://<bucket>/docs/{v1,addon}/<post_id>.txt` (제목 + 빈 줄 + 본문). 회사·제목·URL 은 MCP 이미지 안의 `posts_meta.json` 에서 찾는다.
**이유**: 검색 결과의 `source_uri` 만으로 post_id 를 되찾아 기존 qrels(글 단위 등급)로 바로 채점할 수 있다. 파일 메타데이터 기능에 기대지 않아도 된다. 부분별 폴더는 import 를 두 번에 나눠 요청당 파일 수 상한(문서에서 확인 못 함) 위험을 줄인다.

## D-G05. 서비스 구성: MCP 서버 + ADK 에이전트, Cloud Run 2개, Terraform (2026-12-08)

**결정**
- `mcp_server`: 공식 mcp SDK 2.3.0 의 `MCPServer`(1.x 의 FastMCP 가 2.x 에서 이름이 바뀜), 도구 `search_techblog(query, top_k)`. streamable HTTP, 상태 없는 JSON 응답(인스턴스가 늘어도 세션 문제 없음).
- `agent`: google-adk 2.16.0, 모델 `gemini-3.8-flash`(2026-12 기준 최신 GA Flash, RAG Engine 지원 목록에 있음; gemini-2.5-flash 는 2026-10-20 퇴역). `McpToolset` + `header_provider` 로 요청마다 ID 토큰을 붙인다.
- 권한: MCP 서비스 계정 = `roles/aiplatform.user`(검색). 에이전트 서비스 계정 = `aiplatform.endpoints.predict` 하나만 담은 사용자 정의 역할 + MCP 서비스의 `run.invoker`. MCP 는 allUsers 없음. 에이전트도 기본은 비공개(`agent_public=false`): ADK API 서버에는 자체 인증이 없어 공개하면 누구나 Gemini 비용을 쓸 수 있다.
- 로그: Cloud Run 표준 출력 → Cloud Logging(자동). `techblog-*` 서비스 로그를 30일 보존 버킷으로 보내는 sink.
- 비용: `billing_account` 를 주면 월 예산 알림(50/90/100%). RunPod 크레딧이 0 이 되어 팟이 꺼진 일(techblog-rag 최종 보고 §5)을 되풀이하지 않으려고.
**버린 대안**: Agent Engine 배포(관리형이지만 Cloud Run 보다 비용·구성이 덜 투명하고 MCP 서버를 따로 둘 곳이 필요), API 키 방식 Gemini 호출(서비스 계정이 더 좁게 관리된다).

## D-G06. 평가: 같은 평가셋·같은 등급·같은 계산 (2026-12-08)

**결정**: 116문항(eval_questions_v4)을 RAG Engine 으로 검색해 상위 50청크를 글 단위로 묶어 상위 10. 설정 두 개: 재정렬 끔(`rag`), Vertex 랭킹 API `semantic-ranker-default@latest` 켬(`rag|rank`). qrels v4.4(low/high)로 nDCG@10, P@5, R@10, MRR@10, bootstrap 95% CI, 기준선 orig|rr 대비 차이 CI. 계산은 pooled_eval.py 를 그대로 옮겼고, 기존 결과(0.7403 / 0.7574, high 0.7464 / 0.7651, 차이 CI 까지)를 재현하는 테스트가 있다.
**편향 주의**: 기준선의 글은 모두 교차 채점이 끝났지만 RAG Engine 이 새로 가져온 글은 등급이 없어 0점이 된다. 그래서 judged@10 을 같이 내고, 미판정 쌍을 기존 채점 묶음 형식(`eval/out/grading/batch_XX.jsonl`)으로 저장한다. techblog-rag 의 `cross_grade.py` 로 Claude·GPT 교차 채점을 한 뒤 qrels v4.5 로 다시 비교해야 공정한 수치가 된다. 그 전에 나온 수치는 "하한"으로만 쓴다.
**순서 가정**: RAG Engine 응답 contexts 를 관련도 순으로 보고 그대로 쓴다. run_eval 이 질문마다 score 단조성을 기록하므로 'mixed' 가 많으면 이 가정을 다시 본다.

## D-G07. A2A 는 나중에 (2026-12-08, D-G11 로 변경: 근거 검증 에이전트를 A2A 로 붙임)

**결정**: `a2a/` 폴더만 둔다. MVP 범위 밖(선택). ADK 의 `get_fast_api_app(a2a=True)` 로 붙일 수 있는지부터 본다.

## D-G08. 청크 512토큰·겹침 0, 청크 9만 개 상한, 인덱스 만들지 않음 (2026-12-08, D-G03 의 청크 크기 변경)

**결정**
- RAG Engine 청크를 **512토큰·겹침 0** 으로 바꾼다(코퍼스 이름 `techblog-v2-s512o0`).
- `make rag-import` 는 시작 전과 부분(v1, addon)마다 끝난 뒤 컬렉션의 데이터 객체 수(`dataObjects:aggregate` COUNT)를 센다. **90,000 을 넘으면 남은 부분을 가져오지 않고 멈춘다**.
- Vector Search 2.0 **인덱스는 만들지 않는다**(코드에 없음).
- `make cleanup` 은 코퍼스마다 컬렉션(`vertex-rag-<id>`)과 인덱스를 확인해 보여 준다. `--yes` 면 인덱스 → 코퍼스 순으로 지운 뒤, 컬렉션이 남았는지 최대 1분 확인하고 남았으면 지운다.

**이유** (use-rag-managed-vertex-ai-vector-search, 2026-12-08 확인)
- Serverless 는 코퍼스마다 Vector Search 2.0 컬렉션을 하나 만들고 인덱스는 만들지 않는다. 인덱스가 없으면 brute-force KNN 인데, **KNN 은 데이터 객체 100,000개까지만 되고 넘으면 인덱스가 생길 때까지 검색이 실패한다**. 청크 하나가 데이터 객체 하나다.
- 인덱스는 **질의가 없어도 존재하는 동안 계속 과금**된다(기본 레플리카 2). 데모·평가용 상시 비용을 피한다.
- 256토큰이면 말뭉치 v2 가 약 10만 청크다(자체 토크나이저 기준 100,407). 한도에 걸린다. 512 는 v1 기준 47,840청크(D-003 표), v2 로 약 5.2만이라 여유가 있다. 토크나이저가 달라 실제 수는 import 후 센 값으로 확인한다.
- 품질 영향(기존 청크 격자 실험, 평가셋 v1 80문항, qrels v3, 리랭커 없음): nDCG@10 low 기준 256/0 머리말 없음 0.796, 512/0 머리말 없음 0.779, 512/0 머리말 있음 0.781. 256 이 약 0.015 높지만 CI 가 겹친다. 이 수치는 `make eval-compare` 표 끝에 참고로 함께 나온다.
- 90,000 은 KNN 한도 100,000 에 대한 여유(추가 수집·재import 대비)다.
- 코퍼스 삭제가 컬렉션·인덱스까지 지우는지는 문서에 없어서 cleanup 이 직접 확인한다.

**버린 대안**: 256 유지 + 인덱스 생성(상시 과금), 256 유지 + 말뭉치 줄이기(평가셋 정답 글이 빠질 수 있음).
**출처**: https://docs.cloud.google.com/gemini-enterprise-agent-platform/build/rag-engine/use-rag-managed-vertex-ai-vector-search

## D-G09. 비용 보호: 지출 상한 2개 + 전체 알림 예산 + 실행 전 예상 비용 확인 (2026-12-08)

**배경**: 프로젝트 `techblog-rag-agent`, 결제 계정은 유료 계정(무료 체험 아님), 통화 KRW. 크레딧은 Google Developer Program 월 크레딧 약 ₩13,436 하나뿐이고 넘으면 카드로 청구된다.

**결정**
1. **지출 상한(spend cap) 예산 2개** (`scripts/spend_caps.py`, `make caps`, tf-base 보다 먼저):
   - `aiplatform.googleapis.com`(서비스 ID C7E2-9256-1C43) 월 ₩10,000: RAG Engine, 임베딩, 랭킹, Gemini
   - `run.googleapis.com`(152E-C115-5142) 월 ₩3,000
   - 크레딧·할인을 빼지 않은 추정 총비용이 100% 를 넘으면 그 서비스의 새 사용이 그달 말까지 멈춘다. 데이터·리소스는 지워지지 않는다. 즉시 멈추지 않으므로 조금 넘을 수 있다. 풀기: `spend_caps.py lift <이름> --yes`.
   - Terraform google provider 8.12 의 `google_billing_budget` 스키마에 spend cap 필드가 없어(로컬 `terraform providers schema` 로 확인) Billing Budget API v1 REST 로 만든다. gcloud 명령은 문서에서 찾지 못했다.
   - API 제약을 따른다: 프로젝트 1개 + 서비스 1개, 월 단위, 알림 기준 정확히 50·80·100%(CURRENT_SPEND), EXCLUDE_ALL_CREDITS, enableProjectLevelRecipients=true, 같은 범위의 예산은 하나만(이미 있으면 건너뜀).
2. **전체 알림 예산** (Terraform, 프로젝트 전체 범위, 서비스 필터 없음): ₩13,000, 실제 지출과 월말 예측 각각 50·90·100%. 상한 예산과 범위가 달라 겹치지 않는다. 크레딧을 빼지 않은 총사용액 기준(EXCLUDE_ALL_CREDITS): 크레딧을 포함하면 크레딧이 다 쓰일 때까지 지출이 0 으로 보여 알림이 늦다. 통화는 결제 계정과 같은 KRW.
3. **실행 전 예상 비용** (`ingest/cost.py`): 임베딩 적재(`rag_setup import`)와 평가 검색(`run_eval`)은 사용량(문자 수, 청크 수, 요청 수)과 항목별 예상 비용(임베딩, 벡터 DB 쓰기·읽기·저장, 랭킹)을 출력하고, `--yes`(make 는 `YES=--yes`)가 없으면 클라우드를 부르지 않고 끝낸다. 지출 상한 생성도 `--yes` 가 필요하다.

**단가** (2026-12-08 가격 페이지 확인, 정가 USD, `ingest/cost.py` 와 config.env `PRICE_*`)
- 임베딩(비-Gemini 텍스트 임베딩, 온라인) $0.000025 / 1,000자, 랭킹 API $1.00 / 1,000회(문서 100개까지 1회)
- Agent Retrieval(옛 Vector Search 2.0) 페이로드 DB: 저장 $0.000410959 / GiB·시간, 읽기 $0.06 / 10만 건, 쓰기·수정·삭제 $0.18 / 10만 건. 검색 1회 읽기 = 객체 100개당 1건 + 반환 문서 1개당 1건. ANN 인덱스 CU $0.065~$2.30/시간은 쓰지 않는다.
- 청크 수는 import 전에는 512토큰 격자 실험 비율(약 1,673자/청크)로 추정한다.

**한계**
- 버킷, Artifact Registry, Cloud Build, Logging 은 상한 밖이다(작음). 전체 알림 예산이 본다.
**출처**: https://docs.cloud.google.com/billing/docs/how-to/budgets-spend-caps , https://docs.cloud.google.com/billing/docs/how-to/budget-api-spend-cap

## D-G10. 채팅 화면 + Google 로그인 + 사용자별 일일 횟수 제한 (2026-12-08, D-G05 의 "에이전트 비공개" 변경)

**결정** (사용자 결정: 화면을 만들고, 로그인 사용자별 횟수 제한으로 접근 제어)
- **화면**: 정적 HTML+JS 한 장(`agent/static/index.html`)을 에이전트 Cloud Run 이 같이 서빙한다. 로그인 버튼, 질문 입력, 답, 근거 글 카드, 남은 횟수. 빌드 도구·별도 호스팅 없음.
- **로그인**: Google Identity Services(Sign in with Google) 버튼이 Google ID 토큰을 주고, 서버가 `google.oauth2.id_token.verify_oauth2_token`(서명, 만료, 발급자, aud=OAuth 웹 클라이언트 ID)으로 확인한다. `email_verified` 필수, `ALLOWED_EMAILS` 가 있으면 그 계정만. Firebase 는 쓰지 않는다(의존성·설정 단계가 늘고, 토큰 검증만 필요하므로).
- **횟수**: Firestore Native (default) DB. `usage/<서울 날짜>_<sub>` 와 `usage/<서울 날짜>_all` 두 문서를 한 트랜잭션에서 읽고 둘 다 한도 안일 때만 올린다. 기본 사용자 10회·전체 60회, Terraform 변수·config 로 조정. 넘으면 429 + `Retry-After`(서울 자정까지). 답이 실패해도 횟수는 쓴 것으로 센다(재시도 남용 방지).
- **경로**: 화면 서버는 `/`, `/api/me`, `/api/chat`, `/healthz` 만 연다.
- **공개**: 화면 서버(web)만 allUsers invoker. 보호는 앱 레벨 인증 + 횟수 + 지출 상한 세 겹. 에이전트·MCP·검증기는 비공개(D-G11).
- (D-G11 에서 변경) 화면 서버는 에이전트와 다른 Cloud Run 서비스(`web/`)로 나눴다.
- **세션**: 질문 하나마다 새 메모리 세션을 만들고 답한 뒤 지운다(한 번 묻고 답하기). 인스턴스가 2개여도 세션이 어긋나지 않는다.

**버린 대안**
- Firebase Authentication: 같은 일을 하지만 Firebase 프로젝트 연결과 SDK 가 더 든다.
- 세션 유지 `VertexAiSessionService`: Agent Engine(Agent Runtime) 자원 이름이 필요하고(ADK 문서), 세션 가격을 공식 페이지에서 확인하지 못했다. 대화 이어가기가 필요해지면 다시 본다.
- Cloud SQL: 인스턴스가 켜져 있는 동안 계속 과금.

**비용** (Firestore 무료 사용량, https://firebase.google.com/docs/firestore/quotas, 2026-12-08 확인)
- 하루 읽기 50,000, 쓰기 20,000, 삭제 20,000, 저장 1GiB, 나가는 전송 월 10GiB. 무료 DB 는 프로젝트당 하나("exactly one free database per project").
- 질문 1회 = 읽기 2·쓰기 2. 하루 60회면 읽기·쓰기 각각 120 + 화면 열기 읽기 → 무료 안.
- 무료를 넘었을 때 단가는 가격 페이지를 읽지 못해 확인하지 못했다.
- Google 로그인(GIS) 자체는 OAuth 클라이언트만 있으면 되고 별도 과금 항목이 없다.

**수동 단계**: OAuth 동의 화면, 웹 클라이언트 ID 발급, 승인된 JavaScript 출처(로컬, Cloud Run URL). README "콘솔 수동 단계".

## D-G11. 근거 검증 에이전트를 A2A 로 분리, 서비스 4개 (2026-12-08)

**결정** (사용자 결정: 근거 검증 에이전트 + A2A. 화면 서버와 에이전트 분리)
- **web**(공개): 화면, Google 로그인 확인, 일일 횟수. 답변 에이전트의 ADK API(`/run`)를 서비스 계정 ID 토큰으로 부른다. 질문마다 새 세션, 끝나면 지운다.
- **agent**(비공개, 순수 ADK): `root_agent = AnswerPipeline`(LLM 없는 사용자 정의 BaseAgent)
  1. `drafter`(LlmAgent, Gemini): MCP `search_techblog` 로 검색해 "한 줄 = 주장 하나 + [회사] 제목(url)" 초안. `after_tool_callback` 이 검색 결과(글·발췌)를 state 에 모은다.
  2. `verifier`(RemoteA2aAgent): 근거 검증 에이전트를 A2A 로 부른다. 세션 기록 대신 `{질문, 문장 목록, 근거 발췌}` JSON 하나만 보낸다(`context_builder`).
  3. 마무리(코드): 검색 결과에 없는 URL 을 단 문장은 코드가 직접 `link_not_in_results` 로 거른다. 검증기가 `insufficient` 라고 한 문장은 뺀다. 결과(문장별 판정, 출처, 적합도)는 마지막 이벤트의 `state_delta["result"]` 로 나간다.
  4. 검증기가 실패하거나 15초를 넘기면 검증 없이 답하고 문장마다 `unverified`(화면 "검증 안 됨").
- **verifier**(비공개): ADK LlmAgent + `output_schema`(문장별 verdict·reason, relevance 0~2)를 `to_a2a()` 로 A2A 서버로 띄운다. 에이전트 카드 `/.well-known/agent-card.json`. 도구 없음, 서비스 계정은 Gemini 호출만. 지시문은 답변 에이전트와 독립("발췌에 적힌 것만 기준, 배경지식으로 보충하지 않음").
- **mcp**(비공개): 그대로. 발췌 길이를 400 → 1,200자로 늘렸다(검증 재료. 512토큰 청크 대부분).
- **답변 평가**(`eval/answer_eval.py`): 116문항 중 시드 20261208 로 20개. 운영 화면과 같은 호출(`web.run_agent`)로 답변 에이전트를 부르고, 같은 검증 에이전트의 판정으로 근거 일치율·근거 없는 문장 비율·링크 오류율·적합도·정답 글 인용률·검증 실패 수를 낸다. 예상 비용 출력 후 `--yes`.

**나눈 근거**
- 생성과 검증의 분리: 답을 쓴 에이전트가 스스로 검증하면 관대해진다. 지시문(나중에는 모델도)을 독립시킨다.
- 소비자가 둘: 운영 경로(답마다 실시간 검증)와 평가 파이프라인(answer_eval)이 같은 검증기를 쓴다.
- 권한: 검증기는 RAG·MCP 권한이 없다. 받은 텍스트만 판정한다.
- web 을 나눈 이유: 에이전트 서비스는 ADK 기본 API 서버 그대로 배포하고(개발 UI 에서 본 것과 같은 동작), 화면·로그인·횟수와 배포 주기·권한을 나눈다.

**ADK A2A 확인** (설치된 google-adk 2.16.0 소스, 2026-12-08)
- `pip install google-adk[a2a]` 가 `a2a-sdk[http-server]>=0.3.4,<2` 를 설치한다(설치된 버전 1.4.0).
- 서버: `google.adk.a2a.utils.agent_to_a2a.to_a2a(agent, host, port, protocol, ...)` → Starlette 앱. 카드는 에이전트 이름·설명으로 자동 생성.
- 클라이언트: `google.adk.agents.remote_a2a_agent.RemoteA2aAgent(name, agent_card=URL, timeout, httpx_client, context_builder)`. 원격 오류는 예외가 아니라 `error_message` 가 있는 이벤트로 온다.
- 로컬 테스트(`tests/test_a2a_pipeline.py`)가 실제 HTTP A2A 로 파이프라인 ↔ 가짜 검증기를 연결해 본다.

**비용** (Gemini 3.8 Flash global, 2026-12-31 까지 입력 $0.75 / 출력 $3.75 per 1M 토큰, 2027-01-01 부터 두 배. https://cloud.google.com/vertex-ai/generative-ai/pricing , 2026-12-08 확인)
- 질문 1회: 보통(검색 1번) 입력 약 9,600·출력 650 토큰 → 약 $0.0100(약 ₩14.5). 많을 때(검색 2번) 입력 17,300·출력 700 → 약 $0.0163(약 ₩24). 토큰은 실제 지시문·도구 응답 길이를 2자 = 1토큰으로 어림(`ingest/cost.py`, `uv run python -m ingest.cost`).
- 한도를 사용자당 10회·전체 60회로 낮췄다: 하루 최대 약 ₩870~₩1,420. 매일 다 써도 aiplatform 지출 상한(₩10,000)까지 약 7~11일(2027년 단가면 Gemini 비용이 두 배라 그 기간이 약 절반).
- 서비스가 4개여도 요청이 없으면 모두 0개로 줄어 상시 비용은 없다.

**확인 못 한 가정**
- 서비스끼리 주소를 `https://techblog-<이름>-<프로젝트 번호>.<리전>.run.app` 규칙으로 넘긴다(Terraform 순환 참조를 피하려고). 이 주소를 ID 토큰 audience 로 받는지는 배포 뒤 확인한다. 안 되면 2단계 apply 로 실제 `uri` 를 넘긴다.
- 검증기의 `output_schema` JSON 이 A2A 를 지나 텍스트로 그대로 오는지는 실제 Gemini 로 확인하지 않았다(가짜 검증기로만). `parse_verdict` 는 코드 블록·앞뒤 문장이 섞여도 JSON 을 찾는다.
- 토큰 수는 어림값이다. 배포 뒤 Cloud Logging/ADK 이벤트의 usage_metadata 로 실제 값을 확인한다.

## D-G12. 배포 전 아키텍처 점검 보완 (2026-12-10)

**결정**
1. **Vertex 랭킹 API & Serverless 벡터 DB 권한/API**: `vectorsearch.googleapis.com`(Serverless Vector Search 2.0 컬렉션 생성 필수)과 `discoveryengine.googleapis.com` 활성화 + `mcp` 서비스 계정에 `roles/discoveryengine.viewer`(`discoveryengine.rankingConfigs.rank`) 추가.
2. **콜드 스타트 완화**: 4개 Cloud Run 모두 `min_instance_count=0` 을 유지하면서 `startup_cpu_boost=true` 및 타임아웃 `120s` 적용, `/api/me` 로그인 시 `agent` 선제 warm-up, `drafter` 실행 중 `verifier` 병렬 warm-up, `VERIFY_TIMEOUT` `15s → 25s` 상향.
3. **Cloud Build 번들링**: `.gitignore` 에 있는 `mcp_server/posts_meta.json` 이 `gcloud builds submit` 에서 빠지지 않도록 `.gcloudignore` 를 별도로 분리(`!mcp_server/posts_meta.json`).
4. **적재 배치·청킹·발췌**: `prepare_docs.py` 가 약 1,000개 단위 10개 배치 폴더(`v1_00..08`, `addon`)로 분할해 폴더 URI 단위로 가져오며 배치마다 9만 청크 한도를 점검. 청크 겹침 `0 → 50토큰`(예상 약 5.8만 청크), MCP 발췌 `1,200 → 1,500자` 확대.
5. **비용·UX·평가 보완**: `drafter` 에 `before_tool_callback` 으로 검색 최대 2회 하드 캡 적용, Spend Cap 합계를 `₩10,500`(Vertex `₩9,000` + Run `₩1,500`, `spend_caps.py update` 추가)으로 낮춰 $10 크레딧 내 $2+ 집계 지연 버퍼 확보, 502 장애 시 일일 쿼터 트랜잭션 복구(`release`), 비로그인 샘플 미리보기(`/api/samples`) 추가, `answer_eval.py` 에 초안 vs 검증 후 최종안 분리 집계 및 블라인드 검수 시트(`answer_eval_audit.jsonl`) 내보내기 추가.
6. **실배포 중 발견·반영한 운영 트러블슈팅 (2026-12-10 실측)**:
   - `512/50` 첫 배치(799편) 시험 적재에서 RAG Engine 토크나이저의 한국어 분할이 Qwen3 대비 약 2배 촘촘해(10,373청크, 전체 예상 ~12.5만 청크) KNN 10만 한도를 초과한다는 점을 10배치 가드로 조기 감지($0.22 시점 차단) → 문자 길이 기준 동등한 **`1024토큰 / 겹침 64토큰`** 으로 재설계해 **9,384편 전량 36,728청크(`failed=0`, 인덱스 없음)** 로 적재 완료.
   - Vector Search 2.0 쓰기 `429 Resource has been exhausted` 대응으로 `qpm=1000 → 300` 하향 + 배치별 최대 3회 자동 재시도·쿨다운 및 `import_result_sink` 용 `roles/storage.objectCreator` 권한 추가.
   - `agentplatform.preview.rag.create_corpus` 의 `EmbeddingModelConfig(publisher_model=...)` 시그니처 보완, `cleanup.py` 컬렉션 삭제 시 `?force=true` 추가, `agent` 의존성 그룹에 `mcp==2.3.0` 보강.
   - 라이브 20문항 평가 중 `gemini-3.8-flash` 다문장 검증의 `TimeoutError` 를 확인해 `VERIFY_TIMEOUT` 을 `25s → 45s`, `AGENT_TIMEOUT` 을 `140s`, Cloud Run `timeout` 을 `150s` 로 상향(상향 후 재실행 3문항 100% 검증 성공).
   - `eval/compare.py` 결과(`rag|rank` nDCG@10 `0.410` > `rag` `0.397`)에 따라 운영 `MCP_RERANK=true` 적용, `eval/answer_eval.py` 실제 검증 완료 결과(`#82`, `#46`)를 `web/static/samples.json` 에 반영.

## D-G13. 답을 사례 형식으로, 검색은 두 언어로 한 번, 재정렬 끔 (2026-12-11, D-G12 의 검색 2회·재정렬 켬 변경)

**결정**
1. **답 형식**: 한 줄 요약 + 글별 사례(상황·한 일·결과, 줄마다 출처). 글마다 발췌를 최대 3부분 넘긴다(`EXCERPT_CHUNKS=3`).
2. **검색 1회, 두 언어**: `search_techblog(query, query_en)` 한 번에 한국어·영어 검색어를 받아 각각 검색하고 순위대로 번갈아 합쳐 5편. 질문당 검색 상한 `MAX_SEARCH_CALLS=1`.
3. **재정렬 끔**: 운영 `MCP_RERANK=false`.

**근거 (같은 질문 3개 실제 실행, 비용은 초안 측정 + 검증 추정, 1 USD = 1,450원)**

| 설정 | 평균 비용 | 사례 수 (Rails / 쿠버네티스 / CI) |
| --- | ---: | --- |
| 5편, 검색 최대 2회 | ₩69 | 3 / 3 / 3 |
| 3편, 검색 최대 2회 | ₩59 | 2 / 2 / 2 |
| 5편, 검색 1회 (한 언어) | ₩52 | 0(찾지 못함) / 2 / 2 |
| 두 언어, 검색 1회, 재정렬 켬 | ₩39 | 1 / 3 / 3 |
| **두 언어, 검색 1회, 재정렬 끔** | **₩48** | 2 / 2 / 3 |

- 비용은 글 수보다 검색 횟수가 좌우한다. 두 번째 검색을 하면 첫 결과를 다시 읽는다.
- 한국어 검색어만으로는 영어 글(전체의 73%)이 상위에 오지 않는다. Rails 질문의 정답 글(GitHub, Shopify)은 영어 검색어에서만 나왔다. 116문항 평가의 교차 언어 nDCG@10 0.205~0.238 과 같은 방향이다.
- 재정렬을 켜면 한국어 검색어에서 질문과 맞는 글(쏘카 CI, 토스 파이프라인)이 5위 밖으로 밀리고 무관한 글이 올라왔다. 끄면 한국어·영어 사례가 함께 나왔다.

**반대 근거와 한계**
- 116문항 평가에서는 재정렬이 평균적으로 조금 나았다(nDCG@10 0.397 → 0.410, D-G12). 이번 판단은 질문 3개를 한 번씩 본 것이다.
- 두 결과를 단순히 번갈아 합친다. 한쪽 언어 결과가 질문과 안 맞아도 자리를 차지한다.
- 질문당 비용은 설계 추정 ₩14.5 보다 높다(약 ₩48). 사례 형식이 발췌를 더 쓰기 때문이다.
