#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Day 3 M 系列 —— 期权主导 × 基本面补 Sharpe 的混合/门控扫描

L 系列结论:
  • 纯期权 cross-sectional alpha 在 USA/TOP3000 天花板 Sharpe ≈ 1
  • L7 (pcr 70% + ebitda 30%) Sharpe 0.97 / corr 0.57 —— 方向对,差 Sharpe
  • 要同时满足 "含期权字段" + "Sharpe ≥ 1.25" + "对 leExgkr2 & pwxz33Aj 都 corr < 0.70",
    只能加大基本面权重,但不能太大(否则 corr 回去)

本批:
  • M1-M3 权重搜索:pcr + opinc_cap,期权权重 60/70/80%
  • M4-M5 真门控:用 IV 或 PCR 做窄门,让门后基本面只在部分日子生效
  • M6-M7 乘法扰动:基本面 × 期权 rank 修饰 (Day 2 J1 思路,未跑完)
  • M8 期权-调整 yield:ebitda / (cap × iv)
"""
import sys, time
from pathlib import Path

sys.path.insert(0, '/sessions/festive-optimistic-feynman480122/mnt/worldquant/.claude/skills/wq-challenge-gold-week/scripts')
from wq_common import (BrainSession, BASE, POLL_INTERVAL, get_alpha, append_jsonl,
                       mark_tried, load_tried, get_daily_returns, pearson)

EXPERIMENTS = [
    # A. 混合权重搜索 —— 期权权重从高到低
    ("M1_pcr80_opinc20",
     "group_rank(0.8 * ts_rank(-pcr_oi_120, 60) + 0.2 * ts_rank(operating_income/cap, 126), industry)"),
    ("M2_pcr60_opinc40",
     "group_rank(0.6 * ts_rank(-pcr_oi_120, 60) + 0.4 * ts_rank(operating_income/cap, 126), industry)"),
    ("M3_pcr50_opinc50",
     "group_rank(0.5 * ts_rank(-pcr_oi_120, 60) + 0.5 * ts_rank(operating_income/cap, 126), industry)"),

    # B. 真门控 —— 用期权字段收紧交易日 (让门后 opinc 核心只在部分日子生效 → 降低与 leExgkr2 持仓重叠)
    ("M4_iv_tight_gate_opinc",
     "trade_when(ts_rank(implied_volatility_call_120, 60) > 0.6, group_rank(ts_rank(operating_income/cap, 126), subindustry), -1)"),
    ("M5_pcr_tight_gate_ebitda",
     "trade_when(pcr_oi_120 < 1.0, group_rank(ts_rank(ebitda/cap, 126), industry), -1)"),

    # C. 乘法扰动 (Day 2 J1 思路) —— 核心 × 期权修饰
    ("M6_opinc_x_ivskew_rank",
     "group_rank(ts_rank(operating_income/cap, 126) * rank(implied_volatility_put_120 - implied_volatility_call_120), subindustry)"),
    ("M7_opinc_x_pcr_rank",
     "group_rank(ts_rank(operating_income/cap, 126) * rank(pcr_oi_120), subindustry)"),

    # D. 期权-调整 yield
    ("M8_ebitda_cap_iv",
     "group_rank(ts_rank(ebitda / (cap * implied_volatility_call_120), 126), industry)"),
]

SETTINGS = {
    "instrumentType": "EQUITY", "region": "USA", "universe": "TOP3000",
    "delay": 1, "decay": 4,
    "neutralization": "INDUSTRY", "truncation": 0.05,
    "pasteurization": "ON", "unitHandling": "VERIFY",
    "nanHandling": "OFF", "language": "FASTEXPR", "visualization": False,
}

ACTIVE_BASELINES = ["leExgkr2", "pwxz33Aj"]
RESULT_PATH = Path("/sessions/festive-optimistic-feynman480122/mnt/worldquant/wq_workspace/day3_M_results.jsonl")

SHARPE_TARGET = 1.25
CORR_TARGET = 0.70


def launch(bs, expr):
    r = bs.post(f"{BASE}/simulations",
                json={"type": "REGULAR", "settings": SETTINGS, "regular": expr})
    if r.status_code in (200, 201):
        return r.headers.get("Location")
    print(f"  [launch failed] HTTP {r.status_code}: {r.text[:180]}")
    return None


def summarize(alpha):
    is_ = alpha.get("is") or {}
    checks = {c["name"]: (c.get("result"), c.get("value"), c.get("limit"))
              for c in is_.get("checks") or []}
    out = {k: is_.get(k) for k in
           ("sharpe", "fitness", "returns", "turnover", "margin",
            "longCount", "shortCount", "drawdown")}
    out["checks"] = checks
    return out


def safe_get(bs, url, tries=3):
    for i in range(tries):
        try:
            return bs.get(url)
        except Exception as e:
            print(f"  [重试 {i+1}] {type(e).__name__}")
            time.sleep(10)
    return None


bs = BrainSession(); bs.login()

print("[baseline] 拉 ACTIVE 日收益 (有缓存,极快) ...")
base_rets = {}
for aid in ACTIVE_BASELINES:
    rets = get_daily_returns(bs, aid)
    print(f"           {aid}: {len(rets) if rets else 0} 天")
    if rets:
        base_rets[aid] = rets

tried = load_tried()
queue = [(n, e) for (n, e) in EXPERIMENTS if e not in tried]
skipped = len(EXPERIMENTS) - len(queue)
print(f"\nDay 3 M 本次新跑 {len(queue)} 条(已试过 {skipped} 条跳过)")
print(f"目标: Sharpe≥{SHARPE_TARGET}  AND  Fitness≥1.0  AND  对 {ACTIVE_BASELINES} 全部 corr < {CORR_TARGET}\n")

inflight = []
keepers = []
all_results = []

try:
    while queue or inflight:
        while queue and len(inflight) < 2:
            name, expr = queue.pop(0)
            print(f"[launch] {name}")
            print(f"         {expr[:280]}")
            mark_tried(expr)
            loc = launch(bs, expr)
            if loc:
                inflight.append({"name": name, "expr": expr, "loc": loc,
                                 "started": time.time()})
            time.sleep(2)

        if not inflight:
            break

        time.sleep(POLL_INTERVAL)
        for job in inflight[:]:
            r = safe_get(bs, job["loc"])
            if r is None or r.status_code != 200 or not r.text.strip():
                continue
            data = r.json()
            s = data.get("status", "")

            if s == "COMPLETE":
                inflight.remove(job)
                aid = data.get("alpha")
                alpha = get_alpha(bs, aid) if aid else {}
                summary = summarize(alpha)
                sharpe = summary.get("sharpe") or 0
                fitness = summary.get("fitness") or 0
                fail_names = [cn for cn, (rr, _, _) in summary["checks"].items()
                              if rr == "FAIL"]

                corrs = {}
                max_abs = 0.0
                if aid:
                    rets = get_daily_returns(bs, aid)
                    if rets:
                        for base_id, base in base_rets.items():
                            c = pearson(rets, base)
                            if c is not None:
                                corrs[base_id] = round(c, 4)
                                max_abs = max(max_abs, abs(c))

                corr_str = " ".join(f"{k}={v:+.3f}" for k, v in corrs.items())
                if max_abs >= 0.90:
                    corr_tag = f"🚫 max|c|={max_abs:.3f}"
                elif max_abs >= 0.70:
                    corr_tag = f"⚠️ max|c|={max_abs:.3f}"
                else:
                    corr_tag = f"✓ max|c|={max_abs:.3f}"

                is_keeper = (not fail_names and sharpe >= SHARPE_TARGET and
                             fitness >= 1.0 and
                             len(corrs) == len(ACTIVE_BASELINES) and
                             max_abs < CORR_TARGET)
                star = "🎯 KEEPER" if is_keeper else "— "
                print(f"  ✓ {job['name']}  alpha={aid}")
                print(f"      Sharpe={sharpe}  Fitness={fitness}  "
                      f"Turn={summary.get('turnover')}")
                print(f"      {corr_str}   {corr_tag}")
                if fail_names:
                    print(f"      FAIL: {fail_names}")
                print(f"      → {star}")

                record = {
                    "name": job["name"], "alpha_id": aid, "expression": job["expr"],
                    "corr_to_actives": corrs, "max_abs_corr": max_abs,
                    "is_keeper": is_keeper, **summary,
                    "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                append_jsonl(RESULT_PATH, record)
                all_results.append(record)
                if is_keeper:
                    keepers.append(record)

            elif s in ("FAIL", "ERROR"):
                inflight.remove(job)
                print(f"  ✗ {job['name']} 失败: {str(data)[:180]}")
                append_jsonl(RESULT_PATH, {
                    "name": job["name"], "expression": job["expr"],
                    "status": s, "err": str(data)[:300],
                    "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                })
            elif time.time() - job["started"] > 900:
                inflight.remove(job)
                print(f"  ⏱ {job['name']} 超时")

except KeyboardInterrupt:
    print("[中断]")

print("\n" + "=" * 72)
print(f"Day 3 M 完成 — KEEPER {len(keepers)} 条 / 回测 {len(all_results)} 条")
print("=" * 72)

if keepers:
    keepers.sort(key=lambda r: (-(r.get("sharpe") or 0), r.get("max_abs_corr") or 1))
    print(f"\n  {'#':<3}{'name':<28}{'alpha_id':<12}{'Sharpe':>7}{'Fit':>6}{'maxC':>7}")
    print("  " + "-" * 68)
    for i, r in enumerate(keepers, 1):
        print(f"  {i:<3}{r['name']:<28}{r['alpha_id']:<12}"
              f"{r.get('sharpe'):>7}{r.get('fitness'):>6}"
              f"{r.get('max_abs_corr'):>7.3f}")
else:
    print("\n  本批无 KEEPER —— 继续调权重/decay/truncation")

near_miss = [r for r in all_results if not r.get("is_keeper")
             and (r.get("sharpe") or 0) >= 1.0 and r.get("max_abs_corr", 1) < 0.70]
if near_miss:
    print(f"\n  差一点 ({len(near_miss)} 条,可调 decay/truncation 再救):")
    for r in near_miss[:8]:
        print(f"    - {r['name']:<28} {r['alpha_id']:<10} "
              f"Sharpe={r.get('sharpe')}  Fit={r.get('fitness')}  "
              f"maxC={r.get('max_abs_corr', 0):.3f}")

print(f"\nJSONL: {RESULT_PATH}")
