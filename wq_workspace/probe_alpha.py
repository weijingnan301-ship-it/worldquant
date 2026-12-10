#!/usr/bin/env python3
"""Probe a specific alpha on WorldQuant BRAIN to understand why it can't be submitted."""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / ".claude/skills/wq-challenge-gold-week/scripts"))
from wq_common import BrainSession, get_alpha, BASE, alpha_failed_checks

ALPHA_ID = sys.argv[1] if len(sys.argv) > 1 else "gJXP9mz0"

bs = BrainSession()
bs.login()
a = get_alpha(bs, ALPHA_ID)

print("=" * 72)
print(f"Alpha ID: {ALPHA_ID}")
print("=" * 72)
print(f"Status           : {a.get('status')}")
print(f"Grade            : {a.get('grade')}")
print(f"Stage            : {a.get('stage')}")
print(f"Date Created     : {a.get('dateCreated')}")
print(f"Date Submitted   : {a.get('dateSubmitted')}")
print(f"Favorite         : {a.get('favorite')}")
print(f"Hidden           : {a.get('hidden')}")
print()
print("--- Regular (expression / settings) ---")
reg = a.get("regular") or {}
print(f"Expression: {reg.get('code')}")
print(f"Description: {reg.get('description')}")
print()
sets = a.get("settings") or {}
print(f"Settings: region={sets.get('region')}, universe={sets.get('universe')}, "
      f"delay={sets.get('delay')}, decay={sets.get('decay')}, neutralization={sets.get('neutralization')}, "
      f"truncation={sets.get('truncation')}, pasteurization={sets.get('pasteurization')}, "
      f"nanHandling={sets.get('nanHandling')}, language={sets.get('language')}, "
      f"instrumentType={sets.get('instrumentType')}")
print()
print("--- is. metrics ---")
is_m = a.get("is") or {}
for k in ["sharpe","fitness","turnover","returns","drawdown","margin","longCount","shortCount","bookSize"]:
    print(f"  {k}: {is_m.get(k)}")
print()
print("--- is.checks ---")
for c in (is_m.get("checks") or []):
    print(f"  [{c.get('result')}] {c.get('name')} limit={c.get('limit')} value={c.get('value')} message={c.get('message')}")
print()
print("--- top-level checks (if any) ---")
for c in (a.get("checks") or []):
    print(f"  [{c.get('result')}] {c.get('name')} limit={c.get('limit')} value={c.get('value')} message={c.get('message')}")
print()
failed = alpha_failed_checks(a)
print(f"FAILED CHECKS: {failed}")
print()
print("--- full JSON (compact) ---")
print(json.dumps(a, indent=2, ensure_ascii=False)[:4000])
