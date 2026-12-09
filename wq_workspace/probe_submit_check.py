#!/usr/bin/env python3
"""Deeper probe: run the actual submission pre-check, poll all related endpoints."""
import sys, time, json
sys.path.insert(0, "/sessions/festive-optimistic-feynman480122/mnt/worldquant/.claude/skills/wq-challenge-gold-week/scripts")
from wq_common import BrainSession, BASE

AID = sys.argv[1] if len(sys.argv) > 1 else "pwxz33Aj"
bs = BrainSession(); bs.login()

# 1) try the pre-submission /check endpoint (if it exists)
print("=" * 72)
print(f"[1] GET /alphas/{AID}/check (pre-submission check)")
print("=" * 72)
r = bs.get(f"{BASE}/alphas/{AID}/check")
print(f"HTTP {r.status_code}")
if r.status_code == 200 and r.text.strip():
    try:
        d = r.json()
        print(json.dumps(d, indent=2, ensure_ascii=False)[:3000])
    except Exception:
        print(r.text[:2000])
else:
    print(f"body: {r.text[:500]}")

# 2) try POST /check to trigger it
print("\n" + "=" * 72)
print(f"[2] POST /alphas/{AID}/check (trigger it)")
print("=" * 72)
r = bs.post(f"{BASE}/alphas/{AID}/check")
print(f"HTTP {r.status_code}")
print(f"headers Location: {r.headers.get('Location')}")
print(f"headers Retry-After: {r.headers.get('Retry-After')}")
print(f"body: {r.text[:600]}")

# if we got a Location, poll it
loc = r.headers.get("Location")
if loc:
    print(f"\n   -> polling {loc}")
    for i in range(15):
        time.sleep(8)
        rr = bs.get(loc)
        if rr.status_code == 200 and rr.text.strip():
            d = rr.json()
            s = d.get("status", "?")
            print(f"   poll {i+1}: status={s}")
            if s not in ("RUNNING", "PENDING", "QUEUED"):
                print(json.dumps(d, indent=2, ensure_ascii=False)[:3000])
                break
        else:
            print(f"   poll {i+1}: HTTP {rr.status_code}")

# 3) Dry-run the submit itself to see the error
print("\n" + "=" * 72)
print(f"[3] POST /alphas/{AID}/submit (actual submit — what does the API say?)")
print("=" * 72)
r = bs.post(f"{BASE}/alphas/{AID}/submit")
print(f"HTTP {r.status_code}")
print(f"body: {r.text[:1500]}")

# 4) Re-read alpha after check attempts — see updated check results
print("\n" + "=" * 72)
print(f"[4] GET /alphas/{AID} — refreshed check status")
print("=" * 72)
r = bs.get(f"{BASE}/alphas/{AID}")
d = r.json()
is_ = d.get("is") or {}
for c in is_.get("checks") or []:
    print(f"  [{c.get('result')}] {c.get('name')} limit={c.get('limit')} value={c.get('value')} msg={c.get('message')}")
print(f"status={d.get('status')}  grade={d.get('grade')}")
