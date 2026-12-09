#!/usr/bin/env python3
"""Day 2 G 系列:D2 本地卡 Fitness 0.88 和 Sub-Univ 0.58,细节调参已穷尽。
结构性变动:换信号源 / 加第三维 / 调 settings / 加双层中性化。"""
import sys, time
sys.path.insert(0, '/sessions/kind-optimistic-turing464a55/mnt/worldquant/.claude/skills/wq-challenge-gold-week/scripts')
from wq_common import BrainSession, BASE, POLL_INTERVAL, get_alpha, append_jsonl, mark_tried, load_tried
from pathlib import Path

# D2 基线: rank(group_neutralize(ts_mean(iv_call-iv_put, 20) * rank(op_inc/cap), industry))

EXPERIMENTS = [
    # G1: 换 IV 信号源,平台内置 skew
    ("G1_platform_skew",
     "rank(group_neutralize(ts_mean(implied_volatility_mean_skew_120, 20) * rank(operating_income/cap), industry))",
     None),

    # G2: 加第三维 rank(historical_volatility_60) — 重现 1YO6QwaM 的三元思想
    ("G2_triple_with_hv",
     "rank(group_neutralize(ts_mean(implied_volatility_call_120 - implied_volatility_put_120, 20) * rank(operating_income/cap) * rank(historical_volatility_60), industry))",
     None),

    # G3: D2 表达式不变,只改 truncation 0.05 → 0.02
    ("G3_tight_truncation",
     "rank(group_neutralize(ts_mean(implied_volatility_call_120 - implied_volatility_put_120, 20) * rank(operating_income/cap), industry))",
     {"truncation": 0.02}),

    # G4: 双层中性化 — 先 cap bucket,再 industry
    ("G4_double_neutralize",
     "rank(group_neutralize(group_neutralize(ts_mean(implied_volatility_call_120 - implied_volatility_put_120, 20) * rank(operating_income/cap), bucket(rank(cap), range=\"0.1,1,0.1\")), industry))",
     None),
]

BASE_SETTINGS = {
    "instrumentType": "EQUITY", "region": "USA", "universe": "TOP3000",
    "delay": 1, "decay": 4,
    "neutralization": "INDUSTRY", "truncation": 0.05,
    "pasteurization": "ON", "unitHandling": "VERIFY",
    "nanHandling": "OFF", "language": "FASTEXPR", "visualization": False,
}
def settings_for(override):
    if override is None: return BASE_SETTINGS
    return {**BASE_SETTINGS, **override}

RESULT_PATH = Path("/sessions/kind-optimistic-turing464a55/mnt/worldquant/wq_workspace/day2_G_results.jsonl")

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
queue = []
for name, expr, override in EXPERIMENTS:
    key = f"{expr}|{override}"
    if key not in tried:
        queue.append((name, expr, override, key))
print(f"Day2 G 本次新跑 {len(queue)} 条")

inflight=[]
try:
    while queue or inflight:
        while queue and len(inflight) < 2:
            name, expr, override, key = queue.pop(0)
            s = settings_for(override)
            print(f"\n[launch] {name}  truncation={s['truncation']}")
            print(f"         {expr[:250]}")
            mark_tried(key)
            loc = launch(bs, expr, s)
            if loc: inflight.append({"name":name,"expr":expr,"override":override,"loc":loc,"started":time.time()})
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
                append_jsonl(RESULT_PATH, {"name": job["name"], "alpha_id": aid, "expression": job["expr"],
                    "override": str(job["override"]), **summary, "created_at": time.strftime("%Y-%m-%d %H:%M:%S")})
            elif s in ("FAIL","ERROR"):
                inflight.remove(job); print(f"  ✗ {job['name']} 失败: {str(data)[:180]}")
            elif time.time() - job["started"] > 900:
                inflight.remove(job); print(f"  ⏱ {job['name']} 超时")
except KeyboardInterrupt:
    print("[中断]")
print("\n==== Day2 G 完成 ====  →", RESULT_PATH)
