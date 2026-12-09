#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Day 3 N 系列 — 2026-12-09

目标:挖 1-2 条 Sharpe ≥ 1.4 且对 3 条 ACTIVE 全部 corr<0.70 的 keeper。

ACTIVE 锚点(新 alpha 必须对全部 3 条都 corr<0.70):
  leExgkr2   group_rank(ts_rank(operating_income/cap, 126), subindustry)   Sharpe 1.66
  pwxz33Aj   group_rank(ts_rank((cashflow_op-capex)/cap, 126), industry)   Sharpe 1.52
  wp3Mg1Wv   rank(williams_like) * rank(vol_surge) + 0.5*group_rank(eps/close)  Sharpe 2.27

策略 — 执行 Day 1 认知修正指明但 Day 2 没跑完的方向:
  cap 系新分子横扩 (revenue/retained_earnings/equity/cash/sales/ebit/cashflow_op)
  × 窗口 (126/252/504)
  × 中性化 (industry 为主, 偶尔 subindustry)

Day 2 已排除方向不再碰:期权独立(L 全挂)、50/50 混合(M 全挂 Fitness)、
pcr_oi 单独(L 全挂)、IV 门控(M4 撞车 0.88)。
"""
import sys, time
from pathlib import Path

ROOT = "/sessions/blissful-epic-knuth7be28f/mnt/worldquant"
sys.path.insert(0, f"{ROOT}/.claude/skills/wq-challenge-gold-week/scripts")
from wq_common import (BrainSession, BASE, POLL_INTERVAL, get_alpha, append_jsonl,
                       mark_tried, load_tried, get_daily_returns, pearson)

EXPERIMENTS = [
    # —— R1 直接换分子:复用 leExgkr2 骨架,cap 分母,ts_rank 126/252,industry ——
    ("N1_revenue_cap_126_ind",
     "group_rank(ts_rank(revenue/cap, 126), industry)"),
    ("N2_revenue_cap_252_ind",
     "group_rank(ts_rank(revenue/cap, 252), industry)"),
    ("N3_retained_earnings_cap_252_ind",
     "group_rank(ts_rank(retained_earnings/cap, 252), industry)"),
    ("N4_retained_earnings_cap_504_ind",
     "group_rank(ts_rank(retained_earnings/cap, 504), industry)"),
    ("N5_equity_cap_252_ind",
     "group_rank(ts_rank(equity/cap, 252), industry)"),
    ("N6_equity_cap_504_subind",
     "group_rank(ts_rank(equity/cap, 504), subindustry)"),
    ("N7_sales_cap_126_ind",
     "group_rank(ts_rank(sales/cap, 126), industry)"),
    ("N8_cash_cap_252_ind",
     "group_rank(ts_rank(cash/cap, 252), industry)"),

    # —— R2 cashflow_op 单独(K4 用的是 cashflow_op-capex,这里不减 capex 看是否独立)——
    ("N9_cfo_cap_126_ind",
     "group_rank(ts_rank(cashflow_op/cap, 126), industry)"),
    ("N10_cfo_cap_252_subind",
     "group_rank(ts_rank(cashflow_op/cap, 252), subindustry)"),

    # —— R3 ebit/cap(K3 是 ebit/assets 挂了,ebit/cap 作同族对照)——
    ("N11_ebit_cap_126_ind",
     "group_rank(ts_rank(ebit/cap, 126), industry)"),

    # —— R4 复合内部资金:留存 + 现金(独立于 operating_income 和 FCF)——
    ("N12_retained_plus_cash_cap_252_ind",
     "group_rank(ts_rank((retained_earnings + cash)/cap, 252), industry)"),

    # —— R5 新分子 × EV 分母验证 Day 1 "EV 系在 TOP3000 挂"是否仅限 opinc/ebitda ——
    ("N13_revenue_ev_252_ind",
     "group_rank(ts_rank(revenue/enterprise_value, 252), industry)"),
    ("N14_ebit_ev_252_ind",
     "group_rank(ts_rank(ebit/enterprise_value, 252), industry)"),
]

SETTINGS = {
    "instrumentType": "EQUITY", "region": "USA", "universe": "TOP3000",
    "delay": 1, "decay": 4,
    "neutralization": "INDUSTRY", "truncation": 0.05,
    "pasteurization": "ON", "unitHandling": "VERIFY",
    "nanHandling": "OFF", "language": "FASTEXPR", "visualization": False,
}

ACTIVES = ["leExgkr2", "pwxz33Aj", "wp3Mg1Wv"]
RESULT_PATH = Path(f"{ROOT}/wq_workspace/day3_N_results.jsonl")

SHARPE_TARGET = 1.4
FITNESS_TARGET = 1.0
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
bs = BrainSession(); bs.login()

print(f"[baseline] 拉 {len(ACTIVES)} 条 ACTIVE 日收益 ...")
base_rets = {}
for aid in ACTIVES:
    r = get_daily_returns(bs, aid)
    print(f"           {aid}: {len(r) if r else 0} 天")
    base_rets[aid] = r

tried = load_tried()
queue = [(n, e) for (n, e) in EXPERIMENTS if e not in tried]
skipped_cnt = len(EXPERIMENTS) - len(queue)
print(f"\nDay 3 N 本次新跑 {len(queue)} 条(已试过 {skipped_cnt} 条跳过)")
print(f"目标: Sharpe ≥ {SHARPE_TARGET} & Fitness ≥ {FITNESS_TARGET} & "
      f"max|corr| vs {ACTIVES} < {CORR_TARGET}\n")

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
                inflight.append({"name": name, "expr": expr, "loc": loc,
                                 "started": time.time()})
            time.sleep(2)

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

                all_pass_or_pending = True
                fail_names = []
                for cn, (rr, _, _) in summary["checks"].items():
                    if rr == "FAIL":
                        all_pass_or_pending = False
                        fail_names.append(cn)

                # 对 3 条 ACTIVE 都算 corr
                corrs = {}
                max_abs = 0.0
                if aid:
                    rets = get_daily_returns(bs, aid)
                    if rets:
                        for anchor, br in base_rets.items():
                            if br:
                                c = pearson(rets, br)
                                if c is not None:
                                    corrs[anchor] = round(c, 4)
                                    max_abs = max(max_abs, abs(c))

                corr_tag = ""
                if corrs:
                    flag = ("🚫" if max_abs >= 0.90 else
                            "⚠️" if max_abs >= 0.70 else "✓")
                    corr_tag = f"{flag} max|corr|={max_abs:.3f}  {corrs}"

                is_keeper = (
                    all_pass_or_pending and
                    sharpe >= SHARPE_TARGET and
                    fitness >= FITNESS_TARGET and
                    corrs and max_abs < CORR_TARGET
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
                    "corr_to_actives": corrs, "max_abs_corr": max_abs,
                    "is_keeper": is_keeper, **summary,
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

print("\n" + "=" * 72)
print(f"Day 3 N 完成 — KEEPER 数:{len(keepers)}")
print("=" * 72)
if keepers:
    keepers.sort(key=lambda r: (-(r.get("sharpe") or 0),
                                r.get("max_abs_corr") or 1))
    print(f"  {'#':<3}{'name':<36}{'alpha_id':<12}{'Sharpe':>7}{'Fit':>6}{'max|c|':>8}")
    print("  " + "-" * 72)
    for i, r in enumerate(keepers, 1):
        print(f"  {i:<3}{r['name']:<36}{r['alpha_id']:<12}"
              f"{r.get('sharpe'):>7}{r.get('fitness'):>6}"
              f"{r.get('max_abs_corr'):>8.3f}")
else:
    print("  本批无 KEEPER —— 看 FAIL 原因决定下一轮方向。")
print(f"\n结果 JSONL: {RESULT_PATH}")
