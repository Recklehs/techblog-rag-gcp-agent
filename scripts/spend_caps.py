"""지출 상한(spend cap) 예산 2개 (D-G09). Billing Budget API v1 REST 를 직접 부른다(클라우드 호출).

Terraform google provider 8.12 의 google_billing_budget 에는 spend cap 필드가 없어서(스키마 확인) 스크립트로 만든다.
문서: https://docs.cloud.google.com/billing/docs/how-to/budgets-spend-caps , .../budget-api-spend-cap (2026-12-08 확인)

  상한                          서비스 ID         월 금액 (기본값, $10 크레딧 내 ~$2 버퍼)
  aiplatform.googleapis.com     C7E2-9256-1C43    ₩9,000    (RAG Engine, 임베딩, 랭킹, Gemini; CAP_AIPLATFORM_KRW)
  run.googleapis.com            152E-C115-5142    ₩1,500    (Cloud Run 4개; CAP_RUN_KRW)

동작: 크레딧·할인을 빼지 않은 추정 총비용이 100% 를 넘으면 그 프로젝트의 그 서비스 "새 사용"이 그달 말까지 멈춘다.
  데이터·리소스는 지워지지 않는다. 즉시 멈추지는 않아 조금 넘을 수 있고 넘은 만큼은 청구된다.
  버킷·Artifact Registry·Cloud Build·Logging 같은 다른 서비스는 상한 밖이다(작음, 전체 알림 예산 ₩13,000 이 본다).
API 제약: 프로젝트 1개 + 서비스 1개, 월 단위, 알림 기준 정확히 50·80·100%(CURRENT_SPEND), EXCLUDE_ALL_CREDITS,
  enableProjectLevelRecipients=true, 같은 범위의 예산은 하나만. 프로젝트 전체 알림 예산(Terraform)과는 범위가 달라 겹치지 않는다.
권한: 결제 계정의 billing.budgets.configureSpendCap (결제 계정 관리자). 요청 헤더 x-goog-user-project 의 프로젝트에
  billingbudgets.googleapis.com 이 켜져 있어야 한다(make caps 가 먼저 켠다).

사용법 (환경변수 PROJECT_ID, BILLING_ACCOUNT)
  uv run python scripts/spend_caps.py plan              # 만들 내용만 출력 (기본)
  uv run python scripts/spend_caps.py create --yes      # 없는 것만 만든다 (같은 이름이 있으면 건너뜀)
  uv run python scripts/spend_caps.py update --yes      # 이미 있는 상한 예산의 월 금액을 현재 설정값으로 갱신
  uv run python scripts/spend_caps.py status            # 상태(outputState: CONFIGURED/ENFORCED/...)
  uv run python scripts/spend_caps.py lift NAME --yes   # 이번 달 상한 풀기 (AWAITING_NEXT_PERIOD)
"""
import argparse
import json
import os
import sys

API = "https://billingbudgets.googleapis.com/v1"
CURRENCY = "KRW"


def default_caps() -> list[tuple[str, str, int]]:
    return [
        ("aiplatform", "C7E2-9256-1C43", int(os.environ.get("CAP_AIPLATFORM_KRW", "9000"))),
        ("run", "152E-C115-5142", int(os.environ.get("CAP_RUN_KRW", "1500"))),
    ]


CAPS = default_caps()


def env(name):
    v = os.environ.get(name)
    if not v:
        sys.exit(f"환경변수 {name} 가 비어 있다 (config.env)")
    return v


def display_name(project, suffix):
    return f"cap-{project}-{suffix}"


def cap_body(project: str, suffix: str, service_id: str, amount: int) -> dict:
    return {
        "displayName": display_name(project, suffix),
        "budgetFilter": {
            "projects": [f"projects/{project}"],
            "services": [f"services/{service_id}"],
            "creditTypesTreatment": "EXCLUDE_ALL_CREDITS",
            "calendarPeriod": "MONTH",
        },
        "amount": {"specifiedAmount": {"currencyCode": CURRENCY, "units": str(int(amount)), "nanos": 0}},
        "thresholdRules": [{"thresholdPercent": p, "spendBasis": "CURRENT_SPEND"} for p in (0.5, 0.8, 1.0)],
        "notificationsRule": {"enableProjectLevelRecipients": True},
        "spendCap": {"inputState": "CONFIGURED"},
    }


