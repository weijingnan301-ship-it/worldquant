#!/usr/bin/env python3
"""Deeper probe: GET-only inspection of an alpha's check status.
DISARMED 2026-12-10: this script used to also POST /check and POST /submit
to "preview" errors. On 2026-12-08 that POST /submit line silently triggered
a real submission (pwxz33Aj went ACTIVE without a human confirm). Per the
GET-only rule for all probe/diagnostic scripts, both POSTs are removed for
good — never re-add them. To see what the real submit does, use
submit_daily.py's y/N flow, or ask the user to click the button on the
platform."""
import sys, time, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / ".claude/skills/wq-challenge-gold-week/scripts"))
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

# 2) [REMOVED] previously: POST /alphas/{AID}/check to trigger it, then polled
# the Location header. POST here is a real trigger, not a dry run — removed.
# If you need SELF_CORRELATION etc. actually computed, that's the platform's
# "Check Correlation" button — a human clicks it, not this script.

# 3) [REMOVED] previously: POST /alphas/{AID}/submit "to see the error".
# This IS the real submit endpoint. It is not a preview. Removed for good —
# see submit_daily.py for the only sanctioned, human-confirmed submit path.

# 4) Re-read alpha — current check status (read-only)
print("\n" + "=" * 72)
print(f"[4] GET /alphas/{AID} — current check status")
print("=" * 72)
r = bs.get(f"{BASE}/alphas/{AID}")
d = r.json()
is_ = d.get("is") or {}
for c in is_.get("checks") or []:
    print(f"  [{c.get('result')}] {c.get('name')} limit={c.get('limit')} value={c.get('value')} msg={c.get('message')}")
print(f"status={d.get('status')}  grade={d.get('grade')}")
