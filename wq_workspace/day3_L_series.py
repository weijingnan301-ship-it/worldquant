#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Day 3 L 系列 —— 教程期权关 × 低相关双重约束

需求:今天要再提一条,**必须含期权字段**(通教程),同时对
  - leExgkr2  (Day 1 ACTIVE, op_inc/cap)
  - pwxz33Aj  (Day 3 ACTIVE, FCF/cap)
的相关都 < 0.70。

Day 2/3 教训:
  • `trade_when(!is_nan(iv_xxx), 老核心, -1)` 的门几乎永远放行,不改相关
  • `0.5 * op_inc + 0.5 * iv_skew` 类混合仍被基本面方差主导(K8 corr 0.83)
  • 要真正正交,核心信号必须**换到期权数据域**本身

本批全部选用 option-category 字段 (pcr / iv / parkinson / historical_volatility)
作为**主信号**,而不是作为门或扰动。

纪律:只回测与排名;不 POST /submit。交由用户走 submit_daily.py。
"""
import sys, time
from pathlib import Path

sys.path.insert(0, '/sessions/festive-optimistic-feynman480122/mnt/worldquant/.claude/skills/wq-challenge-gold-week/scripts')
from wq_common import (BrainSession, BASE, POLL_INTERVAL, get_alpha, append_jsonl,
                       mark_tried, load_tried, get_daily_returns, pearson)

EXPERIMENTS = [
    # A. PCR (put-call ratio) 域 —— 完全独立的数据源,信号最干净
    ("L1_pcr_oi_rank",
     "group_rank(ts_rank(-pcr_oi_120, 60), industry)"),
    ("L2_pcr_vol_zscore_rev",
     "group_rank(-ts_zscore(pcr_vol_60, 20), industry)"),

    # B. IV 期限结构 / 看跌看涨偏斜
    ("L3_iv_term_structure",
     "group_rank(implied_volatility_call_30 - implied_volatility_call_120, industry)"),
    ("L4_iv_skew_momentum",
     "group_rank(ts_delta(implied_volatility_call_120 - implied_volatility_put_120, 20), industry)"),

    # C. 实际波 (parkinson / historical) 均值回归
    ("L5_parkinson_zscore_rev",
     "group_rank(-ts_zscore(parkinson_volatility_60, 120), industry)"),
    ("L6_hv_implied_spread",
     "group_rank(historical_volatility_60 - implied_volatility_call_60, industry)"),

    # D. 期权主导的混合 (期权权重 ≥ 70%,确保能稀释基本面)
    ("L7_pcr_blend_ebitda",
     "group_rank(0.7 * ts_rank(-pcr_oi_120, 60) + 0.3 * ts_rank(ebitda/cap, 126), industry)"),

    # E. 真门控 —— 用 IV 分位数过滤交易日
    ("L8_iv_tight_gate_momentum",
     "trade_when(ts_rank(implied_volatility_call_120, 120) > 0.7, group_rank(ts_rank(close - ts_delay(close, 20), 60), industry), -1)"),
]

SETTINGS = {
    "instrumentType": "EQUITY", "region": "USA", "universe": "TOP3000",
    "delay": 1, "decay": 4,
    "neutralization": "INDUSTRY", "truncation": 0.05,
    "pasteurization": "ON", "unitHandling": "VERIFY",
    "nanHandling": "OFF", "language": "FASTEXPR", "visualization": False,
}

# 两条 ACTIVE 基线:对它们相关都必须 < 0.70
ACTIVE_BASELINES = ["leExgkr2", "pwxz33Aj"]
RESULT_PATH = Path("/sessions/festive-optimistic-feynman480122/mnt/worldquant/wq_workspace/day3_L_results.jsonl")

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
            print(f"  [重试 {i+1}] {type(e).__name__}: {e}")
            time.sleep(10)
    return None


bs = BrainSession()
bs.login()

# 预拉基线
print("[baseline] 拉 ACTIVE alpha 日收益 ...")
base_rets = {}
for aid in ACTIVE_BASELINES:
    rets = get_daily_returns(bs, aid)
    print(f"           {aid}: {len(rets) if rets else 0} 天")
    if rets:
        base_rets[aid] = rets

tried = load_tried()
queue = [(n, e) for (n, e) in EXPERIMENTS if e not in tried]
skipped = len(EXPERIMENTS) - len(queue)
print(f"\nDay 3 L 本次新跑 {len(queue)} 条(已试过 {skipped} 条跳过)")
print(f"目标: Sharpe ≥ {SHARPE_TARGET}  AND  对 {ACTIVE_BASELINES} 全部 corr < {CORR_TARGET}\n")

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

                # 对所有 ACTIVE 基线算 corr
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
                corr_tag = ""
                if max_abs >= 0.90:
                    corr_tag = f"🚫 max|corr|={max_abs:.3f} 必挂"
                elif max_abs >= 0.70:
                    corr_tag = f"⚠️ max|corr|={max_abs:.3f} 挡自相关"
                else:
                    corr_tag = f"✓ max|corr|={max_abs:.3f} 安全"

                is_keeper = (not fail_names and
                             sharpe >= SHARPE_TARGET and
                             fitness >= 1.0 and
                             len(corrs) == len(ACTIVE_BASELINES) and
                             max_abs < CORR_TARGET)
                star = "🎯 KEEPER" if is_keeper else "— "
                print(f"  ✓ {job['name']}  alpha={aid}")
                print(f"      Sharpe={sharpe}  Fitness={fitness}  "
                      f"Turn={summary.get('turnover')}  Ret={summary.get('returns')}")
                print(f"      corr: {corr_str}   {corr_tag}")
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
                print(f"  ✗ {job['name']} 回测失败: {str(data)[:220]}")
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
print(f"Day 3 L 完成 — KEEPER {len(keepers)} 条 / 回测 {len(all_results)} 条")
print("=" * 72)
if keepers:
    keepers.sort(key=lambda r: (-(r.get("sharpe") or 0), r.get("max_abs_corr") or 1))
    print(f"\n  {'#':<3}{'name':<28}{'alpha_id':<12}{'Sharpe':>7}{'Fit':>6}{'maxC':>7}")
    print("  " + "-" * 70)
    for i, r in enumerate(keepers, 1):
        print(f"  {i:<3}{r['name']:<28}{r['alpha_id']:<12}"
              f"{r.get('sharpe'):>7}{r.get('fitness'):>6}"
              f"{r.get('max_abs_corr'):>7.3f}")
else:
    print("  本批无 KEEPER —— 考虑再换数据域或放宽到 decay/truncation 变体。")

# 次级候选:Sharpe 不够或 corr 稍高,但可能有救
near_miss = [r for r in all_results
             if not r.get("is_keeper") and (r.get("sharpe") or 0) >= 1.0
             and r.get("max_abs_corr", 1) < 0.80]
if near_miss:
    print(f"\n  近似候选 ({len(near_miss)} 条,可进一步调 decay/window):")
    for r in near_miss[:5]:
        print(f"    - {r['name']:<28} alpha={r['alpha_id']}  "
              f"Sharpe={r.get('sharpe')}  maxC={r.get('max_abs_corr', 0):.3f}")

print(f"\n结果 JSONL: {RESULT_PATH}")
