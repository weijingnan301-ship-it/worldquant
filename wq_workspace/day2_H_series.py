#!/usr/bin/env python3
"""Day 2 H 系列:G 系列证实 D2 结构有 size 偏见(Sub-Univ 根因)。
H 转向换分母或完全换维度,目标直接解 Sub-Univ,顺带推 Fitness。"""
import sys, time
sys.path.insert(0, '/sessions/kind-optimistic-turing464a55/mnt/worldquant/.claude/skills/wq-challenge-gold-week/scripts')
from wq_common import BrainSession, BASE, POLL_INTERVAL, get_alpha, append_jsonl, mark_tried, load_tried
from pathlib import Path

EXPERIMENTS = [
    # H1: 换分母 cap → assets
    ("H1_opinc_assets",
     "rank(group_neutralize(ts_mean(implied_volatility_call_120 - implied_volatility_put_120, 20) * rank(operating_income/assets), industry))"),
    # H2: 换分母 cap → equity
    ("H2_opinc_equity",
     "rank(group_neutralize(ts_mean(implied_volatility_call_120 - implied_volatility_put_120, 20) * rank(operating_income/equity), industry))"),
    # H3: trade_when 过滤小 cap
    ("H3_filter_large_cap",
     "trade_when(rank(cap) > 0.2, rank(group_neutralize(ts_mean(implied_volatility_call_120 - implied_volatility_put_120, 20) * rank(operating_income/cap), industry)), -1)"),
    # H4: 完全脱离期权,价值 × 反动量
    ("H4_value_x_reverse_mom",
     "rank(group_neutralize(ts_rank(operating_income/cap, 252) * (-1 * ts_delta(close, 60)/close), industry))"),
]

SETTINGS = {
    "instrumentType": "EQUITY", "region": "USA", "universe": "TOP3000",
    "delay": 1, "decay": 4,
    "neutralization": "INDUSTRY", "truncation": 0.05,
    "pasteurization": "ON", "unitHandling": "VERIFY",
    "nanHandling": "OFF", "language": "FASTEXPR", "visualization": False,
}

RESULT_PATH = Path("/sessions/kind-optimistic-turing464a55/mnt/worldquant/wq_workspace/day2_H_results.jsonl")

def launch(bs, expr):
    r = bs.post(f"{BASE}/simulations", json={"type":"REGULAR","settings":SETTINGS,"regular":expr})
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
queue = [(n,e) for n,e in EXPERIMENTS if e not in tried]
print(f"Day2 H 本次新跑 {len(queue)} 条")

inflight=[]
try:
    while queue or inflight:
        while queue and len(inflight) < 2:
            name, expr = queue.pop(0)
            print(f"\n[launch] {name}")
            print(f"         {expr[:250]}")
            mark_tried(expr)
            loc = launch(bs, expr)
            if loc: inflight.append({"name":name,"expr":expr,"loc":loc,"started":time.time()})
            else: print(f"  [提交失败]")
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
                print(f"  ✓ {job['name']}  alpha={aid}")
                print(f"      Sharpe={summary['sharpe']}  Fitness={summary['fitness']}  Turn={summary['turnover']}  Ret={summary['returns']}")
                for cn, (r_, v_, l_, d_) in summary["checks"].items():
                    flag = "✓" if r_=="PASS" else ("✗" if r_=="FAIL" else "…")
                    extra = f" date={d_}" if d_ else ""
                    print(f"      {flag} {cn:25s} {r_:8s} value={v_} limit={l_}{extra}")
                append_jsonl(RESULT_PATH, {"name": job["name"], "alpha_id": aid, "expression": job["expr"], **summary, "created_at": time.strftime("%Y-%m-%d %H:%M:%S")})
            elif s in ("FAIL","ERROR"):
                inflight.remove(job); print(f"  ✗ {job['name']} 失败: {str(data)[:180]}")
            elif time.time() - job["started"] > 900:
                inflight.remove(job); print(f"  ⏱ {job['name']} 超时")
except KeyboardInterrupt:
    print("[中断]")
print("\n==== Day2 H 完成 ====  →", RESULT_PATH)
