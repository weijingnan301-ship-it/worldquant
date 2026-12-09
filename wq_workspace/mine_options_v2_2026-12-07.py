#!/usr/bin/env python3
"""Day 1 下午 V2:保留 1YO6QwaM 的真信号结构,只修 CONCENTRATED_WEIGHT。

V1 失败教训:简单 group_rank(ts_rank(单字段, 252), group) 从期权字段取不到信号。
V2 转向:用户原始 (iv_call - iv_put) * rank(hv) 结构 Sharpe 2.23,真信号存在。
只做最小改造:外层包 rank + 平台 settings 加固 truncation/neutralization。
"""
import sys, time, json
sys.path.insert(0, '/sessions/kind-optimistic-turing464a55/mnt/worldquant/.claude/skills/wq-challenge-gold-week/scripts')
from wq_common import BrainSession, BASE, POLL_INTERVAL, get_alpha, append_jsonl, mark_tried, load_tried
from pathlib import Path

# 三条变体,核心都是 (iv_call - iv_put) * rank(hv) + 外层 rank
CANDIDATES = [
    # V1: 原结构 + 外层 rank。最小改动。
    ("V1_rank_wrap",
     "rank(group_neutralize("
       "(implied_volatility_call_120 - implied_volatility_put_120) * rank(historical_volatility_120), "
       "bucket(rank(cap), range=\"0.1,1,0.1\")"
     "))"),
    # V2: 用 industry 分组而非 cap bucket,更稳
    ("V2_industry_neutral",
     "rank(group_neutralize("
       "(implied_volatility_call_120 - implied_volatility_put_120) * rank(historical_volatility_120), "
       "industry"
     "))"),
    # V3: 比值形式 (put/call - 1) 代替差,数值更稳,不容易出极值
    ("V3_ratio_form",
     "rank(group_neutralize("
       "(implied_volatility_put_120 / implied_volatility_call_120 - 1) * rank(historical_volatility_120), "
       "industry"
     "))"),
]

# 平台 settings 层也加固:原来是 NONE/0.08,改 INDUSTRY/0.05
SETTINGS = {
    "instrumentType": "EQUITY", "region": "USA", "universe": "TOP3000",
    "delay": 1, "decay": 4,
    "neutralization": "INDUSTRY",
    "truncation": 0.05,
    "pasteurization": "ON", "unitHandling": "VERIFY",
    "nanHandling": "OFF", "language": "FASTEXPR", "visualization": False,
}

RESULT_PATH = Path("/sessions/kind-optimistic-turing464a55/mnt/worldquant/wq_workspace/options_v2_results.jsonl")

def launch(bs, expr):
    r = bs.post(f"{BASE}/simulations", json={"type":"REGULAR","settings":SETTINGS,"regular":expr})
    return r.headers.get("Location") if r.status_code in (200,201) else None

def summarize(alpha):
    is_ = alpha.get("is") or {}
    checks = {c["name"]: (c.get("result"), c.get("value"), c.get("limit"), c.get("date")) for c in is_.get("checks") or []}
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

def safe_get(bs, url, tries=3):
    for i in range(tries):
        try:
            return bs.get(url)
        except Exception as e:
            print(f"  [重试 {i+1}] {type(e).__name__}: {str(e)[:80]}")
            time.sleep(10)
    return None

bs = BrainSession()
tried = load_tried()
queue = [(n,e) for n,e in CANDIDATES if e not in tried]
print(f"V2 本次新跑 {len(queue)} 条")

inflight = []
try:
    while queue or inflight:
        while queue and len(inflight) < 2:
            name, expr = queue.pop(0)
            print(f"\n[launch] {name}")
            print(f"         {expr[:150]}{'...' if len(expr)>150 else ''}")
            mark_tried(expr)
            loc = launch(bs, expr)
            if loc:
                inflight.append({"name":name, "expr":expr, "loc":loc, "started":time.time()})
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
                print(f"  ✓ {job['name']}  alpha={aid}")
                print(f"      Sharpe={summary['sharpe']}  Fitness={summary['fitness']}  Turnover={summary['turnover']}")
                print(f"      Returns={summary['returns']}  Longs={summary['longCount']}  Shorts={summary['shortCount']}")
                for cn, (r_, v_, l_, d_) in summary["checks"].items():
                    flag = "✓" if r_=="PASS" else ("✗" if r_=="FAIL" else "…")
                    extra = f" date={d_}" if d_ else ""
                    print(f"      {flag} {cn:25s} {r_:8s} value={v_} limit={l_}{extra}")
                entry = {"name": job["name"], "alpha_id": aid, "expression": job["expr"], **summary,
                         "created_at": time.strftime("%Y-%m-%d %H:%M:%S")}
                append_jsonl(RESULT_PATH, entry)
            elif s in ("FAIL","ERROR"):
                inflight.remove(job)
                print(f"  ✗ {job['name']} 回测失败")
            elif time.time() - job["started"] > 900:
                inflight.remove(job)
                print(f"  ⏱ {job['name']} 超时")
except KeyboardInterrupt:
    print("[中断] 已落盘 →", RESULT_PATH)

print("\n==== V2 完成 ====  结果:", RESULT_PATH)
