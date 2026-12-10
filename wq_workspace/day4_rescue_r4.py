#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
day4_rescue_r4.py —— R4 离散门控两个变体:把 R3 的连续量能乘子换成 trade_when 里的离散门控条件

背景:R3 (LLEGVeZ2) 用 `* rank(volume/ts_mean(volume,20))` 连续乘子把 test 期 Sharpe 救正
(+0.60),但换手从 0.137 炸到 0.472,Fitness 从 1.4 掉到 0.63,FAIL LOW_FITNESS。
R4 改成把量能项挪进 trade_when 的门控条件(离散 0/1,不逐日重新加权核心信号的大小),
核心信号本身保持不变,理论上应该能大幅收敛换手。

两个变体:
  R4       trade_when(and(rank(implied_volatility_call_120) > 0.3,
                          rank(volume / ts_mean(volume, 20)) > 0.5),
                       group_rank(ts_rank(earnings_per_share_average / close, 252), subindustry), 0)
  R4_smooth 同上,但量能比值先过 ts_decay_linear(., 5) 平滑再 rank>0.5

注意:FASTEXPR 在本账号武器库里没有 `&&` 这个 infix 运算符(arsenal_usa.json 的 Logical 类别
只有 `and(input1, input2)` / `or(input1, input2)` 这种函数式写法),用户原话里的 `&&` 已经换成
`and(...)`。

settings 与 e7N376LJ baseline / day4_rescue_variants.py 完全一致,只改 regular 表达式。
只做 POST /simulations(与 mine.py 同款动作,不是 /submit 也不是 /check)。

用法:
    set -a && . ./wq.env && set +a
    python3 wq_workspace/day4_rescue_r4.py
