#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
day3_sentiment_mine.py —— 情绪/新闻 alpha 批量回测 runner

架构:只写 orchestration 不重造轮子
- 公式 → day3_sentiment_formulas.enumerate_candidates()
- API / 认证 / 退避 → .claude/skills/wq-challenge-gold-week/scripts/wq_common
- 回测 payload / 并发 / 轮询 → 照搬 mine.py 的模式(K=2 并发,8 秒轮询,红线不碰)

CLI:
    python day3_sentiment_mine.py --dry-run                # 只打印表达式,不打 API
    python day3_sentiment_mine.py -f A --limit 10          # 只跑家族 A 前 10 条
    python day3_sentiment_mine.py -f ACD --limit 30        # 多家族混合,取前 30 条
    python day3_sentiment_mine.py --limit 20 --neutralization SUBINDUSTRY

红线(与 SKILL.md / wq_common.py 对齐):
- 严格 K=2 并发,不允许从命令行修改
- 轮询 8 秒,429 按 Retry-After 退避
- 本脚本**只回测、只打分**,不自动提交。过门槛的候选写入 day3_sentiment_results.jsonl,
  是否提交仍然必须走 submit_daily.py 的逐个 y/N 人工确认(用户红线:mine.py 过门槛 ≠ 可提交)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter

try:
    # urllib3 v2
    from urllib3.util.retry import Retry
except ImportError:  # pragma: no cover
    from urllib3.util import Retry  # type: ignore

# —— 路径处理:把 skill 的 scripts/ 塞进 sys.path,复用 wq_common ——
HERE = Path(__file__).resolve().parent                     # wq_workspace/
PROJECT = HERE.parent                                      # worldquant/
SKILL_SCRIPTS = PROJECT / ".claude" / "skills" / "wq-challenge-gold-week" / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

# 这些必须在 sys.path 调整之后才能 import
from wq_common import (                                    # noqa: E402
    ARSENAL_PATH,
    BASE,
    FITNESS_MIN,
    MAX_CONCURRENCY,
    POLL_INTERVAL,
    SHARPE_MIN,
    BrainSession as _BaseBrainSession,
    alpha_failed_checks,
    append_jsonl,
    ensure_workspace,
    get_alpha,
    load_tried,
    mark_tried,
)


# ---------------------------------------------------------------------------
# 跨境链路加固(2026-12-09 加,SSL UNEXPECTED_EOF 是 GFW 侧的常见故障签名)
#
# 原版 wq_common.BrainSession 只处理 429/401 这类 HTTP 状态码,不处理网络异常本身
# (ConnectionError / ReadTimeout / SSLError / ChunkedEncodingError 等)。
# 对我这种 163.com → api.worldquantbrain.com 的跨太平洋路径,这些异常会把整轮
# mining 直接杀掉,还会白白烧掉 inflight 里已经 mark_tried 的候选。
#
# 这里不去碰 .claude/skills/ 里的 upstream 源码(那是只读 cache),改成本地加固:
#   1. requests.Session 挂一个 Retry 适配器,TCP/TLS 层的重试平台自己扛掉
#   2. 外层包一次 RequestException 捕获,指数退避、有上限、不吞无限
#   3. 超时拆成 (connect=15, read=120)——短 connect 贴近真实握手时间,长 read 容忍
#      /simulations 返回体生成慢
# ---------------------------------------------------------------------------

_REQ_TIMEOUT = (15, 120)       # (connect, read) 秒
_NET_RETRY_MAX = 6             # 网络异常最多重试次数
_NET_RETRY_CAP = 60.0          # 单次退避上限(秒)


