#!/usr/bin/env python3
"""Submit kicked off (HTTP 201) — poll the alpha until the SELF_CORRELATION / status resolves."""
import sys, time, json
sys.path.insert(0, "/sessions/festive-optimistic-feynman480122/mnt/worldquant/.claude/skills/wq-challenge-gold-week/scripts")
from wq_common import BrainSession, BASE

AID = "pwxz33Aj"
bs = BrainSession(); bs.login()

print(f"Poll {AID} every 8s (max 40 polls = ~5 min) until status != UNSUBMITTED OR SELF_CORRELATION resolves\n")
for i in range(40):
    r = bs.get(f"{BASE}/alphas/{AID}")
    d = r.json()
    status = d.get("status")
    sc = None
    for c in (d.get("is") or {}).get("checks") or []:
        if c.get("name") == "SELF_CORRELATION":
            sc = (c.get("result"), c.get("value"), c.get("limit"), c.get("message"))
    print(f"  poll {i+1:2d}: status={status}  SELF_CORRELATION={sc}")
    if status != "UNSUBMITTED" or (sc and sc[0] not in ("PENDING", None)):
        print()
        print("=" * 72)
        print("Resolved — final checks:")
        for c in (d.get("is") or {}).get("checks") or []:
            print(f"  [{c.get('result')}] {c.get('name'):30s} limit={c.get('limit')} value={c.get('value')} msg={c.get('message')}")
        print(f"\nstatus={status}  grade={d.get('grade')}")
        if d.get("checks"):
            print("Top-level checks:")
            for c in d["checks"]:
                print(f"  [{c.get('result')}] {c.get('name')} msg={c.get('message')}")
        break
    time.sleep(8)
else:
    print("\n[timeout] 5 min 内未解决。")
