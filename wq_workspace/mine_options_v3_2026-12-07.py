#!/usr/bin/env python3
"""V3: 保留 V1/V2 的信号方向(Sharpe 已过),加平滑降 turnover 救 Fitness。
V1 turnover 39% Fitness 0.61 → 目标 turnover <20% Fitness >1.0。
"""
import sys, time
sys.path.insert(0, '/sessions/kind-optimistic-turing464a55/mnt/worldquant/.claude/skills/wq-challenge-gold-week/scripts')
from wq_common import BrainSession, BASE, POLL_INTERVAL, get_alpha, append_jsonl, mark_tried, load_tried
from pathlib import Path

CANDIDATES = [
    # V4: ts_decay_linear 对信号加权平滑,20 日半衰
    ("V4_decay_linear",
     "rank(group_neutralize("
       "ts_decay_linear((implied_volatility_call_120 - implied_volatility_put_120) * rank(historical_volatility_120), 20), "
       "industry"
     "))"),
    # V5: 外层再加 ts_mean 5 日,进一步平滑
    ("V5_outer_smooth",
     "ts_mean(rank(group_neutralize("
       "(implied_volatility_call_120 - implied_volatility_put_120) * rank(historical_volatility_120), "
       "industry)), 5)"),
    # V6: V2 + settings 层加大 decay 到 10 (下面 SETTINGS 覆盖)
    ("V6_decay10_settings",
     "rank(group_neutralize("
       "(implied_volatility_call_120 - implied_volatility_put_120) * rank(historical_volatility_120), "
       "industry))"),
]

# V4/V5 用默认 decay=4;V6 单独跑需要 decay=10 — 分两批
SETTINGS_BASE = {
    "instrumentType": "EQUITY", "region": "USA", "universe": "TOP3000",
    "delay": 1, "decay": 4,
    "neutralization": "INDUSTRY", "truncation": 0.05,
    "pasteurization": "ON", "unitHandling": "VERIFY",
    "nanHandling": "OFF", "language": "FASTEXPR", "visualization": False,
}
SETTINGS_V6 = {**SETTINGS_BASE, "decay": 10}

def settings_for(name):
    return SETTINGS_V6 if name == "V6_decay10_settings" else SETTINGS_BASE

RESULT_PATH = Path("/sessions/kind-optimistic-turing464a55/mnt/worldquant/wq_workspace/options_v3_results.jsonl")

def launch(bs, expr, settings):
    r = bs.post(f"{BASE}/simulations", json={"type":"REGULAR","settings":settings,"regular":expr})
    return r.headers.get("Location") if r.status_code in (200,201) else None

def summarize(alpha):
    is_ = alpha.get("is") or {}
    checks = {c["name"]: (c.get("result"), c.get("value"), c.get("limit"), c.get("date")) for c in is_.get("checks") or []}
    return {k: is_.get(k) for k in ("sharpe","fitness","returns","turnover","margin","longCount","shortCount")} | {"checks": checks}

def safe_get(bs, url, tries=3):
    for i in range(tries):
        try: return bs.get(url)
        except Exception as e:
            print(f"  [重试 {i+1}] {type(e).__name__}"); time.sleep(10)
    return None

bs = BrainSession()
tried = load_tried()
queue = [(n,e) for n,e in CANDIDATES if e not in tried]
print(f"V3 本次新跑 {len(queue)} 条")
inflight=[]
try:
    while queue or inflight:
        while queue and len(inflight) < 2:
            name, expr = queue.pop(0)
            print(f"\n[launch] {name} (decay={settings_for(name)['decay']})")
            mark_tried(expr)
            loc = launch(bs, expr, settings_for(name))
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
                print(f"      Sharpe={summary['sharpe']}  Fitness={summary['fitness']}  Turnover={summary['turnover']}  Returns={summary['returns']}")
                for cn, (r_, v_, l_, d_) in summary["checks"].items():
                    flag = "✓" if r_=="PASS" else ("✗" if r_=="FAIL" else "…")
                    extra = f" date={d_}" if d_ else ""
                    print(f"      {flag} {cn:25s} {r_:8s} value={v_} limit={l_}{extra}")
                append_jsonl(RESULT_PATH, {"name": job["name"], "alpha_id": aid, "expression": job["expr"], **summary, "created_at": time.strftime("%Y-%m-%d %H:%M:%S")})
            elif s in ("FAIL","ERROR"):
                inflight.remove(job); print(f"  ✗ {job['name']} 失败")
            elif time.time() - job["started"] > 900:
                inflight.remove(job); print(f"  ⏱ {job['name']} 超时")
except KeyboardInterrupt:
    print("[中断]")
print("\n==== V3 完成 ====  →", RESULT_PATH)
