#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
day4_rescue_variants.py —— e7N376LJ 三个"抢救"变体的批量回测 + train/test 对比 + 对 ACTIVE 自相关估算

背景:baseline e7N376LJ 的 is 汇总指标(Sharpe 1.89 / Fitness 1.4)看着过关,但 train/test 拆分里
test 期(startDate 2022-12-31,约 2023 全年)Sharpe -0.82、收益 -2.11%,完全翻车,is 的 1.89 是被
train 期 2.34 拉起来的平均值。用户诊断为"2023 科技股抽血纯基本面因子",要求跑三个变体看能不能把
test 期 Sharpe 救回正,同时保住对 ACTIVE 集合的自相关 < 0.70。

三个变体(与 baseline 共享除 regular 外全部 settings,保证对照干净,只改表达式这一个变量):
  R1_industry_w120  分组 subindustry→industry,窗口 252→120
  R2_denom_cap       分母 close→cap(earnings_per_share_average / cap)
  R3_volume_gate     乘上量能项 * rank(volume / ts_mean(volume, 20)),gate 仍 >0.3

本脚本只做 POST /simulations 回测(与 mine.py 同款动作,不是 /submit 也不是 /check)→ 读
is/train/test → 估算对 ACTIVE 集合的 Pearson 自相关。**不触碰 /submit、/check**;SELF_CORRELATION
的平台真实判定仍需用户在网页上点 Check Correlation。提交与否仍然只走 submit_daily.py 的人工 y/N。

用法:
    set -a && . ./wq.env && set +a
    python3 wq_workspace/day4_rescue_variants.py
结果落盘:wq_workspace/day4_rescue_results.jsonl(追加写,重跑不覆盖旧记录)
"""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

# 复用 day3_sentiment_mine.py 里针对跨太平洋链路加固过的 BrainSession 子类
# (Retry 适配器 + 网络异常退避 + (connect=15, read=120) 超时;见 memory [[wq-cross-border-transport]])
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

BASELINE_ID = "e7N376LJ"
BASELINE_EXPR = (
    "trade_when(rank(implied_volatility_call_120) > 0.3, "
    "group_rank(ts_rank(earnings_per_share_average / close, 252), subindustry), 0)"
)

# 2026-12-10 从 GET /alphas/e7N376LJ 原样拉下来的 settings。三个变体全部复用这份,
# 只换 regular 表达式这一个变量,保证 is/train/test 的差异只能来自表达式改动。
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

VARIANTS = {
    "R1_industry_w120": (
        "trade_when(rank(implied_volatility_call_120) > 0.3, "
        "group_rank(ts_rank(earnings_per_share_average / close, 120), industry), 0)"
    ),
    "R2_denom_cap": (
        "trade_when(rank(implied_volatility_call_120) > 0.3, "
        "group_rank(ts_rank(earnings_per_share_average / cap, 252), subindustry), 0)"
    ),
    "R3_volume_gate": (
        "trade_when(rank(implied_volatility_call_120) > 0.3, "
        "group_rank(ts_rank(earnings_per_share_average / close, 252), subindustry) "
        "* rank(volume / ts_mean(volume, 20)), 0)"
    ),
}

SIM_TIMEOUT = 1800  # 秒;与 day3_sentiment_mine 一致的宽松上限,避免合法长 sim 被误判超时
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
    inflight = []  # [{"name","expr","loc","started"}]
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
                    "corr_vs_active": corr_rows,
                    "max_corr_vs_active": round(max_corr, 4),
                    "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                results[job["name"]] = entry
                with RESULTS_PATH.open("a", encoding="utf-8") as fp:
                    fp.write(json.dumps(entry, ensure_ascii=False) + "\n")
                print(f"  [{job['name']}] alpha={alpha_id}  grade={entry['grade']}  "
                      f"IS Sharpe={fmt(is_.get('sharpe'))} Fitness={fmt(is_.get('fitness'))}  "
                      f"| train.sharpe={fmt(train.get('sharpe'))}  test.sharpe={fmt(test.get('sharpe'))}  "
                      f"| max_corr_vs_active={max_corr:.4f}")
            elif status in ("FAIL", "ERROR"):
                inflight.remove(job)
                msg = data.get("message") or str(data)[:200]
                print(f"  [失败] {job['name']}: {msg}")
                results[job["name"]] = {"error": msg}
            elif elapsed > SIM_TIMEOUT:
                inflight.remove(job)
                print(f"  [超时放弃] {job['name']} (>{SIM_TIMEOUT}s)")
                results[job["name"]] = {"error": "timeout"}

    print("\n" + "=" * 78)
    print(f"汇总对比(baseline {BASELINE_ID}: is.sharpe=1.89 train.sharpe=2.34 test.sharpe=-0.82)")
    print("目标:test.sharpe 转正 且 max_corr_vs_active < 0.70")
    print("=" * 78)
    for name in VARIANTS:
        e = results.get(name, {})
        if "error" in e:
            print(f"  {name}: 失败 — {e['error']}")
            continue
        test_sharpe = (e.get("test") or {}).get("sharpe")
        mc = e.get("max_corr_vs_active")
        ok_test = isinstance(test_sharpe, (int, float)) and test_sharpe > 0
        ok_corr = isinstance(mc, (int, float)) and mc < 0.70
        tag = "PASS" if (ok_test and ok_corr) else "WATCH"
        print(f"  [{tag}] {name}  alpha={e.get('alpha_id')}  grade={e.get('grade')}  "
              f"is.sharpe={fmt((e.get('is') or {}).get('sharpe'))}  "
              f"train.sharpe={fmt((e.get('train') or {}).get('sharpe'))}  "
              f"test.sharpe={fmt(test_sharpe)}  max_corr={fmt(mc)}")
    print(f"\n详情见 {RESULTS_PATH}")
    print("下一步:去平台打开对应 alpha id 人工复核 + 点 Check Correlation")
    print("(SELF_CORRELATION 以平台真实结果为准,这里只是估算排序用)。")
    print("仍然不自动提交 —— 提交只走 submit_daily.py 的逐个 y/N。")


if __name__ == "__main__":
    main()
