#!/usr/bin/env python3
"""Day 2 E 系列:D2 是明星(Sharpe 1.41 Fitness 0.88 Turn 0.07 CW✓),差 Sharpe 0.2 过 Fitness 门槛。
turnover 已 < 0.125 下限,再压 turnover 无用。只能推 Sharpe。
E 系列:4 条变体,每条试一种"推 Sharpe"的工具。"""
import sys, time
sys.path.insert(0, '/sessions/kind-optimistic-turing464a55/mnt/worldquant/.claude/skills/wq-challenge-gold-week/scripts')
from wq_common import BrainSession, BASE, POLL_INTERVAL, get_alpha, append_jsonl, mark_tried, load_tried
from pathlib import Path

# D2 基线:rank(group_neutralize(ts_mean(iv_call-iv_put, 20) * rank(operating_income/cap), industry))

EXPERIMENTS = [
    # E1: IV 平滑窗口 20 → 10,期望 Sharpe 回升(信号没被平太死)
    ("E1_iv_smooth10",
     "rank(group_neutralize(ts_mean(implied_volatility_call_120 - implied_volatility_put_120, 10) * rank(operating_income/cap), industry))"),

    # E2: D2 基础上,基本面部分改成 ts_rank(op_income/cap, 252)
    # 把慢 rank 换成慢 ts_rank — ts_rank 对时间序列更稳
    ("E2_tsrank_fundamental",
     "rank(group_neutralize(ts_mean(implied_volatility_call_120 - implied_volatility_put_120, 20) * ts_rank(operating_income/cap, 252), industry))"),

    # E3: 分组从 industry 换成 subindustry(更细)
    ("E3_subindustry",
     "rank(group_neutralize(ts_mean(implied_volatility_call_120 - implied_volatility_put_120, 20) * rank(operating_income/cap), subindustry))"),

    # E4: 换更稳的历史波动率 parkinson 代替 historical,恢复原始 1YO6QwaM 的三元结构
    # (iv_skew × op_inc_cap × parkinson_rank)
    ("E4_triple_product",
     "rank(group_neutralize(ts_mean(implied_volatility_call_120 - implied_volatility_put_120, 20) * rank(operating_income/cap) * rank(parkinson_volatility_60), industry))"),
]

SETTINGS = {
    "instrumentType": "EQUITY", "region": "USA", "universe": "TOP3000",
    "delay": 1, "decay": 4,
    "neutralization": "INDUSTRY", "truncation": 0.05,
    "pasteurization": "ON", "unitHandling": "VERIFY",
    "nanHandling": "OFF", "language": "FASTEXPR", "visualization": False,
}

RESULT_PATH = Path("/sessions/kind-optimistic-turing464a55/mnt/worldquant/wq_workspace/day2_E_results.jsonl")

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
print(f"Day2 E 系列本次新跑 {len(queue)} 条")

inflight=[]
try:
    while queue or inflight:
        while queue and len(inflight) < 2:
            name, expr = queue.pop(0)
            print(f"\n[launch] {name}")
            print(f"         {expr[:200]}")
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
                inflight.remove(job); print(f"  ✗ {job['name']} 失败")
            elif time.time() - job["started"] > 900:
                inflight.remove(job); print(f"  ⏱ {job['name']} 超时")
except KeyboardInterrupt:
    print("[中断]")
print("\n==== Day2 E 完成 ====  →", RESULT_PATH)
