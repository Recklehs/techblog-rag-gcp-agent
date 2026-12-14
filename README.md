# techblog-rag on Google Cloud

국내외 기업 기술 블로그 9,384개 글(한국어·영어, techblog-rag 말뭉치 v2)에서 "비슷한 문제를 겪은 사례"를 찾아 근거 링크와 A2A 문장별 검증 결과까지 돌려주는 멀티 에이전트 서비스.

- **라이브 데모**: https://techblog-web-k57gwnl46q-uc.a.run.app *(로그인 없이 실제 실행 결과 미리보기 지원, Google 로그인 시 하루 10회 직접 질문)*
- **Part 1 (오프라인 RAG 파이프라인 & 평가 기준선)**: [Recklehs/techblog-rag](https://github.com/Recklehs/techblog-rag) — 9,384편 크롤링·청킹·임베딩·리랭킹 파이프라인, Dual LLM-as-a-Judge `qrels v4.4` 평가셋, 자체 호스팅 기준선(`nDCG@10 0.757`). 이 저장소(Part 2)는 동일한 말뭉치와 `qrels v4.4` 평가셋으로 GCP 관리형 멀티 에이전트 서비스를 배포·비교한다.
- **핵심 스택**: GCP Cloud Run 4개(최소 권한 SA 4개), Terraform IaC, Vertex AI RAG Engine(Serverless + Vector Search 2.0), Vertex Ranking API, Google ADK(`McpToolset`, `RemoteA2aAgent`, `to_a2a()`), Firestore

```
브라우저 (채팅 화면, 비로그인 샘플 미리보기 + Google 로그인 → Google ID 토큰)
   │ HTTPS + Bearer 토큰
   ▼
① Cloud Run techblog-web (공개, allUsers)          화면 + 로그인 확인 + 일일 횟수(사용자 10 / 전체 60 ─▶ Firestore, 5xx 시 복구)
   │ ADK API /run (서비스 계정 ID 토큰)
   ▼
② Cloud Run techblog-agent (비공개)                답변 에이전트 = ADK AnswerPipeline
   ├ drafter (LlmAgent, Gemini 3.8 Flash, 검색 질문당 1회 하드 캡)
   │    └─ MCP (streamable HTTP, ID 토큰) ──▶ ③ Cloud Run techblog-mcp (비공개)
   │                                             search_techblog ─▶ Vertex AI RAG Engine (Serverless)
   │                                               ├ text-multilingual-embedding-002, 1024토큰/겹침 64 (36,728청크)
   │                                               ├ RAG 관리 Vector Search 2.0 (인덱스 없음, KNN 10만 객체 한도)
   │                                               └ Vertex 랭킹 API 재정렬 (선택, 운영은 MCP_RERANK=false. D-G13)
   ├ verifier (RemoteA2aAgent) ── A2A JSON-RPC (ID 토큰, 45초, 병렬 warm-up) ──▶ ④ Cloud Run techblog-verifier (비공개)
   │                                                                               근거 검증 에이전트 (ADK LlmAgent, to_a2a, 에이전트 카드)
   └ 마무리(코드): 근거 부족·없는 링크 문장 제거, 검증 실패면 "검증 안 됨"으로 답
GCS: docs/{v1_00..v1_08,addon}/<post_id>.txt (약 1,000개 단위 10개 배치)
```

| 폴더 | 내용 |
|---|---|
| `ingest/` | `prepare_docs.py`(로컬: 글 → 파일), `rag_setup.py`(Serverless 전환, 코퍼스, import), `cleanup.py`, `cost.py`(예상 비용) |
| `web/` | 화면 서버: `web.py`(로그인 확인·횟수·답변 에이전트 호출), `quota.py`(Firestore 일일 횟수), `samples.json`(비로그인 예시), `frontend/`(화면: Vite + React + Tailwind, ObsidianUI 컴포넌트. `make web-build` 로 `static/` 에 빌드), Dockerfile(화면 빌드 포함) |
| `agent/` | 답변 에이전트(순수 ADK): `techblog_agent/agent.py`(검색 → 초안 → A2A 검증 → 정리), `main.py`(ADK API 서버), Dockerfile |
| `verifier/` | 근거 검증 에이전트: `verifier_agent/agent.py`(판정 지시문·출력 형식), `main.py`(A2A 서버), Dockerfile |
| `mcp_server/` | MCP 서버(`search_techblog`), 검색·글 단위 묶기(`search.py`), Dockerfile |
| `infra/terraform/` | API, 버킷, Artifact Registry, 서비스 계정 4개(최소 권한), Firestore, Cloud Run 4개, 로그, 예산 알림 |
| `eval/` | 검색 평가: 116문항(`run_eval.py`)과 기준선 비교(`compare.py`, `metrics.py`). 답변 평가: 20문항(`answer_eval.py`) |
| `docs/decisions.md` | 결정 기록 D-G01~D-G13 |
| `scripts/spend_caps.py` | 지출 상한 예산 2개 (Billing Budget API) |

서비스 간 호출과 권한 (D-G11):

| 서비스 | 서비스 계정 권한 | 호출할 수 있는 주체 |
|---|---|---|
| web | Firestore 읽기·쓰기(`datastore.user`), agent 호출 | 누구나(allUsers). 앱이 Google 로그인·횟수 확인 |
| agent | Gemini 호출만(사용자 정의 역할 `aiplatform.endpoints.predict`), mcp·verifier 호출 | web 서비스 계정만 |
| verifier | Gemini 호출만 | agent 서비스 계정만 (평가 시 선택 `eval_invoker_member`) |
| mcp | RAG 검색(`aiplatform.user`) + Vertex 랭킹(`discoveryengine.viewer`) | agent 서비스 계정만 |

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
| 0 | `make caps-plan` → `make caps YES=--yes` (기존 상한 조정은 `make caps-update YES=--yes`) | **지출 상한**: aiplatform ₩9,000, Cloud Run ₩1,500 ($10 크레딧 내 $2+ 안전 버퍼) |
| 1 | `make tf-base` | API 켜기(`discoveryengine` 포함), 버킷, 레지스트리, 서비스 계정 4개, 전체 알림 예산 ₩12,000 (실제·예측 50/90/100%) |
| 2 | `make rag-mode` | **RAG Engine 을 Serverless 모드로.** 코퍼스보다 먼저 (기본값 Spanner Basic 은 상시 과금) |
| 3 | `make rag-create` | 코퍼스 생성 → 출력된 이름을 `config.env` 의 `RAG_CORPUS` 에 |
| 4 | `make rag-grant` | RAG 서비스 에이전트에 버킷 읽기 권한 (3 에서 서비스 에이전트가 생긴 뒤) |
| 5 | `make upload` | `build/docs/{v1_00..08,addon}` → `gs://$BUCKET/docs` (10개 배치 폴더, 약 122MB) |
| 6 | `make rag-import` (예상 비용 확인) → `make rag-import YES=--yes` → `make rag-status` | 512토큰·겹침 50 으로 10개 배치 적재. 배치마다 청크 수를 세고 **90,000 을 넘으면 멈춘다**(KNN 한도 10만, D-G08). 대기 중 7.5·8 병렬 가능 |
| 7 | `make eval-run` (예상 비용 확인) → `make eval-run YES=--yes` → `make eval-compare` | 116문항 × 2설정 검색, 기준선과 비교표 `eval/out/compare_v4_4.md` (재정렬 우위면 `MCP_RERANK=true`) |
| 7.5 | 콘솔 수동 단계 (아래) | OAuth 동의 화면, 웹 클라이언트 ID → `config.env` 의 `OAUTH_CLIENT_ID` |
| 8 | `make images` | Cloud Build 로 이미지 4개 (`.gcloudignore` 로 `posts_meta.json` 포함 보장, 출력된 TAG 기억) |
| 9 | `make deploy TAG=...` | Firestore, Cloud Run 4개(`startup_cpu_boost` 활성). 그다음 `terraform output web_url` 을 OAuth 클라이언트의 승인된 JavaScript 출처에 추가 |
| 10 | `make answer-eval` (예상 비용 확인) → `make answer-eval YES=--yes` | 답변 품질 20문항: **초안 vs A2A 검증 후 최종 답** 비교표(`eval/out/answer_eval.md`) + 블라인드 검수 시트(`answer_eval_audit.jsonl`) |

로컬에서 클라우드 코퍼스에 붙여 보기 (터미널 4개): `make local-mcp`, `make local-verifier`, `make local-agent`, `make local-web`
→ 채팅 화면 http://127.0.0.1:8081 (횟수는 메모리). ADK 개발 UI 로 이벤트(도구 호출·A2A 호출)를 보려면 `make local-agent ADK_WEB=1` 후 http://127.0.0.1:8000.

### 콘솔 수동 단계 (Google 로그인)

Terraform 으로 만들 수 없는 부분이다. 프로젝트 `<YOUR_PROJECT_ID>` 에서:

1. **Google 인증 플랫폼 → 브랜딩(OAuth 동의 화면)**: 앱 이름, 지원 이메일. 대상은 **외부**, 범위는 기본(openid, email, profile)만.
   게시 상태가 "테스트"면 등록한 테스트 사용자만 로그인된다. 아무 Google 계정이나 쓰게 하려면 "프로덕션으로 게시"(기본 범위만 쓰면 Google 검증 심사 없음).
2. **클라이언트 → 클라이언트 만들기 → 웹 애플리케이션**:
   - 승인된 JavaScript 출처: `http://127.0.0.1:8081`, `http://localhost:8081` (로컬), 배포 뒤 `https://techblog-web-....run.app` (`terraform output web_url`)
   - 승인된 리디렉션 URI 는 비워 둔다(Sign in with Google 버튼은 JavaScript 출처만 본다)
3. 나온 **클라이언트 ID**(`....apps.googleusercontent.com`)를 `config.env` 의 `OAUTH_CLIENT_ID` 에. 클라이언트 보안 비밀은 쓰지 않는다(저장하지 말 것).
4. 배포 뒤 `web_url` 을 2 의 출처에 추가하고 몇 분 기다린다.

## 비용 주의

- **Vector Search 2.0 인덱스를 만들지 말 것.** 인덱스는 질의가 없어도 존재하는 동안 계속 과금된다. 이 코드는 인덱스를 만들지 않고, `make cleanup` 이 혹시 생긴 인덱스를 찾아 보여 준다.
- RAG Engine Serverless: 관리 무료. 벡터 저장(Vector Search 2.0), 임베딩(import 때 약 10만 청크 1회 + 질문마다), 랭킹 API 는 쓴 만큼. **예전에 Spanner 모드를 켠 적이 있으면 그쪽은 따로 과금**될 수 있다.
- Gemini: 질문마다 3회 호출(초안 2 + 검증 1). Cloud Run 4개 모두 최소 인스턴스 0 (요청 없으면 0원), 최대 2.
- 크레딧은 월 약 ₩13,436 뿐이고 넘으면 카드로 청구된다(유료 계정).
- 지출 상한(`make caps`, 조정은 `make caps-update`): aiplatform ₩9,000, Cloud Run ₩1,500 ($10 크레딧 내 $2+ 버퍼). 즉시 멈추지는 않아 조금 넘을 수 있다. 풀기: `uv run python scripts/spend_caps.py lift <이름> --yes`.
- 전체 알림 예산 ₩12,000(Terraform): 알림만, 멈추지 않는다.
- 임베딩 적재·평가 검색은 예상 비용을 먼저 출력하고 `YES=--yes` 없이는 실행하지 않는다. 단가는 2026-12-08 가격 페이지 기준(config.env `PRICE_*`).
- 화면 서버(web)만 공개 주소고, Google 로그인이 있어야 질문할 수 있고, 사용자당 하루 10회·전체 하루 60회(서울 자정 초기화)로 막는다. 그 위에 지출 상한이 있다.
- Firestore: 질문 1회 = 읽기 2·쓰기 2 (+ 화면 열 때 읽기 1). 무료 사용량 하루 읽기 5만·쓰기 2만, 저장 1GiB (프로젝트당 무료 DB 1개). 전체 60회면 무료 안이다.

## 정리

```bash
make cleanup          # 지울 코퍼스·컬렉션·인덱스 보여주기 (dry run)
make cleanup-yes      # 인덱스 -> 코퍼스 삭제, 남은 컬렉션 확인·삭제
make destroy          # Cloud Run, 버킷(파일 포함), 레지스트리, 서비스 계정
# 예전 Spanner 모드 인스턴스까지: uv run python -m ingest.cleanup --yes --spanner-unprovision
```
API 는 끄지 않는다(`disable_on_destroy=false`). 프로젝트째 지우는 것이 가장 확실하다.

## 실측 평가 결과 (2026-12-10, 9,384편 / 36,728청크 적재 후)

### 1) 검색 품질 비교 (116문항, qrels v4.4)

| 설정 | nDCG@10 (low) | nDCG@10 (high) | 한→한 (`ko_ko`) | 교차 언어 (`cross_lang`) | `judged@10` |
| --- | ---: | ---: | ---: | ---: | ---: |
| 자체: `orig\|rr` (Qwen3-Embedding-8B + Nemotron) | 0.740 | 0.746 | 0.774 | 0.722 | 1.00 |
| 자체: `d2q_w0.5\|rr` (+ doc2query) | 0.757 | 0.765 | 0.783 | 0.744 | 1.00 |
| RAG Engine (`rag`, 재정렬 없음) | 0.397 | 0.416 | 0.545 | 0.205 | 0.71 |
| **RAG Engine + 랭킹 API (`rag\|rank`)** | **0.410** | **0.422** | **0.569** | **0.238** | 0.70 |

- Vertex 랭킹 API 적용 시 `ko_ko`(+0.024)·`cross_lang`(+0.033) 모두 상승해 운영 MCP 서버에 `MCP_RERANK=true`를 적용했다. → 2026-12-11 사례 답변 형식으로 실제 질문 3개를 비교한 뒤 `MCP_RERANK=false`로 바꿨다(D-G13).
- 자체 파이프라인 대비 격차의 주원인은 전체 질문의 43%인 **교차 언어(`cross_lang`)에서 768차원 `text-multilingual-embedding-002`의 성능 저하**와 RAG Engine 신규 검색 결과의 미채점 0점 처리(`judged@10=0.70`, 미판정 583쌍은 `eval/out/grading/batch_*.jsonl`로 내보냄)다.

### 2) 답변 품질 및 A2A 검증 효과 (20문항 라이브 E2E, 시드 20261208)

| 지표 | 값 | 비고 |
| --- | ---: | --- |
| 초안 근거 일치율 → **최종 근거 일치율(검증 후)** | `0.975` → **`1.000`** | A2A 검증으로 근거 부족 문장 제거 후 100% 근거 일치 |
| 초안 근거 없는 문장 → **최종 오류 잔존율(검증 후)** | `0.031` → **`0.000`** | 발췌 본문에 없는 주장(2.5%) 자동 필터링 |
| 링크 오류율 | **`0.000`** | 검색 결과 외 허위 URL 인용 0건 |
| 정답 글 인용률 (`gold_cited`) | **`0.950`** | 20문항 중 19문항에서 시드 정답 글 인용 |
| 질문 적합도 (`0~2`) | **`2.0`** | 만점 |
| 검증 실패 | `4` *(25초 구간)* | `VERIFY_TIMEOUT=45s` 상향 후 재실행 3문항 100% 성공 |

- 순환 채점 점검용 블라인드 시트(`eval/out/answer_eval_audit.jsonl`, 99문장)를 함께 생성한다.

### 3) 실배포 트러블슈팅 요약 (`docs/decisions.md` D-G12)

1. **토크나이저 차이 조기 탐지 (`512/50` → `1024/64`)**: 10배치 가드로 첫 배치(799편)에서 10,373청크(전체 예상 12.5만 청크 > KNN 10만 한도)를 조기 감지해 문자 길이 기준 동등한 `1024/64`로 재설계, **36,728청크**로 안전 적재.
2. **Vector Search 2.0 쓰기 `429` 쿼터 대응**: `qpm=1000`에서 발생한 쓰기 `429`를 `qpm=300` + 배치별 자동 재시도·쿨다운으로 해결해 **9,384편 `failed=0`** 달성.
3. **최소 권한 IAM·API 실측 보완**: `vectorsearch.googleapis.com`, `discoveryengine.googleapis.com` + `roles/discoveryengine.viewer`, RAG 결과 로그용 `roles/storage.objectCreator`, `agentplatform.preview.rag`의 `EmbeddingModelConfig` 시그니처 보완.
4. **컨테이너 패키징·타임아웃 튜닝**: `.gcloudignore` 분리로 `posts_meta.json` Cloud Build 누락 차단, `agent` 이미지에 `mcp==2.3.0` 의존성 보강, 실측 로그 기반 `VERIFY_TIMEOUT=45s`·Cloud Run `timeout=150s` 적용.
