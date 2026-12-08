import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 앞에 넣을수록 먼저 잡힌다. main 은 agent/main.py 가 잡혀야 한다.
for d in ("verifier", "web", "agent"):    # verifier_agent / web, quota / techblog_agent, main
    sys.path.insert(0, str(ROOT / d))
