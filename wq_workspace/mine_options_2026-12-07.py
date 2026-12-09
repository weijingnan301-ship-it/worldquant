#!/usr/bin/env python3
"""Day 1 下午:手工 6 条期权候选,精准跑,不走 mine.py 的笛卡尔积。

设计原则:全部外层 rank + 长窗 ts_rank → 从结构上杜绝 CONCENTRATED_WEIGHT。
settings 层面也加固:neutralization=INDUSTRY (非 NONE),truncation=0.05 (非 0.08)。
"""
import sys, time, json
sys.path.insert(0, '/Users/jingnan/金融科技+数字资产学习/worldquant/.claude/skills/wq-challenge-gold-week/scripts')
from wq_common import BrainSession, BASE, POLL_INTERVAL, MAX_CONCURRENCY, get_alpha, append_jsonl, mark_tried, load_tried
from pathlib import Path

CANDIDATES = [
    # O1 原始正向已判负(Sharpe=-0.43),翻负号
    ("O1b_pcr_oi_neg_subind",   "group_rank(ts_rank(-1 * pcr_oi_120, 252), subindustry)"),
    # O2 是 -1*pcr_vol 已经负号,改成正向(pcr_vol 原始)看看
    ("O2b_pcr_vol_pos_subind",  "group_rank(ts_rank(pcr_vol_60, 252), subindustry)"),
    ("O3_iv_skew_subind",       "group_rank(ts_rank(implied_volatility_put_120 / implied_volatility_call_120, 252), subindustry)"),
    ("O4_vol_risk_premium",     "group_rank(ts_rank(historical_volatility_60 - implied_volatility_call_60, 252), industry)"),
    ("O5_pcr_delta_neg",        "group_rank(ts_rank(-1 * ts_delta(pcr_oi_30, 60), 252), subindustry)"),
    ("O6_iv_mean_revert",       "group_rank(ts_rank(-1 * (implied_volatility_call_120 - ts_mean(implied_volatility_call_120, 252)), 252), subindustry)"),
]

SETTINGS = {
    "instrumentType": "EQUITY",
    "region": "USA",
    "universe": "TOP3000",
    "delay": 1,
    "decay": 4,
    "neutralization": "INDUSTRY",   # 关键:非 NONE,从 settings 层也剔行业 beta
    "truncation": 0.05,              # 关键:比默认 0.08 更严,单股最大 5%
    "pasteurization": "ON",
    "unitHandling": "VERIFY",
    "nanHandling": "OFF",
    "language": "FASTEXPR",
    "visualization": False,
}

RESULT_PATH = Path("/sessions/kind-optimistic-turing464a55/mnt/worldquant/wq_workspace/options_results_2026-12-07.jsonl")

def launch(bs, expr):
    r = bs.post(f"{BASE}/simulations", json={"type":"REGULAR","settings":SETTINGS,"regular":expr})
    return r.headers.get("Location") if r.status_code in (200,201) else None

def summarize(alpha):
    is_ = alpha.get("is") or {}
    checks = {c["name"]: (c.get("result"), c.get("value"), c.get("limit")) for c in is_.get("checks") or []}
    return {
        "sharpe":   is_.get("sharpe"),
        "fitness":  is_.get("fitness"),
        "returns":  is_.get("returns"),
        "turnover": is_.get("turnover"),
        "margin":   is_.get("margin"),
        "longCount":is_.get("longCount"),
        "shortCount":is_.get("shortCount"),
        "checks":   checks,
    }

bs = BrainSession()
tried = load_tried()
print(f"已试过 {len(tried)} 条;期权 6 条 vs 全局去重")

queue = [(n,e) for n,e in CANDIDATES if e not in tried]
print(f"本次新跑 {len(queue)} 条")

inflight = []
done = []
try:
    while queue or inflight:
        while queue and len(inflight) < MAX_CONCURRENCY:
            name, expr = queue.pop(0)
            print(f"\n[launch] {name}: {expr}")
            mark_tried(expr)
            loc = launch(bs, expr)
            if loc:
                inflight.append({"name":name, "expr":expr, "loc":loc, "started":time.time()})
            else:
                print(f"  [提交失败] {name}")
        if not inflight: break
        time.sleep(POLL_INTERVAL)
        for job in inflight[:]:
            r = bs.get(job["loc"])
            data = r.json() if r.status_code == 200 and r.text.strip() else {}
            s = data.get("status","")
            if s == "COMPLETE":
                inflight.remove(job)
                aid = data.get("alpha")
                alpha = get_alpha(bs, aid) if aid else {}
                summary = summarize(alpha)
                print(f"  ✓ {job['name']}  alpha={aid}  S={summary['sharpe']}  F={summary['fitness']}  T={summary['turnover']}")
                for cn, (r_, v_, l_) in summary["checks"].items():
                    flag = "✓" if r_=="PASS" else ("✗" if r_=="FAIL" else "…")
                    print(f"      {flag} {cn:25s} {r_:8s} value={v_} limit={l_}")
                entry = {"name": job["name"], "alpha_id": aid, "expression": job["expr"], **summary,
                         "created_at": time.strftime("%Y-%m-%d %H:%M:%S")}
                append_jsonl(RESULT_PATH, entry)
                done.append(entry)
            elif s in ("FAIL","ERROR"):
                inflight.remove(job)
                print(f"  ✗ {job['name']} 回测失败:{str(data)[:200]}")
            elif time.time() - job["started"] > 900:
                inflight.remove(job)
                print(f"  ⏱ {job['name']} 超时放弃")
except KeyboardInterrupt:
    print("\n[中断]结果随评随落盘到", RESULT_PATH)

print("\n==========\n完成",len(done),"条,全部结果 →", RESULT_PATH)
