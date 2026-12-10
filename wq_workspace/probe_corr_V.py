#!/usr/bin/env python3
"""只读 GET:计算 V3/V4/V5/V6 四个新候选对 ACTIVE 集合的最大相关,以及彼此之间的相关。
不含任何 POST /submit 或 /check。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / ".claude/skills/wq-challenge-gold-week/scripts"))
from wq_common import BrainSession, BASE, paginate, get_daily_returns, pearson

TARGETS = {
    "V3_ep_to_oi_cap": "58rkmbW5",
    "V4_ep_to_ebitda_ev": "zqgRx5ER",
    "V5_weight_0.30": "LLEdvgKn",
    "V6_weight_0.70": "E5Nej65G",
}

bs = BrainSession()
bs.login()

print("[1] 拉 ACTIVE alpha 列表 …")
actives = paginate(bs, f"{BASE}/users/self/alphas", params={"status": "ACTIVE"})
print(f"    ACTIVE 共 {len(actives)} 个:")
for a in actives:
    print(f"      - {a.get('id')}  Sharpe={(a.get('is') or {}).get('sharpe')}  "
          f"{((a.get('regular') or {}).get('code') or '')[:90]}")

print("\n[2] 拉四个新候选的日收益 …")
tgt_rets = {}
for name, aid in TARGETS.items():
    rets = get_daily_returns(bs, aid)
    tgt_rets[name] = rets
    print(f"    {name} ({aid}): {len(rets) if rets else 0} 天")

print("\n[3] 对 ACTIVE 集合逐个算相关 …")
summary = {}
for name, aid in TARGETS.items():
    rets = tgt_rets[name]
    if not rets:
        print(f"  {name}: 拉不到 PnL,跳过"); continue
    best = (0.0, None)
    for a in actives:
        aaid = a["id"]
        arets = get_daily_returns(bs, aaid)
        if not arets: continue
        c = pearson(rets, arets)
        if c is None: continue
        tag = ""
        if abs(c) >= 0.70: tag = "  ⚠️ ≥0.70 会挂自相关"
        elif abs(c) >= 0.50: tag = "  (偏高)"
        print(f"    [{name}] vs {aaid}: corr={c:+.4f}{tag}")
        if abs(c) > abs(best[0]):
            best = (c, aaid)
    summary[name] = best
    print(f"  → {name} 对 ACTIVE max|corr|={abs(best[0]):.4f} (vs {best[1]})")

print("\n[4] 四个新候选彼此之间的相关(同骨架变种,猜测会很高)…")
names = list(TARGETS.keys())
for i in range(len(names)):
    for j in range(i+1, len(names)):
        n1, n2 = names[i], names[j]
        r1, r2 = tgt_rets.get(n1), tgt_rets.get(n2)
        if not r1 or not r2: continue
        c = pearson(r1, r2)
        if c is None: continue
        tag = "  ⚠️ ≥0.70" if abs(c) >= 0.70 else ""
        print(f"    {n1} vs {n2}: corr={c:+.4f}{tag}")

print("\n[5] 结论")
for name, (c, aid) in summary.items():
    verdict = "大概率 FAIL" if abs(c) >= 0.70 else ("可能通过但偏高" if abs(c) >= 0.50 else "应该 PASS")
    print(f"    {name}: vs ACTIVE max|corr|={abs(c):.4f} (vs {aid}) → SELF_CORRELATION {verdict}")