def session(project):
    import google.auth
    from google.auth.transport.requests import AuthorizedSession
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    s = AuthorizedSession(creds)
    s.headers["x-goog-user-project"] = project
    return s


def list_budgets(s, account):
    out, token = [], None
    while True:
        r = s.get(f"{API}/billingAccounts/{account}/budgets", params={"pageToken": token} if token else None)
        r.raise_for_status()
        d = r.json()
        out += d.get("budgets", [])
        if not (token := d.get("nextPageToken")):
            return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["plan", "create", "update", "status", "lift"])
    ap.add_argument("name", nargs="?", help="lift 할 예산 displayName")
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    project, account = env("PROJECT_ID"), env("BILLING_ACCOUNT")
    bodies = [cap_body(project, *c) for c in default_caps()]

    if a.cmd == "plan":
        print(json.dumps(bodies, ensure_ascii=False, indent=2))
        return
    s = session(project)
    existing = {b.get("displayName"): b for b in list_budgets(s, account)}
    if a.cmd == "status":
        for b in existing.values():
            print(f"{b.get('displayName')}: {b['amount'].get('specifiedAmount', {}).get('units')} "
                  f"{b['amount'].get('specifiedAmount', {}).get('currencyCode', '')} "
                  f"spendCap={b.get('spendCap', {}).get('outputState', '-')}  ({b['name']})")
        return
    if a.cmd == "create":
        todo = [b for b in bodies if b["displayName"] not in existing]
        for b in bodies:
            print(("만들 것: " if b in todo else "이미 있음: ") + f"{b['displayName']} ₩{int(b['amount']['specifiedAmount']['units']):,}")
        if not a.yes:
            sys.exit("확인 후 --yes")
        for b in todo:
            r = s.post(f"{API}/billingAccounts/{account}/budgets", json=b)
            if not r.ok:
                sys.exit(f"{b['displayName']} 실패 {r.status_code}: {r.text[:500]}")
            print(f"만듦: {r.json()['name']} spendCap={r.json().get('spendCap', {}).get('outputState')}")
        return
    if a.cmd == "update":
        updates = []
        for b in bodies:
            cur = existing.get(b["displayName"])
            if not cur:
                print(f"없음(create 먼저): {b['displayName']}")
                continue
            cur_units = str(cur.get("amount", {}).get("specifiedAmount", {}).get("units", ""))
            new_units = b["amount"]["specifiedAmount"]["units"]
            if cur_units == new_units:
                print(f"그대로: {b['displayName']} ₩{int(new_units):,}")
            else:
                updates.append((cur["name"], b["displayName"], cur_units, b["amount"]))
                print(f"바꿀 것: {b['displayName']} ₩{int(cur_units or 0):,} -> ₩{int(new_units):,}")
        if not updates:
            return
        if not a.yes:
            sys.exit("확인 후 --yes")
        for res_name, dname, _, amt in updates:
            r = s.patch(f"{API}/{res_name}", params={"updateMask": "amount,spendCap.inputState"},
                        json={"amount": amt, "spendCap": {"inputState": "CONFIGURED"}})
            if not r.ok:
                sys.exit(f"{dname} 갱신 실패 {r.status_code}: {r.text[:500]}")
            print(f"갱신됨: {dname} -> ₩{int(amt['specifiedAmount']['units']):,}")
        return
    if a.cmd == "lift":
        b = existing.get(a.name) or sys.exit(f"없음: {a.name}")
        print(f"{a.name} 의 이번 달 상한을 푼다(다음 달 1일에 다시 걸린다)")
        if not a.yes:
            sys.exit("확인 후 --yes")
        r = s.patch(f"{API}/{b['name']}", params={"updateMask": "spendCap.inputState"},
                    json={"spendCap": {"inputState": "AWAITING_NEXT_PERIOD"}})
        r.raise_for_status()
        print(r.json().get("spendCap"))


if __name__ == "__main__":
    main()
