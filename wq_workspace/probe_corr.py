#!/usr/bin/env python3
"""Compute max |corr| between gJXP9mz0 and all ACTIVE alphas on the account."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / ".claude/skills/wq-challenge-gold-week/scripts"))
from wq_common import BrainSession, BASE, paginate, get_daily_returns, pearson

TARGET = "gJXP9mz0"

bs = BrainSession()
bs.login()

print("[1] 拉 ACTIVE alpha 列表 …")
actives = paginate(bs, f"{BASE}/users/self/alphas", params={"status": "ACTIVE"})
print(f"    ACTIVE 共 {len(actives)} 个")
for a in actives:
    print(f"      - {a.get('id')}  Sharpe={(a.get('is') or {}).get('sharpe')}  "
          f"{((a.get('regular') or {}).get('code') or '')[:80]}")

print(f"\n[2] 拉 {TARGET} 的日收益 …")
tgt_rets = get_daily_returns(bs, TARGET)
if not tgt_rets:
    print("    拉不到 PnL,无法计算"); sys.exit(1)
print(f"    {len(tgt_rets)} 天")

print("\n[3] 逐个计算相关 …")
best = (0.0, None)
for a in actives:
    aid = a["id"]
    rets = get_daily_returns(bs, aid)
    if not rets: continue
    c = pearson(tgt_rets, rets)
    if c is None: continue
    tag = ""
    if abs(c) >= 0.70: tag = "  ⚠️ ≥ 0.70 (会挂自相关)"
    if abs(c) >= 0.90: tag = "  🚫 ≥ 0.90 (必挂)"
    print(f"    {aid}: corr = {c:+.4f}{tag}")
    if abs(c) > abs(best[0]):
        best = (c, aid)

print(f"\n[4] 结论:对 ACTIVE 集合 max|corr| = {abs(best[0]):.4f}  (vs {best[1]})")
if abs(best[0]) >= 0.70:
    print(f"    → SELF_CORRELATION 一旦计算完成,大概率 FAIL(平台硬门槛 0.70)")
elif abs(best[0]) >= 0.50:
    print(f"    → 相关偏高但 < 0.70,可能通过。")
else:
    print(f"    → 相关很低,SELF_CORRELATION 应该会 PASS。")
