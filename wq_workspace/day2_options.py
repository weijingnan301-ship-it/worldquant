#!/usr/bin/env python3
"""Day 2 期权实验:6 条变量控制实验,目标达到 leExgkr2 水平(本地 S>=1.5 F>=1.0)。"""
import sys, time
sys.path.insert(0, '/sessions/kind-optimistic-turing464a55/mnt/worldquant/.claude/skills/wq-challenge-gold-week/scripts')
from wq_common import BrainSession, BASE, POLL_INTERVAL, get_alpha, append_jsonl, mark_tried, load_tried
from pathlib import Path

# (name, expression, universe)
EXPERIMENTS = [
    ("E1_platform_skew_pos",
     "rank(group_neutralize(implied_volatility_mean_skew_120, industry))", "TOP3000"),
    ("E2_platform_skew_neg",
     "rank(group_neutralize(-1 * implied_volatility_mean_skew_120, industry))", "TOP3000"),
    ("E3_parkinson_minus_iv",
     "rank(group_neutralize((parkinson_volatility_60 - implied_volatility_mean_60)/close, industry))", "TOP3000"),
    ("E4_forward_premium",
     "rank(group_neutralize(forward_price_60/close - 1, industry))", "TOP3000"),
    ("E5_iv_term_structure",
     "rank(group_neutralize(implied_volatility_mean_30 - implied_volatility_mean_120, industry))", "TOP3000"),
    ("E6_v2_on_top1000",
     "rank(group_neutralize((implied_volatility_call_120 - implied_volatility_put_120) * rank(historical_volatility_120), industry))", "TOP1000"),
]

BASE_SETTINGS = {
    "instrumentType": "EQUITY", "region": "USA",
    "delay": 1, "decay": 4,
    "neutralization": "INDUSTRY", "truncation": 0.05,
    "pasteurization": "ON", "unitHandling": "VERIFY",
    "nanHandling": "OFF", "language": "FASTEXPR", "visualization": False,
}

RESULT_PATH = Path("/sessions/kind-optimistic-turing464a55/mnt/worldquant/wq_workspace/day2_options_results.jsonl")

def settings_for(universe):
    return {**BASE_SETTINGS, "universe": universe}

def launch(bs, expr, settings):
    r = bs.post(f"{BASE}/simulations", json={"type":"REGULAR","settings":settings,"regular":expr})
    return r.headers.get("Location") if r.status_code in (200,201) else None

def summarize(alpha):
    is_ = alpha.get("is") or {}
    checks = {c["name"]: (c.get("result"), c.get("value"), c.get("limit"), c.get("date")) for c in is_.get("checks") or []}
    out = {k: is_.get(k) for k in ("sharpe","fitness","returns","turnover","margin","longCount","shortCount")}
    out["checks"] = checks
    return out

def safe_get(bs, url, tries=3):
    for i in range(tries):
        try: return bs.get(url)
        except Exception as e:
            print(f"  [重试 {i+1}] {type(e).__name__}"); time.sleep(10)
    return None

bs = BrainSession()
tried = load_tried()
# 针对带 universe 的去重:以 (expr,universe) 为 key
queue = []
for name, expr, universe in EXPERIMENTS:
    key = f"{expr}|{universe}"
    if key not in tried:
        queue.append((name, expr, universe, key))
print(f"Day2 期权本次新跑 {len(queue)} 条")

inflight = []
try:
    while queue or inflight:
        while queue and len(inflight) < 2:
            name, expr, universe, key = queue.pop(0)
            print(f"\n[launch] {name}  universe={universe}")
            print(f"         {expr[:170]}")
            mark_tried(key)
            loc = launch(bs, expr, settings_for(universe))
            if loc:
                inflight.append({"name":name,"expr":expr,"universe":universe,"loc":loc,"started":time.time()})
            else:
                print(f"  [提交失败]")
        if not inflight: break
        time.sleep(POLL_INTERVAL)
        for job in inflight[:]:
            r = safe_get(bs, job["loc"])
            if r is None: continue
            data = r.json() if r.status_code == 200 and r.text.strip() else {}
            s = data.get("status","")
            if s == "COMPLETE":
                inflight.remove(job)
                aid = data.get("alpha")
                alpha = get_alpha(bs, aid) if aid else {}
                summary = summarize(alpha)
                print(f"  ✓ {job['name']}  alpha={aid}  ({job['universe']})")
                print(f"      Sharpe={summary['sharpe']}  Fitness={summary['fitness']}  Turn={summary['turnover']}  Ret={summary['returns']}")
                for cn, (r_, v_, l_, d_) in summary["checks"].items():
                    flag = "✓" if r_=="PASS" else ("✗" if r_=="FAIL" else "…")
                    extra = f" date={d_}" if d_ else ""
                    print(f"      {flag} {cn:25s} {r_:8s} value={v_} limit={l_}{extra}")
                append_jsonl(RESULT_PATH, {"name": job["name"], "alpha_id": aid,
                    "expression": job["expr"], "universe": job["universe"],
                    **summary, "created_at": time.strftime("%Y-%m-%d %H:%M:%S")})
            elif s in ("FAIL","ERROR"):
                inflight.remove(job)
                print(f"  ✗ {job['name']} 回测失败: {str(data)[:180]}")
            elif time.time() - job["started"] > 900:
                inflight.remove(job); print(f"  ⏱ {job['name']} 超时")
except KeyboardInterrupt:
    print("[中断] 结果:", RESULT_PATH)
print("\n==== Day2 期权实验完成 ====  →", RESULT_PATH)