class BrainSession(_BaseBrainSession):
    """BaseBrainSession + Retry 适配器 + 网络异常退避。

    平台礼仪红线(POLL_INTERVAL / MAX_CONCURRENCY / 429 Retry-After)
    由父类继续负责,这里只在**它外面**再套一层网络级韧性。
    """

    def __init__(self):
        super().__init__()
        retry = Retry(
            total=5,
            connect=5,
            read=5,
            backoff_factor=2.0,                    # 1s, 2s, 4s, 8s, 16s …
            status_forcelist=[502, 503, 504],      # 429 仍交给父类按 Retry-After 处理
            allowed_methods=frozenset(["GET", "POST"]),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(
            max_retries=retry,
            pool_connections=4,
            pool_maxsize=4,
        )
        self.sess.mount("https://", adapter)
        self.sess.mount("http://", adapter)

    def request(self, method, url, **kw):
        kw.setdefault("timeout", _REQ_TIMEOUT)
        net_retry_left = _NET_RETRY_MAX
        while True:
            try:
                return super().request(method, url, **kw)
            except requests.RequestException as e:
                if net_retry_left <= 0:
                    raise
                wait = min(_NET_RETRY_CAP, 2.0 ** (_NET_RETRY_MAX - net_retry_left))
                print(f"  [网络抖动] {type(e).__name__}: {str(e)[:120]}"
                      f" —— {wait:.0f}s 后重试(剩 {net_retry_left} 次)")
                time.sleep(wait)
                net_retry_left -= 1
from day3_sentiment_formulas import (                      # noqa: E402
    ALL_FAMILIES,
    FAMILY_NAMES,
    enumerate_candidates,
)

# 结果文件(与 pool.jsonl 不同;这里收的是"本家族过门槛的回测结果",
# 是否入 pool / 是否提交还要另走 submit_daily.py 的审查流程)
RESULTS_PATH = HERE / "day3_sentiment_results.jsonl"

SIM_TIMEOUT = 1800  # 单条回测最长等待(秒)。
                    # 2026-12-09 从 900 → 1800:ts_regression × 稀疏 socialmedia 字段
                    # (Family A 的 volume × scl12_buzz)需要跨 TOP3000 做滚动 OLS,
                    # 遇到 NaN 稀疏列还要重算有效样本,平台侧真实耗时能到 15-25 min,
                    # 900s 会把合法长 sim 误判成超时。见 memory [[wq-cross-border-transport]]。


def sim_payload(expr: str, arsenal: dict, neutralization: str,
                universe: str, decay: int, truncation: float) -> dict:
    """构造 POST /simulations 请求体 —— 设置与 mine.py 近似,但情绪/新闻信号通常:
       - 更短 decay(信号刷新快)
       - 可调 neutralization(SUBINDUSTRY 更严苛)
    """
    return {
        "type": "REGULAR",
        "settings": {
            "instrumentType": arsenal.get("instrument_type", "EQUITY"),
            "region": arsenal.get("region", "USA"),
            "universe": universe,
            "delay": arsenal.get("delay", 1),
            "decay": decay,
            "neutralization": neutralization,
            "truncation": truncation,
            "pasteurization": "ON",
            "unitHandling": "VERIFY",
            "nanHandling": "OFF",
            "language": "FASTEXPR",
            "visualization": False,
        },
        "regular": expr,
    }


def launch_sim(bs: BrainSession, expr: str, arsenal: dict,
               neutralization: str, universe: str, decay: int,
               truncation: float):
    """POST /simulations,成功返回 Location URL;失败返回 None。"""
    r = bs.post(f"{BASE}/simulations",
                json=sim_payload(expr, arsenal, neutralization, universe, decay, truncation))
    loc = r.headers.get("Location")
    if r.status_code in (200, 201) and loc:
        return loc
    print(f"  [提交失败] HTTP {r.status_code}:{r.text[:200]}")
    return None


def _fmt(v):
    return f"{v:.2f}" if isinstance(v, (int, float)) else "N/A"


def evaluate(bs: BrainSession, cand_dict: dict, sim_result: dict, stats: dict):
    """回测 COMPLETE 后:读指标 → 过三道门(本地) → 写结果文件。
    注意:**不**算池内相关、**不**做提交判断 —— 那些都在 submit_daily.py 那边做。
    """
    alpha_id = sim_result.get("alpha")
    expr = cand_dict["expression"]
    family = cand_dict["family"]
    if not alpha_id:
        print(f"  [异常] 回测完成但没有 alpha id:{str(sim_result)[:150]}")
        return

    alpha = get_alpha(bs, alpha_id)
    is_ = alpha.get("is") or {}
    sharpe = is_.get("sharpe")
    fitness = is_.get("fitness")
    turnover = is_.get("turnover")
    fails = alpha_failed_checks(alpha)

    head = (f"  [{family}] alpha={alpha_id}  Sharpe={_fmt(sharpe)}  "
            f"Fitness={_fmt(fitness)}  Turnover={_fmt(turnover)}")

    verdict = "PASS"
    reason = ""
    if sharpe is None or sharpe < SHARPE_MIN:
        verdict, reason = "DROP", f"Sharpe<{SHARPE_MIN}"
    elif fitness is None or fitness < FITNESS_MIN:
        verdict, reason = "DROP", f"Fitness<{FITNESS_MIN}(可拉长窗口压 turnover)"
    elif fails:
        verdict, reason = "FAIL_CHECKS", f"{fails}"

    # 不管是否过门,所有回测过的都入 results,方便复盘家族命中率
    settings = alpha.get("settings") or {}
    entry = {
        "alpha_id": alpha_id,
        "expression": expr,
        "family": family,
        "family_name": cand_dict["family_name"],
        "params": cand_dict.get("params", {}),
        "fingerprint": cand_dict["fingerprint"],
        "sharpe": sharpe,
        "fitness": fitness,
        "turnover": turnover,
        "verdict": verdict,
        "reason": reason,
        "universe": settings.get("universe"),
        "neutralization": settings.get("neutralization"),
        "decay": settings.get("decay"),
        "truncation": settings.get("truncation"),
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    append_jsonl(RESULTS_PATH, entry)

    if verdict == "PASS":
        print(f"{head}  → ✅ 过本地三道门,写入 {RESULTS_PATH.name}")
        stats["keepers"] += 1
    else:
        print(f"{head}  → 淘汰({reason})")


def main():
    ap = argparse.ArgumentParser(description="Day 3 情绪/新闻 alpha 批量回测(K=2 并发)")
    ap.add_argument("-f", "--families", default=ALL_FAMILIES,
                    help=f"要回测的家族字母,如 AB / MNP / H(默认 {ALL_FAMILIES} 全跑)")
    ap.add_argument("--limit", type=int, default=20,
                    help="本次最多回测多少条候选(默认 20;分数瓶颈在质量不在数量)")
    ap.add_argument("--neutralization", default="INDUSTRY",
                    choices=["NONE", "MARKET", "SECTOR", "INDUSTRY", "SUBINDUSTRY"],
                    help="行业中性化,SUBINDUSTRY 可能救 Sharpe 但更挑 universe 覆盖")
    ap.add_argument("--universe", default=None,
                    help="覆盖 arsenal 的 universe(如 TOP1000 试覆盖更稀疏的新闻字段)")
    ap.add_argument("--decay", type=int, default=10,
                    help="信号衰减(默认 10 —— 2026-12-09 从 4 升到 10,"
                         "G1/G2 turnover 分别 0.86/1.15 太高,加大 decay 延长半衰期;"
                         "若仍 turnover 爆表再试 15/20)")
    ap.add_argument("--truncation", type=float, default=0.08,
                    help="单票上限(默认 0.08)")
    ap.add_argument("--dry-run", action="store_true",
                    help="只打印本次将回测的表达式,不做任何 API 调用")
    ap.add_argument("--force", action="store_true",
                    help=("跳过 tried.txt 去重 —— 用于『表达式不变,只改平台 settings』"
                          "的重跑,比如 approach 3:同一条 H#5 换 --decay 30 / --decay 40 再测"))
    ap.add_argument("--pick", default=None,
                    help=("只跑指定 fingerprint(可逗号分隔多条,如 5edb470d0c32,"
                          "适合 approach 3 单测 H#5。配合 --force 即可反复不同 --decay 跑)"))
    args = ap.parse_args()

    ensure_workspace()
    if not ARSENAL_PATH.exists():
        print(f"[错误] 找不到 {ARSENAL_PATH} —— 请先跑 bootstrap.py")
        sys.exit(1)
    arsenal = json.loads(ARSENAL_PATH.read_text())
    universe = args.universe or arsenal.get("universe", "TOP3000")

    # —— 枚举候选 + 跨次运行去重 ——
    cands = enumerate_candidates(arsenal, args.families)
    if args.pick:
        wanted = {fp.strip() for fp in args.pick.split(",") if fp.strip()}
        cands = [c for c in cands if c.fingerprint in wanted]
        missing = wanted - {c.fingerprint for c in cands}
        if missing:
            print(f"[警告] --pick 指定的 fingerprint 未匹配到候选(可能拼错或不在 -f 指定的家族里):{missing}")
    tried = load_tried()
    if args.force:
        fresh = list(cands)
        skipped = 0
    else:
        fresh = [c for c in cands if c.expression not in tried]
        skipped = len(cands) - len(fresh)
    todo = fresh[:args.limit]

    print("=" * 66)
    print(f"情绪 miner — region={arsenal.get('region')} universe={universe} delay={arsenal.get('delay')}")
    print(f"         families={args.families}  并发=K{MAX_CONCURRENCY}  轮询={POLL_INTERVAL}s")
    print(f"         neutralization={args.neutralization}  decay={args.decay}  truncation={args.truncation}")
    print("=" * 66)
    for key in ALL_FAMILIES:
        if key in args.families.upper():
            print(f"  家族 {key}: {FAMILY_NAMES[key]}")
    print()
    print(f"[枚举] 总候选 {len(cands)} 条(tried.txt 已有 {len(tried)} 条,"
          f"命中去重 {skipped} 条)→ 新鲜 {len(fresh)} 条 → 本次取 {len(todo)} 条(--limit {args.limit})")
    if not todo:
        print("本次没有新候选 —— 换家族(-f),或者清理 tried.txt 的本家族条目重跑。")
        return

    if args.dry_run:
        print("\n[DRY-RUN] 以下表达式**本应**被回测,现在只打印,不发请求:")
        for i, c in enumerate(todo, 1):
            print(f"  {i:3d}. [{c.family}/{c.fingerprint}] {c.expression}")
        print(f"\n共 {len(todo)} 条。确认无误后去掉 --dry-run 跑。")
        return

    # —— 真跑:认证 + K=2 并发回测 + 轮询 ——
    bs = BrainSession()
    stats = {"launched": 0, "complete": 0, "failed": 0, "keepers": 0}
    queue = list(todo)
    inflight = []   # [{"cand": dict, "loc": str, "started": float}]

    try:
        while queue or inflight:
            # 补满并发槽(严格 ≤ K=2)
            while queue and len(inflight) < MAX_CONCURRENCY:
                c = queue.pop(0)
                print(f"\n[启动 {stats['launched'] + 1}/{len(todo)}] [{c.family}] {c.expression}")
                mark_tried(c.expression)   # 启动即记 tried,中断也不重复烧配额
                try:
                    loc = launch_sim(bs, c.expression, arsenal,
                                     args.neutralization, universe, args.decay, args.truncation)
                except requests.RequestException as e:
                    # 已过 6 次重试仍失败 —— 这一条认栽,但不要连带杀掉其他 inflight
                    print(f"  [提交网络失败] {type(e).__name__}: {str(e)[:120]}")
                    loc = None
                stats["launched"] += 1
                if loc:
                    inflight.append({"cand": c.to_dict(), "loc": loc, "started": time.time()})
                else:
                    stats["failed"] += 1

            if not inflight:
                continue

            time.sleep(POLL_INTERVAL)

            for job in inflight[:]:
                # 轮询单发失败不要把这一单的 inflight 槽释放掉 —— 让下一拍再问一次。
                # 只有 SIM_TIMEOUT 到了才真正放弃。
                try:
                    r = bs.get(job["loc"])
                except requests.RequestException as e:
                    if time.time() - job["started"] > SIM_TIMEOUT:
                        inflight.remove(job)
                        stats["failed"] += 1
                        print(f"  [超时放弃] {job['cand']['expression']}"
                              f"(>{SIM_TIMEOUT}s,最后一次报错:{type(e).__name__})")
                    else:
                        print(f"  [轮询失败,保留 inflight 下拍再试] "
                              f"{type(e).__name__}: {str(e)[:100]}")
                    continue
                data = r.json() if r.status_code == 200 and r.text.strip() else {}
                status = data.get("status", "")
                elapsed = time.time() - job["started"]

                # —— 诊断日志:状态变化立即打,否则每 60s 心跳一次 ——
                # 目的:看清 SIM_TIMEOUT 到底花在 QUEUED(平台堵)还是 RUNNING(算子贵)。
                # 两者区别后续调参方向完全不同,所以这个可见性很值。
                last_status = job.get("_last_status", "(初始)")
                last_heartbeat = job.get("_last_heartbeat", 0.0)
                now = time.time()
                prog = data.get("progress")
                prog_str = f"  progress={prog:.2f}" if isinstance(prog, (int, float)) else ""
                tag = f"[{job['cand']['family']}/{job['cand']['fingerprint']}]"
                if status != last_status:
                    print(f"    · {tag} 状态 {last_status} → "
                          f"{status or '(空响应)'}  已跑 {elapsed:.0f}s{prog_str}")
                    job["_last_status"] = status
                    job["_last_heartbeat"] = now
                elif now - last_heartbeat >= 60:
                    print(f"    · {tag} status={status or '(空)'}"
                          f"  已跑 {elapsed:.0f}s{prog_str}")
                    job["_last_heartbeat"] = now

                # COMPLETE 与 WARNING 都是**计算已完成**的终止态:
                #   - COMPLETE:全部检查通过,平台认为可以提交
                #   - WARNING: 指标已算出但有缺陷(IS Sharpe < 阈值 / IS turnover 超标
                #              / self-correlation 过高 / sub-universe 覆盖不足 等),
                #              **指标依然可读**。继续等它不会变成 COMPLETE。
                # 所以两种状态都直接走 evaluate(),把三道门留给本地 verdict 来挡,
                # 别在轮询侧白等 SIM_TIMEOUT。
                if status in ("COMPLETE", "WARNING"):
                    inflight.remove(job)
                    stats["complete"] += 1
                    if status == "WARNING":
                        # 把平台给的 warning 信息打出来,方便事后复盘是哪条检查红
                        warn_msg = data.get("message") or ""
                        warn_fields = []
                        for k in ("warnings", "checks"):
                            v = data.get(k)
                            if v:
                                warn_fields.append(f"{k}={str(v)[:120]}")
                        detail = (" | ".join(warn_fields) or warn_msg or "(无详情)")
                        print(f"  [WARNING] {job['cand']['expression']}"
                              f"\n    平台标记有瑕疵但指标已可读,按 COMPLETE 处理 → {detail}")
                    evaluate(bs, job["cand"], data, stats)
                elif status in ("FAIL", "ERROR"):
                    inflight.remove(job)
                    stats["failed"] += 1
                    msg = data.get("message") or str(data)[:150]
                    print(f"  [回测失败] {job['cand']['expression']}\n    原因:{msg}")
                elif time.time() - job["started"] > SIM_TIMEOUT:
                    inflight.remove(job)
                    stats["failed"] += 1
                    print(f"  [超时放弃] {job['cand']['expression']}(>{SIM_TIMEOUT}s)")
    except KeyboardInterrupt:
        print("\n[中断] Ctrl-C。已评估的结果均已落盘(tried.txt / day3_sentiment_results.jsonl)。")

    # —— 小结 + 下一步提示 ——
    print("\n" + "=" * 66)
    print(f"本轮小结:启动 {stats['launched']} 条,完成 {stats['complete']} 条,"
          f"失败/超时 {stats['failed']} 条,过本地三道门 {stats['keepers']} 个")
    print(f"全部回测日志见:{RESULTS_PATH}")
    print()
    print("下一步(红线不要跳步):")
    print("  1. 先打开 results.jsonl 看哪些 fingerprint PASS 了,按家族看命中率")
    print("  2. 挑 1-2 条心仪的 → 可以在 WQ 平台上 **手动创建 / 实测**,看平台评级")
    print("  3. 平台看着 good → 回来跑 submit_daily.py(里面逐个 y/N 确认才真提交)")
    print("  4. **mine.py 本地过门槛 ≠ 可提交**(feedback_wq_submission 已登记)")


if __name__ == "__main__":
    main()
