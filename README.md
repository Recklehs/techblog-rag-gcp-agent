# techblog-rag on Google Cloud

국내외 기업 기술 블로그 9,384개 글(한국어·영어, techblog-rag 말뭉치 v2)에서 "비슷한 문제를 겪은 사례"를 찾아 주는 에이전트.

```
브라우저 (채팅 화면, Google 로그인 버튼 → Google ID 토큰)
   │ HTTPS + Bearer 토큰
   ▼
Cloud Run: techblog-agent (공개 주소, 앱이 인증 확인)
   ├ 토큰 검증 (google-auth, aud = OAuth 클라이언트 ID)
   ├ 일일 횟수: 사용자 20 / 전체 300 ─▶ Firestore (default) DB
   └ ADK 에이전트 (Gemini 3.8 Flash), 질문 하나 = 세션 하나(메모리)
              │  MCP (streamable HTTP, 서비스 계정 ID 토큰)
              ▼
          Cloud Run: MCP 서버 search_techblog ─▶ Vertex AI RAG Engine (Serverless 모드)
                                                   ├ 코퍼스: text-multilingual-embedding-002, 512토큰/겹침 0
                                                   ├ 벡터: RAG 관리 Vector Search 2.0 (인덱스 없음, KNN 10만 객체 한도)
                                                   └ (선택) Vertex 랭킹 API 재정렬
          GCS: docs/{v1,addon}/<post_id>.txt
```

| 폴더 | 내용 |
|---|---|
| `ingest/` | `prepare_docs.py`(로컬: 글 → 파일), `rag_setup.py`(Serverless 전환, 코퍼스, import), `cleanup.py` |
| `mcp_server/` | MCP 서버(`search_techblog`), 검색·글 단위 묶기(`search.py`), Dockerfile |
| `agent/` | ADK 에이전트(`techblog_agent/agent.py`), 웹 서버(`web.py`: 로그인·횟수·채팅 API), 횟수 저장(`quota.py`), 화면(`static/index.html`), Dockerfile |
| `infra/terraform/` | API, 버킷, Artifact Registry, 서비스 계정 2개(최소 권한), Firestore, Cloud Run 2개, 로그, 예산 알림 |
| `eval/` | 116문항 검색(`run_eval.py`), 기존 기준선과 비교표(`compare.py`), 채점 함수(`metrics.py`) |
| `a2a/` | 나중에 (선택) |
| `docs/decisions.md` | 결정 기록 D-G01~D-G10 |
| `scripts/spend_caps.py` | 지출 상한 예산 2개 (Billing Budget API) |

원문 데이터는 상위 폴더 `../data` 를 읽기만 한다(복사·수정하지 않음).

## 준비

```bash
uv sync                       # Python 3.12, 버전 고정 (pyproject.toml, uv.lock)
make test                     # 로컬 테스트 (클라우드 호출 없음)
cp config.env.example config.env    # PROJECT_ID, BUCKET 채우기
cp infra/terraform/terraform.tfvars.example infra/terraform/terraform.tfvars   # 선택: billing_account
gcloud auth login && gcloud auth application-default login
make tf-init
```

## 실행 순서 (클라우드)

| 순서 | 명령 | 하는 일 |
|---|---|---|
| 0 | `make caps-plan` → `make caps YES=--yes` | **지출 상한**: aiplatform ₩10,000, Cloud Run ₩3,000 (넘으면 그 서비스 사용이 그달 말까지 멈춤) |
| 1 | `make tf-base` | API 켜기, 버킷, 레지스트리, 서비스 계정, 전체 알림 예산 ₩13,000 (실제·예측 50/90/100%) |
| 2 | `make rag-mode` | **RAG Engine 을 Serverless 모드로.** 코퍼스보다 먼저 (기본값 Spanner Basic 은 상시 과금) |
| 3 | `make rag-create` | 코퍼스 생성 → 출력된 이름을 `config.env` 의 `RAG_CORPUS` 에 |
| 4 | `make rag-grant` | RAG 서비스 에이전트에 버킷 읽기 권한 (3 에서 서비스 에이전트가 생긴 뒤) |
| 5 | `make upload` | `build/docs` → `gs://$BUCKET/docs` (약 122MB) |
| 6 | `make rag-import` (예상 비용 확인) → `make rag-import YES=--yes` → `make rag-status` | 512토큰·겹침 0 으로 가져오기. 부분마다 청크 수를 세고 **90,000 을 넘으면 멈춘다**(KNN 한도 10만, D-G08). 파일 9,384개·청크 수·인덱스 없음 확인 |
| 7 | `make eval-run` (예상 비용 확인) → `make eval-run YES=--yes` → `make eval-compare` | 116문항 × 2설정 검색, 기준선과 비교표 `eval/out/compare_v4_4.md` |
| 7.5 | 콘솔 수동 단계 (아래) | OAuth 동의 화면, 웹 클라이언트 ID → `config.env` 의 `OAUTH_CLIENT_ID` |
| 8 | `make images` | Cloud Build 로 이미지 2개 (출력된 TAG 기억) |
| 9 | `make deploy TAG=...` | Firestore, Cloud Run 2개. 그다음 출력된 `agent_url` 을 OAuth 클라이언트의 승인된 JavaScript 출처에 추가 |

