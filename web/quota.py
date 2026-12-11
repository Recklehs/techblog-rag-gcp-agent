"""로그인 사용자별·서비스 전체 일일 질문 횟수 (D-G10).

Firestore (default) DB 에 날짜(서울 기준)마다 문서 두 종류를 둔다:
  usage/<YYYY-MM-DD>_<sub>  사용자별 횟수 (sub = Google 계정 고유 ID)
  usage/<YYYY-MM-DD>_all    전체 횟수
두 문서를 한 트랜잭션에서 읽고 둘 다 한도 안일 때만 1씩 올린다(동시 요청에도 정확).
로컬 개발은 QUOTA_BACKEND=memory (프로세스 메모리, 재시작하면 0).
"""
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Seoul")


@dataclass
class Result:
    ok: bool
    remaining: int          # 이 사용자가 오늘 더 물을 수 있는 횟수
    retry_after: int        # 거절이면 다음 리셋(서울 자정)까지 초
    reason: str = ""        # "user" | "global"


def today(now: datetime | None = None) -> str:
    return (now or datetime.now(TZ)).astimezone(TZ).strftime("%Y-%m-%d")


def seconds_to_reset(now: datetime | None = None) -> int:
    now = (now or datetime.now(TZ)).astimezone(TZ)
    nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((nxt - now).total_seconds()) + 1


def decide(user_n: int, all_n: int, user_limit: int, all_limit: int) -> Result:
    """이미 쓴 횟수로 이번 요청을 받을지 정한다. 받으면 remaining 은 이번 것을 뺀 값."""
    if user_n >= user_limit:
        return Result(False, 0, seconds_to_reset(), "user")
    if all_n >= all_limit:
        return Result(False, user_limit - user_n, seconds_to_reset(), "global")
    return Result(True, user_limit - user_n - 1, 0)


class MemoryQuota:
    def __init__(self, user_limit: int, all_limit: int):
        self.user_limit, self.all_limit = user_limit, all_limit
        self._n: dict[str, int] = {}
        self._lock = threading.Lock()

    def _keys(self, sub):
        d = today()
        return f"{d}_{sub}", f"{d}_all"

    def peek(self, sub: str) -> int:
        return max(0, self.user_limit - self._n.get(self._keys(sub)[0], 0))

    def take(self, sub: str) -> Result:
        u, a = self._keys(sub)
        with self._lock:
            r = decide(self._n.get(u, 0), self._n.get(a, 0), self.user_limit, self.all_limit)
            if r.ok:
                self._n[u] = self._n.get(u, 0) + 1
                self._n[a] = self._n.get(a, 0) + 1
            return r

    def release(self, sub: str) -> None:
        """백엔드 장애(502) 시 방금 차감한 1회를 복구한다."""
        u, a = self._keys(sub)
        with self._lock:
            if self._n.get(u, 0) > 0:
                self._n[u] -= 1
            if self._n.get(a, 0) > 0:
                self._n[a] -= 1


class FirestoreQuota:
    def __init__(self, user_limit: int, all_limit: int, client=None):
        from google.cloud import firestore
        self._firestore = firestore
        self.db = client or firestore.Client(project=os.environ.get("GOOGLE_CLOUD_PROJECT"))
        self.user_limit, self.all_limit = user_limit, all_limit

    def _refs(self, sub):
        d, col = today(), self.db.collection("usage")
        return col.document(f"{d}_{sub}"), col.document(f"{d}_all")

    def peek(self, sub: str) -> int:
        snap = self._refs(sub)[0].get()
        return max(0, self.user_limit - (snap.get("n") if snap.exists else 0))

    def take(self, sub: str) -> Result:
        u_ref, a_ref = self._refs(sub)

        @self._firestore.transactional
        def run(tx):
            u, a = u_ref.get(transaction=tx), a_ref.get(transaction=tx)
            un, an = (u.get("n") if u.exists else 0), (a.get("n") if a.exists else 0)
            r = decide(un, an, self.user_limit, self.all_limit)
            if r.ok:
                tx.set(u_ref, {"n": un + 1})
                tx.set(a_ref, {"n": an + 1})
            return r

        return run(self.db.transaction())

    def release(self, sub: str) -> None:
        """백엔드 장애(502) 시 방금 차감한 1회를 트랜잭션으로 복구한다."""
        u_ref, a_ref = self._refs(sub)

        @self._firestore.transactional
        def run(tx):
            u, a = u_ref.get(transaction=tx), a_ref.get(transaction=tx)
            un, an = (u.get("n") if u.exists else 0), (a.get("n") if a.exists else 0)
            if un > 0:
                tx.set(u_ref, {"n": un - 1})
            if an > 0:
                tx.set(a_ref, {"n": an - 1})

        run(self.db.transaction())


def from_env():
    user_limit = int(os.environ.get("USER_DAILY_LIMIT", "10"))
    all_limit = int(os.environ.get("GLOBAL_DAILY_LIMIT", "60"))
    if os.environ.get("QUOTA_BACKEND", "firestore") == "memory":
        return MemoryQuota(user_limit, all_limit)
    return FirestoreQuota(user_limit, all_limit)
