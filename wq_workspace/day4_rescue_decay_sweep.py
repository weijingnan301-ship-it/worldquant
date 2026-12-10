#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
day4_rescue_decay_sweep.py —— R3 公式不变,只扫 settings.decay(5/10/15);
若三档都救不回目标,顺带跑 R5(乘法前先对量能比值做 5 日 ts_mean 平滑,decay 仍是 0)。

R3 原表达式(完全不动,只改 settings.decay):
  trade_when(rank(implied_volatility_call_120) > 0.3,
             group_rank(ts_rank(earnings_per_share_average / close, 252), subindustry)
             * rank(volume / ts_mean(volume, 20)),
             0)
  —— LLEGVeZ2 在 decay=0 时:test.sharpe=+0.60  turnover=0.472  fitness=0.63(FAIL)

R5(额外加一道):乘法前先把量能比值过 5 日 ts_mean 平滑,decay 仍用 baseline 的 0,
目的是把"降频"这件事挪到信号层而不是平台 decay 层,看是否比单纯调 decay 更干净:
  trade_when(rank(implied_volatility_call_120) > 0.3,
             group_rank(ts_rank(earnings_per_share_average / close, 252), subindustry)
             * rank(ts_mean(volume / ts_mean(volume, 20), 5)),
             0)

目标(用户给的三条,R5 额外看 corr 作为参考):
  test.sharpe > 0.3   turnover < 0.2   fitness > 1.2   (max_corr_vs_active < 0.70 仅供参考)

只做 POST /simulations(mine.py 同款动作),不碰 /submit /check。settings 其余字段
与 e7N376LJ baseline 完全一致。

用法:
    set -a && . ./wq.env && set +a
    python3 wq_workspace/day4_rescue_decay_sweep.py
结果落盘(追加):wq_workspace/day4_rescue_results.jsonl
"""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

sys.path.insert(0, str(HERE))
from day3_sentiment_mine import BrainSession  # noqa: E402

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

BASE_SETTINGS = {
    "instrumentType": "EQUITY",
    "region": "USA",
    "universe": "TOP3000",
    "delay": 1,
    "decay": 0,   # 会按变体覆盖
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

R3_EXPR = (
    "trade_when(rank(implied_volatility_call_120) > 0.3, "
    "group_rank(ts_rank(earnings_per_share_average / close, 252), subindustry) "
    "* rank(volume / ts_mean(volume, 20)), 0)"
)
R5_EXPR = (
    "trade_when(rank(implied_volatility_call_120) > 0.3, "
    "group_rank(ts_rank(earnings_per_share_average / close, 252), subindustry) "
    "* rank(ts_mean(volume / ts_mean(volume, 20), 5)), 0)"
)

# (变体名, 表达式, decay 覆盖值)
JOBS = [
    ("R3_decay5", R3_EXPR, 5),
    ("R3_decay10", R3_EXPR, 10),
    ("R3_decay15", R3_EXPR, 15),
    ("R5_signal_smooth_decay0", R5_EXPR, 0),
]

SIM_TIMEOUT = 1800
RESULTS_PATH = HERE / "day4_rescue_results.jsonl"


def sim_payload(expr, decay):
    settings = dict(BASE_SETTINGS)
    settings["decay"] = decay
    return {"type": "REGULAR", "settings": settings, "regular": expr}


def launch(bs, expr, decay):
    r = bs.post(f"{BASE}/simulations", json=sim_payload(expr, decay))
    loc = r.headers.get("Location")
    if r.status_code in (200, 201) and loc:
        return loc
    print(f"  [提交失败] HTTP {r.status_code}: {r.text[:300]}")
    return None


def fmt(v):
    return f"{v:.4f}" if isinstance(v, (int, float)) else "N/A"


def meets_goal(e):
    test_sharpe = (e.get("test") or {}).get("sharpe")
    turnover = (e.get("is") or {}).get("turnover")
    fitness = (e.get("is") or {}).get("fitness")
    return (isinstance(test_sharpe, (int, float)) and test_sharpe > 0.3
            and isinstance(turnover, (int, float)) and turnover < 0.2
            and isinstance(fitness, (int, float)) and fitness > 1.2
            and not e.get("failed_checks"))


def main():
    bs = BrainSession()

    print("[0] 拉 ACTIVE 列表 + PnL,作自相关基准(仅供参考)…")
    actives = paginate(bs, f"{BASE}/users/self/alphas", params={"status": "ACTIVE"})
    active_returns = {}
    for a in actives:
        aid = a["id"]
        rets = get_daily_returns(bs, aid)
        if rets:
            active_returns[aid] = rets
    print(f"    ACTIVE {len(actives)} 个,拉到 PnL {len(active_returns)} 个: {list(active_returns)}")

    queue = list(JOBS)
    inflight = []
    results = {}

    while queue or inflight:
        while queue and len(inflight) < MAX_CONCURRENCY:
            name, expr, decay = queue.pop(0)
            print(f"\n[启动] {name} (decay={decay})\n       {expr}")
            loc = launch(bs, expr, decay)
            if loc:
                inflight.append({"name": name, "expr": expr, "decay": decay,
                                  "loc": loc, "started": time.time()})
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
                    "decay_setting": job["decay"],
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

    print("\n" + "=" * 90)
    print("汇总(目标:test.sharpe > 0.3,turnover < 0.2,fitness > 1.2)")
    print("参照:R3@decay0 test.sharpe=+0.60 turnover=0.472 fitness=0.63(FAIL)  |  "
          "baseline test.sharpe=-0.82 turnover=0.137 fitness=1.40")
    print("=" * 90)
    any_pass = False
    for name, _, decay in JOBS:
        e = results.get(name, {})
        if "error" in e:
            print(f"  {name}: 失败 — {e['error']}")
            continue
        ok = meets_goal(e)
        any_pass = any_pass or ok
        tag = "PASS" if ok else "WATCH"
        test_sharpe = (e.get("test") or {}).get("sharpe")
        turnover = (e.get("is") or {}).get("turnover")
        fitness = (e.get("is") or {}).get("fitness")
        mc = e.get("max_corr_vs_active")
        print(f"  [{tag}] {name}  alpha={e.get('alpha_id')}  grade={e.get('grade')}  "
              f"test.sharpe={fmt(test_sharpe)}  turnover={fmt(turnover)}  fitness={fmt(fitness)}  "
              f"max_corr={fmt(mc)}  fails={e.get('failed_checks') or 'none'}")
    print(f"\n详情见 {RESULTS_PATH}")
    print("命中目标:" + ("有变体达标!" if any_pass else "本轮没有变体同时满足三条目标。"))


if __name__ == "__main__":
    main()