로컬에서 클라우드 코퍼스에 붙여 보기: `make local-mcp` 와 `make local-agent` (채팅 화면 http://127.0.0.1:8000, 횟수는 메모리).
ADK 개발 UI 가 필요하면 `make local-agent ADK_DEV=1` (인증 없음, 로컬 전용).

### 콘솔 수동 단계 (Google 로그인)

Terraform 으로 만들 수 없는 부분이다. 프로젝트 `techblog-rag-agent` 에서:

1. **Google 인증 플랫폼 → 브랜딩(OAuth 동의 화면)**: 앱 이름, 지원 이메일. 대상은 **외부**, 범위는 기본(openid, email, profile)만.
   게시 상태가 "테스트"면 등록한 테스트 사용자만 로그인된다. 아무 Google 계정이나 쓰게 하려면 "프로덕션으로 게시"(기본 범위만 쓰면 Google 검증 심사 없음).
2. **클라이언트 → 클라이언트 만들기 → 웹 애플리케이션**:
   - 승인된 JavaScript 출처: `http://127.0.0.1:8000`, `http://localhost:8000` (로컬), 배포 뒤 `https://techblog-agent-....run.app` (`terraform output agent_url`)
   - 승인된 리디렉션 URI 는 비워 둔다(Sign in with Google 버튼은 JavaScript 출처만 본다)
3. 나온 **클라이언트 ID**(`....apps.googleusercontent.com`)를 `config.env` 의 `OAUTH_CLIENT_ID` 에. 클라이언트 보안 비밀은 쓰지 않는다(저장하지 말 것).
4. 배포 뒤 `agent_url` 을 2 의 출처에 추가하고 몇 분 기다린다.

## 비용 주의

- **Vector Search 2.0 인덱스를 만들지 말 것.** 인덱스는 질의가 없어도 존재하는 동안 계속 과금된다. 이 코드는 인덱스를 만들지 않고, `make cleanup` 이 혹시 생긴 인덱스를 찾아 보여 준다.
- RAG Engine Serverless: 관리 무료. 벡터 저장(Vector Search 2.0), 임베딩(import 때 약 10만 청크 1회 + 질문마다), 랭킹 API 는 쓴 만큼. **예전에 Spanner 모드를 켠 적이 있으면 그쪽은 따로 과금**될 수 있다.
- Gemini: 질문마다 1~3회 호출. Cloud Run: 최소 인스턴스 0 (요청 없으면 0원), 최대 2.
- 크레딧은 월 약 ₩13,436 뿐이고 넘으면 카드로 청구된다(유료 계정).
- 지출 상한(`make caps`): aiplatform ₩10,000, Cloud Run ₩3,000. 즉시 멈추지는 않아 조금 넘을 수 있다. 풀기: `uv run python scripts/spend_caps.py lift <이름> --yes`.
- 전체 알림 예산 ₩13,000(Terraform): 알림만, 멈추지 않는다.
- 임베딩 적재·평가 검색은 예상 비용을 먼저 출력하고 `YES=--yes` 없이는 실행하지 않는다. 단가는 2026-12-08 가격 페이지 기준(config.env `PRICE_*`).
- 에이전트 서비스는 공개 주소지만 Google 로그인이 있어야 질문할 수 있고, 사용자당 하루 20회·전체 하루 300회(서울 자정 초기화)로 막는다. 그 위에 지출 상한이 있다.
- Firestore: 질문 1회 = 읽기 2·쓰기 2 (+ 화면 열 때 읽기 1). 무료 사용량 하루 읽기 5만·쓰기 2만, 저장 1GiB (프로젝트당 무료 DB 1개). 전체 300회면 무료 안이다.

## 정리

```bash
make cleanup          # 지울 코퍼스·컬렉션·인덱스 보여주기 (dry run)
make cleanup-yes      # 인덱스 -> 코퍼스 삭제, 남은 컬렉션 확인·삭제
make destroy          # Cloud Run, 버킷(파일 포함), 레지스트리, 서비스 계정
# 예전 Spanner 모드 인스턴스까지: uv run python -m ingest.cleanup --yes --spanner-unprovision
```
API 는 끄지 않는다(`disable_on_destroy=false`). 프로젝트째 지우는 것이 가장 확실하다.

## 평가 읽는 법

`eval/out/compare_v4_4.md` 의 기준선: 자체 dense + Nemotron 리랭커 0.741, + doc2query 0.757 (nDCG@10, qrels v4.4 low).
RAG Engine 이 가져온 글 중 등급이 없는 것은 0점이라 처음 나오는 수치는 **하한**이다(`judged@10` 확인).
`eval/out/grading/batch_*.jsonl` 을 techblog-rag 의 `cross_grade.py` 로 교차 채점해 qrels 를 올린 뒤 다시 비교한다.
