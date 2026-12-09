#!/usr/bin/env python3
"""Day 2 D 系列:C1 Sharpe 1.56 真信号确认,就卡 Fitness 0.60 因 turnover 0.39 太高。
4 种降 turnover 工具对照,看哪种在保 Sharpe 的前提下压 turnover 最猛。"""
import sys, time
sys.path.insert(0, '/sessions/kind-optimistic-turing464a55/mnt/worldquant/.claude/skills/wq-challenge-gold-week/scripts')
from wq_common import BrainSession, BASE, POLL_INTERVAL, get_alpha, append_jsonl, mark_tried, load_tried
from pathlib import Path

C1_BASE = "(implied_volatility_call_120 - implied_volatility_put_120) * rank(operating_income/cap)"

# (name, expr, decay_override)
EXPERIMENTS = [
    # D1: C1 外层包 ts_mean(5) — 5 日平均,最温和的 turnover 杀手
    ("D1_outer_tsmean5",
     f"ts_mean(rank(group_neutralize({C1_BASE}, industry)), 5)",
     None),

    # D2: 内层 IV skew 部分先 ts_mean(20),让快信号变慢
    ("D2_inner_smooth_iv",
     f"rank(group_neutralize(ts_mean(implied_volatility_call_120 - implied_volatility_put_120, 20) * rank(operating_income/cap), industry))",
     None),

    # D3: Settings 层加大 decay 从 4 到 20
    ("D3_decay20",
     f"rank(group_neutralize({C1_BASE}, industry))",
     20),

    # D4: 换更长窗口 IV skew (720 日而非 120 日) — 慢基本面 × 慢期权
    ("D4_longer_iv_window",
     "rank(group_neutralize((implied_volatility_call_720 - implied_volatility_put_720) * rank(operating_income/cap), industry))",
     None),
]

BASE_SETTINGS = {
    "instrumentType": "EQUITY", "region": "USA", "universe": "TOP3000",
    "delay": 1, "decay": 4,
    "neutralization": "INDUSTRY", "truncation": 0.05,
    "pasteurization": "ON", "unitHandling": "VERIFY",
    "nanHandling": "OFF", "language": "FASTEXPR", "visualization": False,
}

RESULT_PATH = Path("/sessions/kind-optimistic-turing464a55/mnt/worldquant/wq_workspace/day2_D_results.jsonl")

def settings_for(decay_override):
    if decay_override is None: return BASE_SETTINGS
    return {**BASE_SETTINGS, "decay": decay_override}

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
# key = expr|decay 去重
queue = []
for name, expr, decay in EXPERIMENTS:
    key = f"{expr}|decay={decay or 4}"
    if key not in tried:
        queue.append((name, expr, decay, key))
print(f"Day2 D 系列本次新跑 {len(queue)} 条")

inflight=[]
try:
    while queue or inflight:
        while queue and len(inflight) < 2:
            name, expr, decay, key = queue.pop(0)
            s = settings_for(decay)
            print(f"\n[launch] {name}  decay={s['decay']}")
            print(f"         {expr[:200]}")
            mark_tried(key)
            loc = launch(bs, expr, s)
            if loc: inflight.append({"name":name,"expr":expr,"decay":decay,"loc":loc,"started":time.time()})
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
                append_jsonl(RESULT_PATH, {"name": job["name"], "alpha_id": aid,
                    "expression": job["expr"], "decay": job["decay"],
                    **summary, "created_at": time.strftime("%Y-%m-%d %H:%M:%S")})
            elif s in ("FAIL","ERROR"):
                inflight.remove(job); print(f"  ✗ {job['name']} 失败")
            elif time.time() - job["started"] > 900:
                inflight.remove(job); print(f"  ⏱ {job['name']} 超时")
except KeyboardInterrupt:
    print("[中断]")
print("\n==== Day2 D 完成 ====  →", RESULT_PATH)
