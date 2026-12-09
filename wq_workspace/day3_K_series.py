#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Day 3 K 系列 —— 目标:vs leExgkr2 corr < 0.70 且 Sharpe ≥ 1.4

Day 2 J4 (gJXPPN3l) 与今天的 gJXP9mz0 / e7N2VZwp 都被同一个病困住:
核心仍是 ts_rank(operating_income/cap, 126),导致与 Day 1 的 ACTIVE
leExgkr2 相关 ~0.93-0.95,必挂 SELF_CORRELATION。

本批策略:换核心信号(换分子/分母/窗口/数据域),而不是在外面加包装。

路线:
  R1 换分子分母 (K1-K5)       - 最有希望独立
  R2 核心保留但换窗口+层级 (K6)- 作为对照基线
  R3 期权字段作信号不作门 (K7-K8) - 教程要求与低相关兼顾
  R4 真正改变持仓的门控 (K9) - 只在高波段交易
  R5 短期反转 (K10)           - 完全换数据域

每条 alpha 跑完立刻拉 PnL 算对 leExgkr2 的 corr,即时判定可过性。
"""
import sys, time, json
from pathlib import Path

sys.path.insert(0, '/sessions/festive-optimistic-feynman480122/mnt/worldquant/.claude/skills/wq-challenge-gold-week/scripts')
from wq_common import (BrainSession, BASE, POLL_INTERVAL, get_alpha, append_jsonl,
                       mark_tried, load_tried, get_daily_returns, pearson)

EXPERIMENTS = [
    # R1 换分子分母 —— 不再用 operating_income/cap
    ("K1_cfo_over_sales",
     "group_rank(ts_rank(cashflow_op/sales, 126), industry)"),
    ("K2_ebitda_over_ev",
     "group_rank(ts_rank(ebitda/enterprise_value, 126), industry)"),
    ("K3_ebit_over_assets",
     "group_rank(ts_rank(ebit/assets, 126), industry)"),
    ("K4_fcf_over_cap",
     "group_rank(ts_rank((cashflow_op - capex)/cap, 126), industry)"),
    ("K5_ebitda_over_cap",
     "group_rank(ts_rank(ebitda/cap, 126), industry)"),

    # R2 对照:核心保留但窗口换 60 日 + 换到 sector 层级
    ("K6_opinc_cap_60_sector",
     "group_rank(ts_rank(operating_income/cap, 60), sector)"),

    # R3 期权字段作为独立/混合信号
    ("K7_iv_skew_pure",
     "group_rank(ts_rank(implied_volatility_call_120 - implied_volatility_put_120, 60), industry)"),
    ("K8_opinc_iv_skew_blend_50_50",
     "group_rank(0.5 * ts_rank(operating_income/cap, 126) + 0.5 * ts_rank(implied_volatility_call_120 - implied_volatility_put_120, 60), industry)"),

    # R4 真正改变持仓的门控
    ("K9_opinc_hv_gate",
     "trade_when(ts_rank(historical_volatility_60, 120) > 0.7, group_rank(ts_rank(operating_income/cap, 126), industry), -1)"),

    # R5 完全换数据域:短期现金流反转
    ("K10_cfo_margin_reversal",
     "group_rank(-ts_zscore(cashflow_op/revenue, 60), industry)"),
]

SETTINGS = {
    "instrumentType": "EQUITY", "region": "USA", "universe": "TOP3000",
    "delay": 1, "decay": 4,
    "neutralization": "INDUSTRY", "truncation": 0.05,
    "pasteurization": "ON", "unitHandling": "VERIFY",
    "nanHandling": "OFF", "language": "FASTEXPR", "visualization": False,
}

BASELINE_ACTIVE = "leExgkr2"  # Day 1 已 ACTIVE,降相关的锚
RESULT_PATH = Path("/sessions/festive-optimistic-feynman480122/mnt/worldquant/wq_workspace/day3_K_results.jsonl")

# 目标门槛
SHARPE_TARGET = 1.4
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


# -----------------------------------------------------------------------------
# main
# -----------------------------------------------------------------------------
bs = BrainSession()
bs.login()

# 拉基线 leExgkr2 的日收益(会用缓存,很快)
print(f"[baseline] 拉 {BASELINE_ACTIVE} 日收益 ...")
base_rets = get_daily_returns(bs, BASELINE_ACTIVE)
print(f"           {len(base_rets)} 天")

tried = load_tried()
queue = [(n, e) for (n, e) in EXPERIMENTS if e not in tried]
skipped_cnt = len(EXPERIMENTS) - len(queue)
print(f"\nDay 3 K 本次新跑 {len(queue)} 条(已试过 {skipped_cnt} 条自动跳过)")
print(f"目标: Sharpe ≥ {SHARPE_TARGET}  AND  corr(vs {BASELINE_ACTIVE}) < {CORR_TARGET}\n")

inflight = []
keepers = []
try:
    while queue or inflight:
        while queue and len(inflight) < 2:
            name, expr = queue.pop(0)
            print(f"[launch] {name}")
            print(f"         {expr[:280]}")
            mark_tried(expr)
            loc = launch(bs, expr)
            if loc:
                inflight.append({
                    "name": name, "expr": expr, "loc": loc,
                    "started": time.time(),
                })
            time.sleep(2)  # 小礼貌间隔

        if not inflight:
            break

        time.sleep(POLL_INTERVAL)
        for job in inflight[:]:
            r = safe_get(bs, job["loc"])
            if r is None:
                continue
            if r.status_code != 200 or not r.text.strip():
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

                # 检查项汇总
                all_pass_or_pending = True
                fail_names = []
                for cn, (rr, _, _) in summary["checks"].items():
                    if rr == "FAIL":
                        all_pass_or_pending = False
                        fail_names.append(cn)

                # 算对 leExgkr2 的 corr
                corr = None
                corr_tag = ""
                if aid:
                    rets = get_daily_returns(bs, aid)
                    if rets and base_rets:
                        c = pearson(rets, base_rets)
                        if c is not None:
                            corr = round(c, 4)
                            if abs(c) >= 0.90:
                                corr_tag = f"🚫 corr={c:+.3f} (vs leExgkr2, 必挂)"
                            elif abs(c) >= 0.70:
                                corr_tag = f"⚠️ corr={c:+.3f} (vs leExgkr2, 挡自相关)"
                            else:
                                corr_tag = f"✓ corr={c:+.3f} (vs leExgkr2, 安全)"

                is_keeper = (
                    all_pass_or_pending and
                    sharpe >= SHARPE_TARGET and
                    corr is not None and
                    abs(corr) < CORR_TARGET
                )
                star = "🎯 KEEPER" if is_keeper else "— "
                print(f"  ✓ {job['name']}  alpha={aid}")
                print(f"      Sharpe={sharpe}  Fitness={fitness}  "
                      f"Turn={summary.get('turnover')}  Ret={summary.get('returns')}")
                print(f"      {corr_tag}")
                if fail_names:
                    print(f"      FAIL checks: {fail_names}")
                print(f"      → {star}")

                record = {
                    "name": job["name"], "alpha_id": aid, "expression": job["expr"],
                    "corr_to_leExgkr2": corr, "is_keeper": is_keeper,
                    **summary,
                    "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                append_jsonl(RESULT_PATH, record)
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

# 最终 KEEPER 排行
print("\n" + "=" * 72)
print(f"Day 3 K 完成 — KEEPER 数:{len(keepers)}")
print("=" * 72)
if keepers:
    keepers.sort(key=lambda r: (-(r.get("sharpe") or 0),
                                abs(r.get("corr_to_leExgkr2") or 1)))
    print(f"  {'#':<3}{'name':<28}{'alpha_id':<12}{'Sharpe':>7}{'Fitness':>8}{'corr':>7}")
    print("  " + "-" * 68)
    for i, r in enumerate(keepers, 1):
        print(f"  {i:<3}{r['name']:<28}{r['alpha_id']:<12}"
              f"{r.get('sharpe'):>7}{r.get('fitness'):>8}"
              f"{r.get('corr_to_leExgkr2'):>7.3f}")
else:
    print("  本批无 KEEPER —— 继续换数据域再挖一轮。")
print(f"\n结果 JSONL: {RESULT_PATH}")