结果落盘(追加):wq_workspace/day4_rescue_results.jsonl
"""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

sys.path.insert(0, str(HERE))
from day3_sentiment_mine import BrainSession  # noqa: E402  (跨境链路加固过的子类)

sys.path.insert(0, str(HERE.parent / ".claude" / "skills" / "wq-challenge-gold-week" / "scripts"))
from wq_common import (  # noqa: E402
    BASE,
    MAX_CONCURRENCY,
    POLL_INTERVAL,
    get_alpha,
    paginate,
    get_daily_returns,
    pearson,
)

BASELINE_ID = "e7N376LJ"

SETTINGS = {
    "instrumentType": "EQUITY",
    "region": "USA",
    "universe": "TOP3000",
    "delay": 1,
    "decay": 0,
    "neutralization": "MARKET",
    "truncation": 0.08,
    "pasteurization": "ON",
    "unitHandling": "VERIFY",
    "nanHandling": "OFF",
    "maxTrade": "OFF",
    "maxPosition": "OFF",
    "language": "FASTEXPR",
    "visualization": False,
    "startDate": "2019-01-01",
    "endDate": "2023-12-31",
    "testPeriod": "P1Y",
    "simulationMode": "FULL",
}

CORE = "group_rank(ts_rank(earnings_per_share_average / close, 252), subindustry)"
IV_GATE = "rank(implied_volatility_call_120) > 0.3"

VARIANTS = {
    "R4_discrete_gate": (
        f"trade_when(and({IV_GATE}, rank(volume / ts_mean(volume, 20)) > 0.5), {CORE}, 0)"
    ),
    "R4_smooth_gate": (
        f"trade_when(and({IV_GATE}, "
        f"rank(ts_decay_linear(volume / ts_mean(volume, 20), 5)) > 0.5), {CORE}, 0)"
    ),
}

SIM_TIMEOUT = 1800
RESULTS_PATH = HERE / "day4_rescue_results.jsonl"


def sim_payload(expr):
    return {"type": "REGULAR", "settings": SETTINGS, "regular": expr}


def launch(bs, expr):
    r = bs.post(f"{BASE}/simulations", json=sim_payload(expr))
    loc = r.headers.get("Location")
    if r.status_code in (200, 201) and loc:
        return loc
    print(f"  [提交失败] HTTP {r.status_code}: {r.text[:300]}")
    return None


def fmt(v):
    return f"{v:.4f}" if isinstance(v, (int, float)) else "N/A"


def main():
    bs = BrainSession()

    print("[0] 拉 ACTIVE 列表 + PnL,作自相关基准 …")
    actives = paginate(bs, f"{BASE}/users/self/alphas", params={"status": "ACTIVE"})
    active_returns = {}
    for a in actives:
        aid = a["id"]
        rets = get_daily_returns(bs, aid)
        if rets:
            active_returns[aid] = rets
    print(f"    ACTIVE {len(actives)} 个,拉到 PnL {len(active_returns)} 个: {list(active_returns)}")

    queue = list(VARIANTS.items())
    inflight = []
    results = {}

    while queue or inflight:
        while queue and len(inflight) < MAX_CONCURRENCY:
            name, expr = queue.pop(0)
            print(f"\n[启动] {name}\n       {expr}")
            loc = launch(bs, expr)
            if loc:
                inflight.append({"name": name, "expr": expr, "loc": loc, "started": time.time()})
            else:
                results[name] = {"error": "launch_failed"}

        if not inflight:
            continue
        time.sleep(POLL_INTERVAL)

        for job in inflight[:]:
            r = bs.get(job["loc"])
            data = r.json() if r.status_code == 200 and r.text.strip() else {}
            status = data.get("status", "")
            elapsed = time.time() - job["started"]

            if status in ("COMPLETE", "WARNING"):
                inflight.remove(job)
                alpha_id = data.get("alpha")
                alpha = get_alpha(bs, alpha_id) if alpha_id else {}
                is_ = alpha.get("is") or {}
                train = alpha.get("train") or {}
                test = alpha.get("test") or {}
                checks = is_.get("checks") or []
                fails = sorted({c.get("name") for c in checks if c.get("result") == "FAIL"})
                rets = get_daily_returns(bs, alpha_id) if alpha_id else None
                corr_rows = {}
                if rets:
                    for aid, arets in active_returns.items():
                        c = pearson(rets, arets)
                        corr_rows[aid] = round(c, 4)
                max_corr = max((abs(c) for c in corr_rows.values()), default=0.0)
                entry = {
                    "variant": job["name"],
                    "alpha_id": alpha_id,
                    "expression": job["expr"],
                    "sim_status": status,
                    "grade": alpha.get("grade"),
                    "is": {k: is_.get(k) for k in
                           ("sharpe", "fitness", "turnover", "returns", "drawdown", "margin")},
                    "train": {k: train.get(k) for k in ("sharpe", "fitness", "returns")},
                    "test": {k: test.get(k) for k in ("sharpe", "fitness", "returns")},
                    "failed_checks": fails,
                    "corr_vs_active": corr_rows,
                    "max_corr_vs_active": round(max_corr, 4),
                    "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                results[job["name"]] = entry
                with RESULTS_PATH.open("a", encoding="utf-8") as fp:
                    fp.write(json.dumps(entry, ensure_ascii=False) + "\n")
                print(f"  [{job['name']}] alpha={alpha_id}  grade={entry['grade']}  "
                      f"IS Sharpe={fmt(is_.get('sharpe'))} Fitness={fmt(is_.get('fitness'))} "
                      f"Turnover={fmt(is_.get('turnover'))}  "
                      f"| train.sharpe={fmt(train.get('sharpe'))}  test.sharpe={fmt(test.get('sharpe'))}  "
                      f"| max_corr_vs_active={max_corr:.4f}  fails={fails or 'none'}")
            elif status in ("FAIL", "ERROR"):
                inflight.remove(job)
                msg = data.get("message") or str(data)[:200]
                print(f"  [失败] {job['name']}: {msg}")
                results[job["name"]] = {"error": msg}
            elif elapsed > SIM_TIMEOUT:
                inflight.remove(job)
                print(f"  [超时放弃] {job['name']} (>{SIM_TIMEOUT}s)")
                results[job["name"]] = {"error": "timeout"}

    print("\n" + "=" * 86)
    print("汇总(目标:test.sharpe > +0.3,turnover < 0.15,fitness 回到 > 1.2,max_corr < 0.70)")
    print("参照:baseline e7N376LJ test.sharpe=-0.82 turnover=0.137 fitness=1.40  |  "
          "R3 连续乘子 test.sharpe=+0.60 turnover=0.472 fitness=0.63(FAIL)")
    print("=" * 86)
    for name in VARIANTS:
        e = results.get(name, {})
        if "error" in e:
            print(f"  {name}: 失败 — {e['error']}")
            continue
        test_sharpe = (e.get("test") or {}).get("sharpe")
        turnover = (e.get("is") or {}).get("turnover")
        fitness = (e.get("is") or {}).get("fitness")
        mc = e.get("max_corr_vs_active")
        ok = (isinstance(test_sharpe, (int, float)) and test_sharpe > 0.3
              and isinstance(turnover, (int, float)) and turnover < 0.15
              and isinstance(fitness, (int, float)) and fitness > 1.2
              and isinstance(mc, (int, float)) and mc < 0.70
              and not e.get("failed_checks"))
        tag = "PASS" if ok else "WATCH"
        print(f"  [{tag}] {name}  alpha={e.get('alpha_id')}  grade={e.get('grade')}  "
              f"test.sharpe={fmt(test_sharpe)}  turnover={fmt(turnover)}  fitness={fmt(fitness)}  "
              f"max_corr={fmt(mc)}  fails={e.get('failed_checks') or 'none'}")
    print(f"\n详情见 {RESULTS_PATH}")


if __name__ == "__main__":
    main()
