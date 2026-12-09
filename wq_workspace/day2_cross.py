#!/usr/bin/env python3
"""Day 2 期权 × 基本面交叉实验。
策略:非线性组合 — 期权信号 × 基本面权重。
假设:单独期权不行、单独基本面能到 Sharpe 1.66,两者相乘可能 >1.8。"""
import sys, time
sys.path.insert(0, '/sessions/kind-optimistic-turing464a55/mnt/worldquant/.claude/skills/wq-challenge-gold-week/scripts')
from wq_common import BrainSession, BASE, POLL_INTERVAL, get_alpha, append_jsonl, mark_tried, load_tried
from pathlib import Path

EXPERIMENTS = [
    # C1: IV skew × 价值(operating_income/cap)
    # 假设:高价值 + 市场恐慌(put IV 高)= 极强反向买点
    ("C1_ivskew_x_opinc_cap",
     "rank(group_neutralize("
       "(implied_volatility_call_120 - implied_volatility_put_120) * rank(operating_income/cap), "
       "industry))"),

    # C2: IV skew × EBITDA/EV
    # 对照 C1,只换基本面因子
    ("C2_ivskew_x_ebitda_ev",
     "rank(group_neutralize("
       "(implied_volatility_call_120 - implied_volatility_put_120) * rank(ebitda/enterprise_value), "
       "industry))"),

    # C3: 基本面主信号(Day 1 赢家)× 低 IV 过滤(避开高波动名)
    # 假设:在 Day 1 赢家基础上,再剔掉高波动股,质量更高
    ("C3_opinc_cap_x_low_iv",
     "rank(group_neutralize("
       "ts_rank(operating_income/cap, 252) * (1 - rank(implied_volatility_mean_60)), "
       "industry))"),

    # C4: PCR 变化率 × 价值
    # 动态版本 — 情绪在变化中,叠加价值
    ("C4_pcr_delta_x_value",
     "rank(group_neutralize("
       "(-1 * ts_delta(pcr_oi_30, 60)) * rank(operating_income/cap), "
       "industry))"),
]

SETTINGS = {
    "instrumentType": "EQUITY", "region": "USA", "universe": "TOP3000",
    "delay": 1, "decay": 4,
    "neutralization": "INDUSTRY", "truncation": 0.05,
    "pasteurization": "ON", "unitHandling": "VERIFY",
    "nanHandling": "OFF", "language": "FASTEXPR", "visualization": False,
}

RESULT_PATH = Path("/sessions/kind-optimistic-turing464a55/mnt/worldquant/wq_workspace/day2_cross_results.jsonl")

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
print(f"Day2 交叉本次新跑 {len(queue)} 条")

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
                print(f"      Long={summary['longCount']}  Short={summary['shortCount']}")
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
print("\n==== Day2 交叉完成 ====  →", RESULT_PATH)
