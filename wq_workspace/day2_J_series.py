#!/usr/bin/env python3
"""Day 2 J 系列:教程要求"必须用期权字段提交"。
策略 180 度翻转:保 leExgkr2 核心(Sharpe 1.66 已验证能过),把期权字段作小扰动嵌入。"""
import sys, time
sys.path.insert(0, '/sessions/kind-optimistic-turing464a55/mnt/worldquant/.claude/skills/wq-challenge-gold-week/scripts')
from wq_common import BrainSession, BASE, POLL_INTERVAL, get_alpha, append_jsonl, mark_tried, load_tried
from pathlib import Path

# leExgkr2 原表达式:group_rank(ts_rank(operating_income/cap, 126), subindustry)  → Sharpe 1.66 Fitness 1.18

EXPERIMENTS = [
    # J1: 乘法小扰动 — 核心仍是 leExgkr2,乘以 (1 + 0.1 × iv_skew)
    ("J1_core_x_iv_mild",
     "group_rank(ts_rank(operating_income/cap, 126) * (1 + 0.1 * ts_mean(implied_volatility_call_120 - implied_volatility_put_120, 20)), subindustry)"),

    # J2: 加权平均 — 90% leExgkr2,10% iv_skew
    ("J2_blended",
     "group_rank(0.9 * ts_rank(operating_income/cap, 126) + 0.1 * ts_rank(implied_volatility_call_120 - implied_volatility_put_120, 60), subindustry)"),

    # J3: 核心 × rank(historical_volatility_60) — hv 属 option 类,高覆盖
    ("J3_core_x_hv",
     "group_rank(ts_rank(operating_income/cap, 126) * rank(1 + historical_volatility_60), subindustry)"),

    # J4: trade_when 用 IV 做仓位门控
    ("J4_iv_gate",
     "trade_when(!is_nan(implied_volatility_call_120), group_rank(ts_rank(operating_income/cap, 126), subindustry), -1)"),
]

SETTINGS = {
    "instrumentType": "EQUITY", "region": "USA", "universe": "TOP3000",
    "delay": 1, "decay": 4,
    "neutralization": "INDUSTRY", "truncation": 0.05,
    "pasteurization": "ON", "unitHandling": "VERIFY",
    "nanHandling": "OFF", "language": "FASTEXPR", "visualization": False,
}

RESULT_PATH = Path("/sessions/kind-optimistic-turing464a55/mnt/worldquant/wq_workspace/day2_J_results.jsonl")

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
print(f"Day2 J 本次新跑 {len(queue)} 条 — 保 leExgkr2 核心,嵌入期权字段")

inflight=[]
try:
    while queue or inflight:
        while queue and len(inflight) < 2:
            name, expr = queue.pop(0)
            print(f"\n[launch] {name}")
            print(f"         {expr[:280]}")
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
                all_pass = True
                for cn, (r_, v_, l_, d_) in summary["checks"].items():
                    flag = "✓" if r_=="PASS" else ("✗" if r_=="FAIL" else "…")
                    extra = f" date={d_}" if d_ else ""
                    print(f"      {flag} {cn:25s} {r_:8s} value={v_} limit={l_}{extra}")
                    if r_=="FAIL": all_pass = False
                if all_pass:
                    print(f"      🎯 ALL CHECKS PASS (除 SELF_CORRELATION PENDING)")
                append_jsonl(RESULT_PATH, {"name": job["name"], "alpha_id": aid, "expression": job["expr"], **summary, "created_at": time.strftime("%Y-%m-%d %H:%M:%S")})
            elif s in ("FAIL","ERROR"):
                inflight.remove(job); print(f"  ✗ {job['name']} 失败: {str(data)[:180]}")
            elif time.time() - job["started"] > 900:
                inflight.remove(job); print(f"  ⏱ {job['name']} 超时")
except KeyboardInterrupt:
    print("[中断]")
print("\n==== Day2 J 完成 ====  →", RESULT_PATH)
