#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
day3_sentiment_formulas.py —— 情绪 / 新闻 Alpha 预置公式工坊(纯本地,无 API 调用)

目的:按教程讲的两条路 + 四种想法,把"情绪 × 新闻"这一族 alpha 编成可枚举的模板,
      让 day3_sentiment_mine.py 直接按家族批量跑。本文件不发请求、不读凭证,
      改参数就能看到表达式有没有写对 —— 和 WQ API 完全解耦。

教程 → 家族 映射:
    方法 1(情绪分析:scl12_buzz 与成交量 ts_regression)→ 家族 A
    方法 2(新闻分析:nws12_afterhsz_sl 需向量平均,叠动量/反转)→ 家族 D
    想法 1(计算平均情绪)                                    → 家族 B/C/E
    想法 2(时间序列操作:ts_rank/ts_zscore/ts_decay_linear) → 几乎所有家族共用
    想法 3(排序条件:group_rank 分组)                      → 几乎所有家族共用
    想法 4(条件逻辑:trade_when / if_else)                 → 家族 F

约定与红线:
- 只用 arsenal_usa.json 里确认存在的字段(调用方传 arsenal,formulas 做一次存在性过滤)
- 所有候选都带 fingerprint(sha1 前 12 位),便于 tried.txt 跨次去重
- 不在本文件执行任何网络动作 —— 请求、认证、submit 全部在 mine.py 侧做
- ts_regression 的 rettype 保持默认(残差),家族 A 自然表达"成交量里情绪解释不了的部分"

用法(独立使用):
    python day3_sentiment_formulas.py --dry-run         # 打印所有家族 + 部分样本表达式
    python day3_sentiment_formulas.py --dry-run -f A    # 只看家族 A
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


# ---------------------------------------------------------------------------
# 数据类 —— 一个候选表达式带足够的元信息,方便调用方分析和去重
# ---------------------------------------------------------------------------

@dataclass
class Candidate:
    expression: str
    family: str             # A..F
    family_name: str        # 中文家族名,便于日志
    params: dict = field(default_factory=dict)

    @property
    def fingerprint(self) -> str:
        return hashlib.sha1(self.expression.encode("utf-8")).hexdigest()[:12]

    def to_dict(self) -> dict:
        return {
            "expression": self.expression,
            "family": self.family,
            "family_name": self.family_name,
            "params": self.params,
            "fingerprint": self.fingerprint,
        }


# ---------------------------------------------------------------------------
# 字段清单 —— 这里只是**声明候选**,运行时会用 arsenal 过滤真实存在的字段
# ---------------------------------------------------------------------------

# 家族 A/B:情绪标量(MATRIX),可直接送 ts_rank / ts_regression
SCALAR_SENTIMENT = [
    "scl12_sentiment",          # 社交媒体情绪(MATRIX)—— 教程直接提到
    "snt_social_value",         # z-score 版情绪
    "snt_value",                # 负向情绪(反号可当正向用)
    "scl12_sentiment_fast_d1",  # fast 版,信号更新更快但噪声也大
    "snt_social_value_fast_d1",
]

# 家族 A:关注度/热度标量(与成交量做 ts_regression 的 x)
BUZZ_SCALAR = [
    "scl12_buzz",               # 教程直接提到
    "snt_buzz",
    "snt_social_volume",        # 推文量标准化
    "snt_buzz_ret",             # 热度回报率变体(方向性更强)
    "scl12_buzz_fast_d1",
]

# 家族 C:情绪向量(VECTOR),必须 vec_avg 后才能喂进 ts_rank
SENT_VECTORS = [
    "scl12_sentvec",            # 带类型的情绪向量
    "scl12_alltype_sentvec",    # 全类型聚合情绪向量
]

BUZZ_VECTORS = [
    "scl12_buzzvec",
    "scl12_alltype_buzzvec",
]

# 家族 D:新闻事件 L/S 向量(教程直接提到)
NEWS_LS_VECTORS = [
    "nws12_afterhsz_sl",        # 盘后(教程特别提到)
    "nws12_mainz_sl",           # 主交易时段
    "nws12_prez_sl",            # 盘前
]

# 家族 E:新闻情绪均值标量(新闻分类的 mean_*_sentiment)
MEAN_NEWS_SENTIMENT = [
    "mean_composite_sentiment_score",
    "mean_event_sentiment_score",
    "mean_equity_sentiment_score",
    "mean_earnings_evaluation_sentiment",
    "mean_editorial_commentary_sentiment",
    "mean_corporate_action_sentiment",
    "mean_merger_acquisition_sentiment",
]

# 家族 F 条件逻辑中,门控里的"情绪事件"候选(用 !is_nan 判断是否发生)
GATING_FIELDS = [
    "scl12_sentvec",            # 任何社交讨论
    "scl12_sentiment",
    "nws12_afterhsz_sl",        # 教程主打,但常稀疏
    "mean_event_sentiment_score",
]

# 分母/价量字段 —— 家族 A 的被解释变量(y)和家族 F 的核心信号常用
VOLUME_FIELDS = ["volume", "adv20"]   # 若 adv20 不在,fallback 用 volume
CLOSE_FIELD = "close"

# 搜索网格(短中长 + 分组)—— 全族共用
WINDOWS_SHORT = [5, 10, 20]
WINDOWS_MID   = [20, 60, 120]
WINDOWS_LONG  = [60, 126, 252]
GROUPS        = ["industry", "subindustry", "sector"]


# ---------------------------------------------------------------------------
# 工具:存在性过滤
# ---------------------------------------------------------------------------

def _all_field_ids(arsenal: dict) -> set:
    """把 arsenal 全部字段 id 收集成集合,方便 O(1) 检查。"""
    ids = set()
    for items in (arsenal.get("fields_by_category") or {}).values():
        for f in items:
            fid = f["id"] if isinstance(f, dict) else str(f)
            if fid:
                ids.add(fid)
    return ids


def _filter_available(names: Iterable[str], available: set) -> list:
    return [n for n in names if n in available]


# ---------------------------------------------------------------------------
# 家族 A —— Buzz × Volume ts_regression(教程方法 1)
#
# 思路:成交量 = f(情绪热度) 的残差,是"情绪解释不了的异常成交" —— 容易蕴含
# 机构被动流/做市等非情绪驱动信号;再做 ts_rank 并按行业分组,既规范化又去 beta。
# ts_regression 默认 rettype=0 = 残差,正好对应"异常"这个直觉。
#
# 变体:
#   - 残差负号 → 反转信号(热度低但成交量大 → 价格或将下跌,反向持有)
#   - 短/中窗口(5/20/60)、不同情绪与成交量字段组合
# ---------------------------------------------------------------------------

def family_A(available: set) -> list[Candidate]:
    buzz = _filter_available(BUZZ_SCALAR, available)
    vol_fields = _filter_available(VOLUME_FIELDS, available) or [VOLUME_FIELDS[0]]
    out: list[Candidate] = []
    for v in vol_fields:
        for b in buzz:
            for w in [10, 20, 60]:
                # 1) 残差 + group_rank(正向) —— 热度解释不了的成交量上涨
                e1 = f"group_rank(ts_regression({v}, {b}, {w}), industry)"
                out.append(Candidate(e1, "A", "Buzz×Volume ts_regression",
                                     {"y": v, "x": b, "w": w, "group": "industry", "sign": "+"}))
                # 2) 残差取负 —— 反转版
                e2 = f"-group_rank(ts_regression({v}, {b}, {w}), subindustry)"
                out.append(Candidate(e2, "A", "Buzz×Volume ts_regression(reversal)",
                                     {"y": v, "x": b, "w": w, "group": "subindustry", "sign": "-"}))
                # 3) 残差再做 ts_rank(更稳)+ group_rank —— 两级标准化,降 turnover
                e3 = f"group_rank(ts_rank(ts_regression({v}, {b}, {w}), {w}), industry)"
                out.append(Candidate(e3, "A", "Buzz×Volume ts_regression(ranked)",
                                     {"y": v, "x": b, "w": w, "group": "industry", "wrap": "ts_rank"}))
    return out


# ---------------------------------------------------------------------------
# 家族 B —— 情绪标量 ts_rank(想法 1 + 2 + 3)
#
# 最朴素的"把情绪当因子"路线:ts_rank 把短期情绪标准化成 [0,1] → group_rank 去
# 行业中性 → 自然得到跨行业可比的情绪动量。覆盖窗口 20/60/126/252,
# 让 Fitness 分母(turnover)顺着窗口拉长单调下降,救 Fitness。
# ---------------------------------------------------------------------------

def family_B(available: set) -> list[Candidate]:
    out: list[Candidate] = []
    scalars = _filter_available(SCALAR_SENTIMENT, available)
    for s in scalars:
        for w in [20, 60, 126, 252]:
            for g in GROUPS[:2]:    # 先 industry/subindustry,sector 粒度太粗先不扫
                e = f"group_rank(ts_rank({s}, {w}), {g})"
                out.append(Candidate(e, "B", "Sentiment ts_rank",
                                     {"field": s, "w": w, "group": g}))
                # 对 snt_* 系列,原值是负情绪,需要翻号才符合"正向看多"直觉
                if s.startswith("snt_"):
                    e2 = f"-group_rank(ts_rank({s}, {w}), {g})"
                    out.append(Candidate(e2, "B", "Sentiment ts_rank(sign-flip)",
                                         {"field": s, "w": w, "group": g, "sign": "-"}))
    return out


# ---------------------------------------------------------------------------
# 家族 C —— 情绪向量 vec_avg + ts_rank(想法 1:计算平均情绪)
#
# 教程原话:向量需平均 → vec_avg(scl12_sentvec) 把类型维度压成标量,再接
# ts_rank/ts_zscore + group_rank。向量版本比标量版本粒度更细,但稀疏度更高。
# ---------------------------------------------------------------------------

def family_C(available: set) -> list[Candidate]:
    out: list[Candidate] = []
    vecs = _filter_available(SENT_VECTORS + BUZZ_VECTORS, available)
    for v in vecs:
        avg = f"vec_avg({v})"
        for w in [10, 20, 60, 126]:
            for g in GROUPS[:2]:
                # 动量版
                e1 = f"group_rank(ts_rank({avg}, {w}), {g})"
                out.append(Candidate(e1, "C", "Vector-avg sentiment ts_rank",
                                     {"field": v, "w": w, "group": g}))
                # z-score 版(更稳健,受离群点影响小)
                e2 = f"group_rank(ts_zscore({avg}, {w}), {g})"
                out.append(Candidate(e2, "C", "Vector-avg sentiment ts_zscore",
                                     {"field": v, "w": w, "group": g, "wrap": "ts_zscore"}))
    return out


# ---------------------------------------------------------------------------
# 家族 D —— 新闻 L/S 向量 vec_avg + 动量 / 反转(教程方法 2)
#
# nws12_*_sl 本质上是"事后看,持多还是持空更有利"的指标,聚合后是一个带方向的
# 事件信号。短窗 = 事件后反转,长窗 = 消息面动量。两头都试,让数据告诉你。
# ---------------------------------------------------------------------------

def family_D(available: set) -> list[Candidate]:
    out: list[Candidate] = []
    for v in _filter_available(NEWS_LS_VECTORS, available):
        avg = f"vec_avg({v})"
        # 短窗反转:新闻刚发生的 5-10 天,价格通常过度反应
        for w in WINDOWS_SHORT:
            e = f"-group_rank(ts_rank({avg}, {w}), industry)"
            out.append(Candidate(e, "D", "News-vec reversal",
                                 {"field": v, "w": w, "group": "industry", "sign": "-"}))
        # 长窗动量:新闻方向性在 60-252 天维度上延续
        for w in WINDOWS_LONG:
            e = f"group_rank(ts_rank({avg}, {w}), subindustry)"
            out.append(Candidate(e, "D", "News-vec momentum",
                                 {"field": v, "w": w, "group": "subindustry", "sign": "+"}))
        # 用 decay_linear 平滑后再 group_rank —— 救 turnover 的另一条路
        for w in [20, 60]:
            e = f"group_rank(ts_decay_linear({avg}, {w}), industry)"
            out.append(Candidate(e, "D", "News-vec decay_linear",
                                 {"field": v, "w": w, "group": "industry", "wrap": "decay"}))
    return out


# ---------------------------------------------------------------------------
# 家族 E —— 新闻均值情绪标量 ts_rank(与家族 B 同骨架,但走新闻通道)
#
# news 类目下已经有 mean_*_sentiment 系列(编辑已聚合的标量情绪),直接接
# ts_rank + group_rank 即可。因为是均值已算好,信号稳健度比家族 C 的向量版高。
# ---------------------------------------------------------------------------

def family_E(available: set) -> list[Candidate]:
    out: list[Candidate] = []
    for s in _filter_available(MEAN_NEWS_SENTIMENT, available):
        for w in [20, 60, 126, 252]:
            for g in GROUPS[:2]:
                e = f"group_rank(ts_rank({s}, {w}), {g})"
                out.append(Candidate(e, "E", "News-mean sentiment ts_rank",
                                     {"field": s, "w": w, "group": g}))
    return out


# ---------------------------------------------------------------------------
# 家族 F —— 条件逻辑(想法 4):情绪触发 + 核心信号
#
# 两种玩法:
#   F1  trade_when(sentiment_spike, mean_reversion, -1)
#       —— 热度飙升那天,触发一次均值回归(高热度 → 往往已透支)
#   F2  trade_when(!is_nan(news_field), core_signal, -1)
#       —— 只有新闻/情绪发生的那些 ticker 上持仓(教程"必须用 X 字段"通关标准)
#
# 注意:核心信号需要和 Day 1 keeper(operating_income/cap 系)有差异化,
# 否则容易被 SELF_CORRELATION 挡住(leExgkr2 已 ACTIVE)。这里的 core 用
# 短期 close 反转,结构上和 Day 1 系不同。
# ---------------------------------------------------------------------------

def family_F(available: set) -> list[Candidate]:
    out: list[Candidate] = []
    # 核心信号池:都和 Day 1 keeper 结构上不同(短期反转 / 波动率)
    core_signals = [
        ("-group_rank(ts_rank(close, 5), industry)", "short-reversal-5"),
        ("-group_rank(ts_rank(close, 10), subindustry)", "short-reversal-10"),
        ("group_rank(ts_zscore(returns, 20), industry)", "returns-zscore"),
    ]

    # F1 — 热度飙升触发反转
    for b in _filter_available(BUZZ_SCALAR, available):
        for w in [20, 60]:
            trigger = f"{b} > ts_mean({b}, {w})"
            for core_expr, tag in core_signals:
                e = f"trade_when({trigger}, {core_expr}, -1)"
                out.append(Candidate(e, "F", "Buzz-spike gated reversal",
                                     {"gate": b, "gate_window": w, "core": tag}))

    # F2 — 新闻/情绪存在时才交易
    for g in _filter_available(GATING_FIELDS, available):
        gate = f"!is_nan({g})"
        for core_expr, tag in core_signals:
            e = f"trade_when({gate}, {core_expr}, -1)"
            out.append(Candidate(e, "F", "News-presence gated reversal",
                                 {"gate": g, "core": tag}))

    return out


# ---------------------------------------------------------------------------
# 家族 G —— 精选轻量公式(2026-12-09 日内增补)
#
# 背景:Family A 的 ts_regression(volume ~ scl12_buzz) 走完两条后发现 Sharpe < 1,
# 怀疑 regression 在稀疏社交热度上制造了太多噪音。放弃回归路线,改用:
#   #1 Buzz-vs-Volume 跨截面背离   —— ts_rank 两次 group_rank 相减,纯轻量
#   #2 盘后新闻情绪 z-score 反转   —— vec_avg + ts_zscore + group_rank,纯轻量
#   #3 returns ~ rank(buzz) 残差反转 —— 仍含 ts_regression,但窗口 20、信号层
#      已经换成 returns 而非 volume,留作对照,预计耗时低于 Family A
#
# 这里**不**展开参数网格 —— 用户点名要的就这三条,顺序固定(--limit N 可控)。
# ---------------------------------------------------------------------------

def family_G(available: set) -> list[Candidate]:
    required = ["scl12_buzz", "volume", "nws12_afterhsz_sl", "returns"]
    missing = [f for f in required if f not in available]
    out: list[Candidate] = []
    if missing:
        print(f"[Family G 跳过构造] arsenal 缺字段: {missing}", file=sys.stderr)
        return out

    # #1 跨截面背离(全轻量)
    e1 = "group_rank(ts_rank(scl12_buzz, 20), industry) - group_rank(ts_rank(volume, 20), industry)"
    out.append(Candidate(
        e1, "G", "Buzz-vs-Volume 跨截面背离",
        {"idea": "热度排位 - 成交量排位,正=热度跑赢流动性;纯 ts_rank, 零回归",
         "operators": ["ts_rank", "group_rank"], "w": 20},
    ))

    # #2 盘后新闻情绪时序反转(全轻量)
    e2 = "-group_rank(ts_zscore(vec_avg(nws12_afterhsz_sl), 20), industry)"
    out.append(Candidate(
        e2, "G", "盘后新闻情绪 ts_zscore 反转",
        {"idea": "20 日 z-score 后翻号,高异常情绪期望回归;vec_avg+ts_zscore 无回归",
         "operators": ["vec_avg", "ts_zscore", "group_rank"], "w": 20, "sign": "-"},
    ))

    # -----------------------------------------------------------------------
    # 2026-12-09 晚 —— G1/G2 回测下来 Sharpe 不佳(-0.71 / 0.68)且 turnover 过高
    # (0.86 / 1.15)。追加 5 条变体,分别测试:
    #   G3  hump(G1, 0.01)        压 turnover,不动方向
    #   G4  hump(G2, 0.01)        压 turnover,不动方向
    #   G5  ts_mean 平滑           5 日均值平滑 buzz 信号,期望降噪
    #   G6  G1 翻号                测反方向(动量假设:高热度 + 高成交量 → 继续涨)
    #   G7  纯 buzz                去掉 volume 校正,看单个字段能不能走
    # 原 #3(returns regression)留作保留测试,排到家族末尾,--limit 5 刚好绕过。
    # -----------------------------------------------------------------------

    # G3 —— hump 压 divergence(G1)的 turnover
    e3 = ("hump("
          "group_rank(ts_rank(scl12_buzz, 20), industry)"
          " - group_rank(ts_rank(volume, 20), industry)"
          ", 0.01)")
    out.append(Candidate(
        e3, "G", "G1 + hump(0.01) 压 turnover",
        {"idea": "divergence 方向保持,hump 限制每日调仓幅度 ≤1%,期望降 turnover 救 Fitness",
         "operators": ["hump", "ts_rank", "group_rank"], "w": 20, "hump": 0.01},
    ))

    # G4 —— hump 压新闻 z-score 反转(G2)的 turnover
    e4 = ("hump("
          "-group_rank(ts_zscore(vec_avg(nws12_afterhsz_sl), 20), industry)"
          ", 0.01)")
    out.append(Candidate(
        e4, "G", "G2 + hump(0.01) 压 turnover",
        {"idea": "反转方向保持,hump 限制调仓;G2 原 turnover=1.15 最需要压",
         "operators": ["hump", "ts_zscore", "vec_avg", "group_rank"], "w": 20, "hump": 0.01},
    ))

    # G5 —— ts_mean 5 日平滑的 buzz 单因子
    e5 = "group_rank(ts_mean(ts_rank(scl12_buzz, 20), 5), industry)"
    out.append(Candidate(
        e5, "G", "ts_mean(5) 平滑 buzz ts_rank",
        {"idea": "先 20 日 ts_rank 把热度标准化,再 5 日均值吃掉短噪;用户建议默认 decay 10 叠加",
         "operators": ["ts_mean", "ts_rank", "group_rank"], "w": 20, "smooth": 5},
    ))

    # G6 —— G1 反方向(动量假设)
    e6 = ("-(group_rank(ts_rank(scl12_buzz, 20), industry)"
          " - group_rank(ts_rank(volume, 20), industry))")
    out.append(Candidate(
        e6, "G", "G1 翻号(动量假设)",
        {"idea": "测试'热度跑赢成交量 → 继续涨'的动量方向;原 G1 Sharpe=-0.71 暗示方向可能反了",
         "operators": ["ts_rank", "group_rank"], "w": 20, "sign": "flip"},
    ))

    # G7 —— 纯 buzz,无 volume 校正
    e7 = "group_rank(ts_rank(scl12_buzz, 20), industry)"
    out.append(Candidate(
        e7, "G", "纯 buzz ts_rank(去 volume 校正)",
        {"idea": "去掉 volume 这一侧,看 buzz 单维度能不能单吃;最朴素基线,也是 G5 的无平滑版",
         "operators": ["ts_rank", "group_rank"], "w": 20, "baseline": True},
    ))

    # G8(原 #3)—— returns ~ rank(buzz) 残差反转(含回归,保留作对照)
    e8 = "-group_rank(ts_regression(returns, rank(scl12_buzz), 20), industry)"
    out.append(Candidate(
        e8, "G", "Returns ~ rank(Buzz) 残差反转(保留)",
        {"idea": "rank(buzz) 解释不了的 returns 残差,翻号 → 反转;短窗 20 比 Family A 快",
         "operators": ["ts_regression", "rank", "group_rank"], "w": 20, "sign": "-",
         "note": "--limit 5 会自动绕过这一条;想单测再用 --limit 6"},
    ))

    return out


# ---------------------------------------------------------------------------
# 家族 H —— Family C 翻号 + turnover 压制 + 新闻门控(2026-12-09 晚第二次增补)
#
# 背景:Family C 的前 6 条实测 Sharpe -0.98 到 -1.25 —— 稳定强负,等价于一个
# **强正方向的反向因子**。两位小数的负 Sharpe 不是噪声,是信号方向反了。
# 同时 Family E(新闻均值情绪)全部 Sharpe ≈ -0.2,美股对新闻情绪已脱敏。
#
# Family H 的三条路线:
#   H-plain   把 Family C 的 64 条候选全部翻号 —— 最直接的反向
#   H-decay   在翻号基础上套 ts_decay_linear(..., 10) —— 强制压 turnover
#   H-gated   trade_when(新闻情绪为正 → 翻号社交反向, -1) —— 用 Family E 的
#             残余信号(虽弱)作为门控开关,等于"市场情绪还在的时候才做反向"
#
# 三桶在 family_H() 内用**轮转交错**的顺序输出:p0,d0,g0,p1,d1,g1,... 这样
#   --limit 3  = 1+1+1  三个假设一次全摸
#   --limit 9  = 3+3+3  每条假设各 3 个变体
#   --limit 18 = 6+6+6  进一步覆盖更多 (vec, window, group) 组合
# ---------------------------------------------------------------------------

def family_H(available: set) -> list[Candidate]:
    vecs = _filter_available(SENT_VECTORS + BUZZ_VECTORS, available)
    if not vecs:
        return []

    # —— H-plain + H-decay 一一对应 Family C 的参数网格 ——
    # 对每个 (vec, window, group, wrap) 格子,同时生成一条 plain 和一条 decay
    plain_bucket: list[Candidate] = []
    decay_bucket: list[Candidate] = []
    for v in vecs:
        avg = f"vec_avg({v})"
        for w in [10, 20, 60, 126]:
            for g in GROUPS[:2]:                     # industry, subindustry(与 C 对齐)
                for wrap_name, wrap_expr in (
                    ("ts_rank", f"ts_rank({avg}, {w})"),
                    ("ts_zscore", f"ts_zscore({avg}, {w})"),
                ):
                    core = f"group_rank({wrap_expr}, {g})"
                    # plain —— 纯翻号
                    e_plain = f"-{core}"
                    plain_bucket.append(Candidate(
                        e_plain, "H", f"H-plain: -Family C ({wrap_name})",
                        {"field": v, "w": w, "group": g, "wrap": wrap_name, "variant": "plain"},
                    ))
                    # decay —— ts_decay_linear(., 10) 外包;线性算子对翻号透明,
                    # 放在外侧只是让表达式读起来更像"先构造反向因子再平滑"
                    e_decay = f"ts_decay_linear(-{core}, 10)"
                    decay_bucket.append(Candidate(
                        e_decay, "H", f"H-decay: ts_decay_linear + -Family C ({wrap_name})",
                        {"field": v, "w": w, "group": g, "wrap": wrap_name,
                         "variant": "decay10", "smooth": 10},
                    ))

    # —— H-gated:新闻情绪为门控 × 多个核心变体 ——
    # 用户指定的 trade_when 公式放首位,附带几条变体扩大样本
    gated_bucket: list[Candidate] = []
    if "mean_composite_sentiment_score" in available and "scl12_sentvec" in available:
        gate_pos = "mean_composite_sentiment_score > 0"
        gated_variants = [
            ("scl12_sentvec",         10, "industry",    "ts_rank",   "用户指定基线"),
            ("scl12_sentvec",         20, "industry",    "ts_rank",   "窗口 20"),
            ("scl12_sentvec",         20, "industry",    "ts_zscore", "z-score 核心"),
            ("scl12_sentvec",         10, "subindustry", "ts_rank",   "subindustry 分组"),
        ]
        for v, w, g, wrap_name, note in gated_variants:
            if v not in available:
                continue
            core_wrap = f"ts_rank(vec_avg({v}), {w})" if wrap_name == "ts_rank" \
                   else f"ts_zscore(vec_avg({v}), {w})"
            core = f"-group_rank({core_wrap}, {g})"
            expr = f"trade_when({gate_pos}, {core}, -1)"
            gated_bucket.append(Candidate(
                expr, "H", f"H-gated: {note}",
                {"gate": gate_pos, "field": v, "w": w, "group": g,
                 "wrap": wrap_name, "variant": "gated"},
            ))
        # alltype 向量也来一条
        if "scl12_alltype_sentvec" in available:
            v = "scl12_alltype_sentvec"
            core = f"-group_rank(ts_rank(vec_avg({v}), 10), industry)"
            expr = f"trade_when({gate_pos}, {core}, -1)"
            gated_bucket.append(Candidate(
                expr, "H", "H-gated: alltype 向量",
                {"gate": gate_pos, "field": v, "w": 10, "group": "industry",
                 "wrap": "ts_rank", "variant": "gated"},
            ))

    # —— 轮转交错(round-robin)——
    # plain / decay / gated 三桶依次挑一个;哪一桶空了就跳过它。
    # 这样 --limit N 自动给到多样化样本,不用让用户分三次跑。
    out: list[Candidate] = []
    buckets = [plain_bucket, decay_bucket, gated_bucket]
    max_len = max((len(b) for b in buckets), default=0)
    for i in range(max_len):
        for b in buckets:
            if i < len(b):
                out.append(b[i])
    return out


# ---------------------------------------------------------------------------
# 家族 I/J/K/L —— H#5 调参工坊(2026-12-09 晚第三次增补)
#
# H#5 实测: Sharpe=1.17,Turnover=0.84,Fitness=0.24,被 turnover 门挡下。
# 基式: ts_decay_linear(-group_rank(ts_zscore(vec_avg(scl12_sentvec), 10), industry), 10)
#
# 目标: Sharpe > 1.1 的同时,Turnover < 0.5 → Fitness 过 1.0 门。
#
#   Family I —— 拉长 z-score 窗口(10 → 20/30/60):信号刷新频率变慢
#   Family J —— 拉长 ts_decay_linear 窗口(10 → 20/30):更长时间 EMA 平滑
#   Family K —— 双层时间平滑:ts_mean(., 5) 外包 ts_zscore 再送 ts_decay_linear
#   Family L —— ts_rank 回退 + 长窗口:ts_rank(., 60/126/252) 替代 ts_zscore
#
# 每族独立一个假设。用 `-f IJKL` 一把过;用 `-f I` / `-f J` 单测某一路。
# ---------------------------------------------------------------------------

_H5_FIELD = "scl12_sentvec"   # H#5 验证过方向的那一个向量字段


def family_I(available: set) -> list[Candidate]:
    """拉长 z-score 窗口:10 → 20/30/60(用户建议 #1)。
    保持 ts_decay_linear(..., 10) 外壳不动,期望窗口越长 turnover 越低,但
    过长可能把 Sharpe 也一起吃掉 —— 这组数据回答"窗口的 Sharpe/turnover 等高线"。
    """
    out: list[Candidate] = []
    if _H5_FIELD not in available:
        return out
    for w in [20, 30, 60]:
        for g in ["industry", "subindustry"]:
            e = (f"ts_decay_linear("
                 f"-group_rank(ts_zscore(vec_avg({_H5_FIELD}), {w}), {g}),"
                 f" 10)")
            out.append(Candidate(
                e, "I", f"H#5 base, zscore_w={w}, group={g}",
                {"base": "H5", "field": _H5_FIELD, "zscore_w": w, "decay_w": 10,
                 "group": g, "lever": "zscore_window"},
            ))
    return out


def family_J(available: set) -> list[Candidate]:
    """拉长 ts_decay_linear 窗口:10 → 20/30(用户建议 #2)。
    保持 ts_zscore(..., 10) 内核不动,只动外层线性衰减长度。
    平台的 decay 是独立一层,所以把 --decay 从 CLI 再升可以叠加压 turnover。
    """
    out: list[Candidate] = []
    if _H5_FIELD not in available:
        return out
    for d in [20, 30]:
        for g in ["industry", "subindustry"]:
            e = (f"ts_decay_linear("
                 f"-group_rank(ts_zscore(vec_avg({_H5_FIELD}), 10), {g}),"
                 f" {d})")
            out.append(Candidate(
                e, "J", f"H#5 base, decay_w={d}, group={g}",
                {"base": "H5", "field": _H5_FIELD, "zscore_w": 10, "decay_w": d,
                 "group": g, "lever": "decay_window"},
            ))
    return out


def family_K(available: set) -> list[Candidate]:
    """双层时间平滑:在 z-score 和 decay_linear 之间夹一层 ts_mean(., 5)
    (用户建议 #3)。用户给的示例把 zscore_w 也顺手升到 20,我保留他给的那条,
    另外复刻一条 zscore_w=10 的版本,对比"有 ts_mean" vs "只有 decay_linear"
    的边际贡献。
    """
    out: list[Candidate] = []
    if _H5_FIELD not in available:
        return out
    # 用户原示例:zscore_w=20, ts_mean=5, decay=20, industry
    e1 = (f"ts_decay_linear("
          f"ts_mean("
          f"-group_rank(ts_zscore(vec_avg({_H5_FIELD}), 20), industry),"
          f" 5),"
          f" 20)")
    out.append(Candidate(
        e1, "K", "用户示例:zscore_w=20 + ts_mean(5) + decay=20",
        {"base": "H5", "field": _H5_FIELD, "zscore_w": 20, "ts_mean": 5,
         "decay_w": 20, "group": "industry", "lever": "double_smooth"},
    ))
    # 对照 1:zscore_w 保持 10,其他同示例
    e2 = (f"ts_decay_linear("
          f"ts_mean("
          f"-group_rank(ts_zscore(vec_avg({_H5_FIELD}), 10), industry),"
          f" 5),"
          f" 20)")
    out.append(Candidate(
        e2, "K", "对照:zscore_w=10 + ts_mean(5) + decay=20",
        {"base": "H5", "field": _H5_FIELD, "zscore_w": 10, "ts_mean": 5,
         "decay_w": 20, "group": "industry", "lever": "double_smooth"},
    ))
    # 对照 2:decay 退回 10,观察 ts_mean 单独的压 turnover 力度
    e3 = (f"ts_decay_linear("
          f"ts_mean("
          f"-group_rank(ts_zscore(vec_avg({_H5_FIELD}), 10), industry),"
          f" 5),"
          f" 10)")
    out.append(Candidate(
        e3, "K", "对照:只加 ts_mean(5),decay 保持 10",
        {"base": "H5", "field": _H5_FIELD, "zscore_w": 10, "ts_mean": 5,
         "decay_w": 10, "group": "industry", "lever": "double_smooth"},
    ))
    # subindustry 版本
    e4 = (f"ts_decay_linear("
          f"ts_mean("
          f"-group_rank(ts_zscore(vec_avg({_H5_FIELD}), 20), subindustry),"
          f" 5),"
          f" 20)")
    out.append(Candidate(
        e4, "K", "示例 + subindustry",
        {"base": "H5", "field": _H5_FIELD, "zscore_w": 20, "ts_mean": 5,
         "decay_w": 20, "group": "subindustry", "lever": "double_smooth"},
    ))
    return out


def family_L(available: set) -> list[Candidate]:
    """换算子:用 ts_rank(., 长窗) 替代 ts_zscore(., 10)(用户建议 #4)。
    ts_rank 把值归一到 [0,1],对极端值更不敏感,长窗口下频率天然更低。
    """
    out: list[Candidate] = []
    if _H5_FIELD not in available:
        return out
    for w in [60, 126, 252]:
        for d in [10, 20]:
            e = (f"ts_decay_linear("
                 f"-group_rank(ts_rank(vec_avg({_H5_FIELD}), {w}), industry),"
                 f" {d})")
            out.append(Candidate(
                e, "L", f"ts_rank_w={w}, decay_w={d}",
                {"base": "H5", "field": _H5_FIELD, "ts_rank_w": w, "decay_w": d,
                 "group": "industry", "lever": "ts_rank_replace"},
            ))
    return out


# ---------------------------------------------------------------------------
# 家族 M / N / P —— H#5 调参第二轮:降 turnover,**不动窗口**
#    (2026-12-09 晚第四次增补)
#
# 背景:I/J/K/L 全线扑街(Sharpe 都塌到 0.0x 级),说明"拉长窗口 / 二次 ts_mean"
# 把 scl12_sentvec 这种**超短期情绪信号**直接平滑成零。方向错了:不应该动窗口,
# 应该动"调仓频率/交易频率"。所以 I/J/K/L 全部搁置,M/N/P 走三条不动表达式窗口
# 的路:
#
#   Family M —— 用 hump 过滤微小仓位变化
#       语法必须是 hump(x, hump=0.01) 命名参数,用逗号传位置参数会报错(与
#       arsenal 里 "hump(x, hump = 0.01)" 的签名一致)。hump 越大 → 过滤越狠
#       → turnover 越低,但也可能把真信号一起磨掉。
#
#   Family N —— trade_when(volume > adv20, 原式, -1) 只在量能放大时重调仓
#       trade_when 签名是 (gate, alpha, exit_trigger);exit_trigger=-1 表示
#       不主动平仓,gate 为真时才允许改变持仓。放大门槛(1.0x / 1.2x / 1.5x)
#       可以阶梯式压 turnover。
#
#   Family P —— winsorize(ts_zscore, std=N) 截断极端 z-score 值
#       放在 group_rank 之内(group_rank 输出已经是 [0,1],外包 winsorize 没意义),
#       std=2 严 / 3 中 / 4 宽。信号基线不变,只是极端值不再贡献 turnover。
#
# **approach 3(平台 --decay 30/40)不需要新家族** —— 它只是跑 H#5 时在 CLI
# 层传 --decay,表达式本身不变。在 mine.py 调用示例里给出。
#
# 所有变体都以 H#5 为唯一基线:
#    base = -group_rank(ts_zscore(vec_avg(scl12_sentvec), 10), industry)
#    H#5  = ts_decay_linear(base, 10)
# ---------------------------------------------------------------------------

# H#5 的核心(未加外层 ts_decay_linear)—— 多个家族共用
_H5_BASE_CORE = f"-group_rank(ts_zscore(vec_avg({_H5_FIELD}), 10), industry)"
# H#5 完整表达式
_H5_FULL = f"ts_decay_linear({_H5_BASE_CORE}, 10)"


def family_M(available: set) -> list[Candidate]:
    """hump 外包:过滤小于阈值的日内仓位变化。

    语法说明(2026-12-09 查证):
      - arsenal 官方签名: `hump(x, hump = 0.01)`  —— 默认值 0.01
      - **位置参数** `hump(x, 0.01)` 平台会报错 —— 因为参数名与函数名同为 hump,
        FASTEXPR 的解析器无法消歧,必须显式用命名参数
      - 合法形式有两种:
          `hump(x)`              —— 省略阈值,平台用默认 0.01
          `hump(x, hump=0.01)`   —— 显式命名参数(本族主用这种)

    阈值选择(hump 越大 → 过滤越狠 → turnover 越低,但也可能吃掉信号):
      0.005  极轻 —— 只过滤最小的抖动,保 Sharpe 概率最高
      0.01   用户指定基线 —— 约 1% 的日变化才允许
      0.02   中等 —— 过滤更狠,Sharpe 风险也上升
      0.05   激进对照 —— 测试上限
    另附一条 `hump(H#5)` 裸形式作为语法 fallback —— 如果显式命名参数仍被平台拒,
    这一条至少能过(与 hump=0.01 等价)。
    """
    out: list[Candidate] = []
    if _H5_FIELD not in available:
        return out
    # 1) 裸形式 fallback —— 平台如果对 hump=... 挑剔,这条是语法安全兜底
    e_bare = f"hump({_H5_FULL})"
    out.append(Candidate(
        e_bare, "M", "H#5 + hump()(默认阈值,语法兜底)",
        {"base": "H5", "field": _H5_FIELD, "hump": "default(0.01)",
         "lever": "hump_filter", "note": "裸形式,平台用默认 0.01"},
    ))
    # 2-5) 显式命名参数,四档阈值
    for h in [0.005, 0.01, 0.02, 0.05]:
        e = f"hump({_H5_FULL}, hump={h})"
        out.append(Candidate(
            e, "M", f"H#5 + hump(hump={h})",
            {"base": "H5", "field": _H5_FIELD, "hump": h,
             "lever": "hump_filter", "note": "命名参数 hump=H,位置参数会报错"},
        ))
    return out


def family_N(available: set) -> list[Candidate]:
    """trade_when 门控:只在"量能放大"的那一天允许重调仓。

    签名:`trade_when(trigger_trade, alpha, trigger_exit)`
          trigger_trade 为真时允许按 alpha 重估持仓;trigger_exit=-1 表示永不
          主动平仓(持续持有,直到下一次 trigger_trade 生效)。

    门槛阶梯:
      volume > adv20          原始门,大约一半交易日能通过
      volume > adv20 * 1.2    收紧约 20%,只接量能真实抬头
      volume > adv20 * 1.5    最严,只在放量日调仓,turnover 预计腰斩

    另外补一条用 scl12_buzz(社交热度)作门控的,保证即使 volume 门过严也还
    留着一条"情绪驱动门" —— 对我们冲 Challenge"必用情绪字段"的通关标准也友好。
    """
    out: list[Candidate] = []
    if _H5_FIELD not in available:
        return out

    # 1-3) 成交量门,阶梯三档
    if "adv20" in available and "volume" in available:
        for mult in [1.0, 1.2, 1.5]:
            gate = ("volume > adv20" if mult == 1.0
                    else f"volume > adv20 * {mult}")
            e = f"trade_when({gate}, {_H5_FULL}, -1)"
            tag = f"volume>adv20×{mult}"
            out.append(Candidate(
                e, "N", f"H#5 + trade_when({tag})",
                {"base": "H5", "field": _H5_FIELD, "gate": gate,
                 "gate_mult": mult, "lever": "volume_gate"},
            ))

    # 4) 社交热度门 —— 情绪驱动版的 trade_when,仅在 buzz 高于 20 日均值时交易
    if "scl12_buzz" in available:
        gate = "scl12_buzz > ts_mean(scl12_buzz, 20)"
        e = f"trade_when({gate}, {_H5_FULL}, -1)"
        out.append(Candidate(
            e, "N", "H#5 + trade_when(scl12_buzz 高于 20 日均值)",
            {"base": "H5", "field": _H5_FIELD, "gate": gate,
             "lever": "buzz_spike_gate",
             "note": "情绪门,保留'必须用情绪字段'通关属性"},
        ))

    return out


def family_P(available: set) -> list[Candidate]:
    """winsorize 截断极端 z-score 值(approach 4)。

    放在 `ts_zscore(..., 10)` 的**外层**、`group_rank` 的**内层**:
       group_rank(winsorize(ts_zscore(...), std=N), industry)
    理由:group_rank 的输出已经被归一到 [0,1],外包 winsorize 没意义。极端
    z-score 才是引起 turnover 抖动的真正源头 —— 新闻刷新那天,某只票的
    情绪 z 分可能到 ±5 甚至更极端,导致这个票在组内排位剧烈震荡。

    阈值:
      std=2   严 —— 2σ 外全部压到边界,信号较钝
      std=3   中 —— 3σ 外压到边界,接近统计学"离群点"口径
      std=4   宽 —— 4σ 外才压,几乎只过滤真极端(arsenal 里给的默认示例也是 4)
    """
    out: list[Candidate] = []
    if _H5_FIELD not in available:
        return out
    for std in [2, 3, 4]:
        # 把 ts_zscore 包进 winsorize,group_rank 在外层不变,外壳 ts_decay_linear 不变
        inner = f"winsorize(ts_zscore(vec_avg({_H5_FIELD}), 10), std={std})"
        e = f"ts_decay_linear(-group_rank({inner}, industry), 10)"
        out.append(Candidate(
            e, "P", f"H#5 + winsorize(std={std})",
            {"base": "H5", "field": _H5_FIELD, "winsorize_std": std,
             "lever": "winsorize_zscore"},
        ))

    # 对照条:subindustry 分组 + std=3
    inner = f"winsorize(ts_zscore(vec_avg({_H5_FIELD}), 10), std=3)"
    e = f"ts_decay_linear(-group_rank({inner}, subindustry), 10)"
    out.append(Candidate(
        e, "P", "H#5 + winsorize(std=3) + subindustry",
        {"base": "H5", "field": _H5_FIELD, "winsorize_std": 3,
         "group": "subindustry", "lever": "winsorize_zscore"},
    ))
    return out


# ---------------------------------------------------------------------------
# 家族 Q / R —— H#5 调参第三轮:**截面权重再分配 + 波动率门控**
#    (2026-12-09 晚第五次增补)
#
# 诊断复盘:
#   H#5 的 0.84 turnover 根本来自 **rank 位移**,不是换股。前面 I/J/K/L/M 全线
#   证明:任何时间维度的平滑(窗口拉长 / 二次 ts_mean / ts_decay_linear 加长
#   / 平台 --decay / hump 仓位冻结)都会**同时杀 Sharpe** —— 信号本质是极
#   短期(scl12_sentvec 寿命 1-3 天),时间维度不可动。
#
# 新战略(从时间维转到截面维):
#   Family Q —— 不动时间,不动 trade_when,改**rank → 仓位的映射函数**:
#               把中段权重非线性压到 0,只给头 / 尾两端分配仓位。信号本体不变,
#               turnover 应降,因为中段票的小 rank 位移不再转化成仓位变化。
#
#   Family R —— trade_when 门控,但不用 volume 做门,用**个股波动率**做门:
#               只在"冷静股票"上做反转。研究假设:社交情绪反转在高波动股票上
#               会被"事件动量"吃掉,砍掉这部分 → edge 更干净 + turnover 降。
#
# 组合路线 S(Q + R 双保险)**暂挂** —— 先单独验证 Q、R 哪条有效,再决定要不要叠。
#
# 决策依据:I/J/K/L 已证伪:**时间平滑 = 杀信号**。Q/R 刻意绕开时间维度。
# ---------------------------------------------------------------------------

# H#5 内部的 group_rank 结果(未加负号、未加外壳 ts_decay_linear)—— Family Q 重用
_H5_INNER_RANK = f"group_rank(ts_zscore(vec_avg({_H5_FIELD}), 10), industry)"


def family_Q(available: set) -> list[Candidate]:
    """非线性尾部集中:把 H#5 的 rank → 仓位映射从"线性"改成"中段压 0"。

    原始 H#5 的仓位映射:position = -rank,rank ∈ [0, 1] 线性映射到 position ∈ [-1, 0]。
    中段(rank ≈ 0.5)的票天天在 0.4-0.6 之间抖,每次都转化成仓位变化,是 turnover 元凶。

    三种中段压 0 的映射函数:

      Q1 立方中心化 power(2*rank-1, 3)
         - rank=0.5 → 0;  rank=0.9 → 0.512;  rank=1.0 → 1
         - 平滑连续,无硬门槛,无边界闪烁风险
         - 中段压缩相对温和,极端值保留最多

      Q2 软截断 t=0.3  max(rank - 0.8, 0) + min(rank - 0.2, 0)
         - rank ∈ [0.2, 0.8] 完全压到 0(zeroing 60% 的票)
         - 只有尾部 20% 真有仓位
         - 更狠地降 turnover,但如果 Sharpe 塌就说明"中段票也在贡献信号"

      Q3 软截断 t=0.4  max(rank - 0.9, 0) + min(rank - 0.1, 0)
         - 更激进:只留头/尾 10%(80% 的票 position = 0)
         - 预计 turnover 最低但 Sharpe 风险最高

    所有变种外壳 ts_decay_linear(..., 10) 保持不变 —— 时间维度不动,严格对照。
    """
    out: list[Candidate] = []
    if _H5_FIELD not in available:
        return out
    rank = _H5_INNER_RANK

    # Q1 —— 立方中心化(平滑,无门槛)
    e_q1 = f"ts_decay_linear(-power(2 * {rank} - 1, 3), 10)"
    out.append(Candidate(
        e_q1, "Q", "Q1 立方中心化:-power(2*rank-1, 3)",
        {"base": "H5", "field": _H5_FIELD, "mapping": "cubic",
         "lever": "nonlinear_tail", "boundary_flicker": "none(平滑连续)"},
    ))

    # Q2 —— 软截断 t=0.3,只留头/尾 20%
    e_q2 = (f"ts_decay_linear("
            f"-(max({rank} - 0.8, 0) + min({rank} - 0.2, 0)),"
            f" 10)")
    out.append(Candidate(
        e_q2, "Q", "Q2 软截断 t=0.3:头/尾 20% 持仓,中段压 0",
        {"base": "H5", "field": _H5_FIELD, "mapping": "soft_threshold",
         "threshold": 0.3, "keep_tails": 0.2,
         "lever": "nonlinear_tail", "note": "中段 60% 票位置 ≡ 0"},
    ))

    # Q3 —— 软截断 t=0.4,只留头/尾 10%(最激进)
    e_q3 = (f"ts_decay_linear("
            f"-(max({rank} - 0.9, 0) + min({rank} - 0.1, 0)),"
            f" 10)")
    out.append(Candidate(
        e_q3, "Q", "Q3 软截断 t=0.4:头/尾 10% 持仓,中段压 0",
        {"base": "H5", "field": _H5_FIELD, "mapping": "soft_threshold",
         "threshold": 0.4, "keep_tails": 0.1,
         "lever": "nonlinear_tail", "note": "中段 80% 票位置 ≡ 0,激进版"},
    ))
    return out


def family_R(available: set) -> list[Candidate]:
    """波动率门控:trade_when 只在"冷静股票"上允许重调仓。

    研究假设:社交情绪反转在**低波动股票**上信号最干净。高波动股票的情绪通常
    是事件驱动(财报、并购、黑天鹅),反转假设失效。砍掉这部分:
      - 降 turnover:gate=False 的日子位置被冻结,机械压降
      - **可能救 Sharpe**:剔除噪声样本,边际 edge 更密

    四种"低波动"定义,各有研究含义:

      R1 own-history 自身 60 日均值以下
         - gate: ts_std_dev(returns, 20) < ts_mean(ts_std_dev(returns, 20), 60)
         - 相对于股票自己的历史:"这只票现在比它平时更冷静"
         - 时序对比,对不同波动等级的票公平

      R2 cross-sectional 行业内波动率中位数以下
         - gate: group_rank(ts_std_dev(returns, 20), industry) < 0.5
         - 对比同行业:"这只票比行业内一半的票更冷静"
         - 一半 universe 被砍,turnover 预计腰斩

      R3 cross-sectional 行业内波动率 30 分位以下
         - gate: group_rank(ts_std_dev(returns, 20), industry) < 0.3
         - 只留行业内最冷静的 30%
         - 更激进,但 universe 覆盖检查风险上升

      R4 absolute 绝对阈值 < 2% 日波动
         - gate: ts_std_dev(returns, 20) < 0.02
         - 硬门槛,好解释,但在熊市/牛市不同的 regime 下覆盖率飘
    """
    out: list[Candidate] = []
    if _H5_FIELD not in available or "returns" not in available:
        return out

    full = _H5_FULL  # H#5 完整表达式,trade_when 的 alpha 位

    # R1 —— own-history
    gate_r1 = "ts_std_dev(returns, 20) < ts_mean(ts_std_dev(returns, 20), 60)"
    out.append(Candidate(
        f"trade_when({gate_r1}, {full}, -1)", "R",
        "R1 own-history:自身 60 日均值以下才交易",
        {"base": "H5", "gate_type": "own_history", "gate": gate_r1,
         "lever": "volatility_gate",
         "note": "时序对比,对不同波动等级的股票公平"},
    ))

    # R2 —— cross-sectional 50 分位
    gate_r2 = "group_rank(ts_std_dev(returns, 20), industry) < 0.5"
    out.append(Candidate(
        f"trade_when({gate_r2}, {full}, -1)", "R",
        "R2 cross-sectional 50%:行业内波动率中位以下才交易",
        {"base": "H5", "gate_type": "xsec_rank", "gate": gate_r2,
         "cutoff": 0.5, "lever": "volatility_gate",
         "note": "一半 universe 被砍,预计 turnover 腰斩"},
    ))

    # R3 —— cross-sectional 30 分位(更激进)
    gate_r3 = "group_rank(ts_std_dev(returns, 20), industry) < 0.3"
    out.append(Candidate(
        f"trade_when({gate_r3}, {full}, -1)", "R",
        "R3 cross-sectional 30%:只留行业内最冷静 30%",
        {"base": "H5", "gate_type": "xsec_rank", "gate": gate_r3,
         "cutoff": 0.3, "lever": "volatility_gate",
         "note": "最激进,universe 覆盖检查风险"},
    ))

    # R4 —— 绝对阈值
    gate_r4 = "ts_std_dev(returns, 20) < 0.02"
    out.append(Candidate(
        f"trade_when({gate_r4}, {full}, -1)", "R",
        "R4 absolute:20 日波动率 < 2% 才交易",
        {"base": "H5", "gate_type": "absolute", "gate": gate_r4,
         "threshold": 0.02, "lever": "volatility_gate",
         "note": "硬门槛,regime 切换会使覆盖率飘"},
    ))
    return out


# ---------------------------------------------------------------------------
# 家族 T —— operating_income 破冰之后的 Fitness/Margin 救援
#    (2026-12-09 晚第六次增补)
#
# 用户在 WQ 平台手测拿到破冰:
#   `trade_when(operating_income > 0, H#5, -1)`  → Sharpe 1.28  Fitness 0.30  Margin 1.07 bps
#   平台评级 Need Improvement —— Sharpe 过门,Fitness/Margin 没过。
#
# 诊断:Sharpe=1.28 / Fitness=0.30 → sqrt(|Returns|/Turnover) ≈ 0.23
#       → |Returns|/Turnover ≈ 0.055。要把 Fitness 拉到 1.0 需要把这个比值提到
#       ≈ 0.61(约 11 倍)。两条路:**压 turnover** 或 **放大 margin per trade**。
#
# 三条战术(对应用户的 1/2/3):
#
#   #1 换池(TOP1000/TOP500)—— **不需要新公式**,miner 已经有 `--universe`
#      CLI 参数(line 253 附近)。配合 `--force` 绕过 tried.txt 即可跑同一公式
#      在不同池里的对照。小池的直觉:行业内分散度降低,per-trade 的 edge 更浓。
#
#   #2 换门控 / 叠门控 —— T2/T3 用 cap 替代 operating_income(换"profitable"为
#      "大盘"),T4/T5 用 compound and(..., ...) 把两种门叠起来,gate 越严
#      turnover 越低。
#
#   #3 decay 10 → 5 —— T1。信号响应变快,per-trade 的 return 预计上升(救 Margin),
#      但 turnover 大概率上升(害 Fitness)。trade-off 实测告诉我们哪边赢。
#
# 组合押注(T6)= #2 + #3,把 compound gate 和 decay=5 叠起来,看能不能两头都
# 要:tighter gate 压 turnover + shorter decay 提 margin。
#
# **注意 cap 单位**:arsenal 里 cap 的 description 是 "Daily market capitalization
# (in millions)",所以 `cap > 1000` = 市值 > $1B,`cap > 5000` = 市值 > $5B。
# ---------------------------------------------------------------------------

# 用户破冰公式的"inner payload" —— 外层 trade_when 的 alpha 位
# H#5 完整表达式(ts_decay_linear(..., 10))在 _H5_FULL 里,decay=5 版本单独给
_H5_FULL_D5 = (
    f"ts_decay_linear("
    f"-group_rank(ts_zscore(vec_avg({_H5_FIELD}), 10), industry),"
    f" 5)"
)


def family_T(available: set) -> list[Candidate]:
    """operating_income 破冰变种:换池 / 换门控 / 缩 decay。

    返回顺序设计成"baseline 在首位" —— 用 `-f T --limit 6` 跑一把,配合
    `--universe TOP1000 --force` / `--universe TOP500 --force` 分别对比三个池
    的 T0-T5 全套指标。
    """
    required = {_H5_FIELD, "operating_income", "volume", "adv20", "cap"}
    missing = [f for f in required if f not in available]
    out: list[Candidate] = []
    if missing:
        print(f"[Family T 跳过构造] arsenal 缺字段: {missing}", file=sys.stderr)
        return out

    # T0 —— 用户破冰 baseline(平台手测 Sharpe=1.28)
    # 列在首位是故意的:用 `--universe TOP1000/TOP500 --force` 可以让这条公式
    # 在三个池里都跑一遍,直接做 universe 对照。
    e_t0 = f"trade_when(operating_income > 0, {_H5_FULL}, -1)"
    out.append(Candidate(
        e_t0, "T", "T0 baseline:operating_income > 0 + decay=10(破冰公式)",
        {"gate": "operating_income > 0", "decay_w": 10,
         "lever": "baseline",
         "note": "首位 —— 跑 --universe TOP1000/TOP500 --force 做换池对照"},
    ))

    # T1 —— 缩 decay 到 5(答用户 #3)
    e_t1 = f"trade_when(operating_income > 0, {_H5_FULL_D5}, -1)"
    out.append(Candidate(
        e_t1, "T", "T1 decay=5:信号响应变快,救 Margin(可能害 turnover)",
        {"gate": "operating_income > 0", "decay_w": 5,
         "lever": "decay_shortening",
         "note": "trade-off:per-trade return ↑ vs turnover ↑"},
    ))

    # T2 —— 换门:cap > 1000 ($1B 市值底)
    e_t2 = f"trade_when(cap > 1000, {_H5_FULL}, -1)"
    out.append(Candidate(
        e_t2, "T", "T2 换门:cap > $1B 替代 operating_income",
        {"gate": "cap > 1000", "cap_floor_mm": 1000, "decay_w": 10,
         "lever": "gate_swap",
         "note": "从'赚钱的公司'换成'大公司',不同 edge 假设"},
    ))

    # T3 —— 换门:cap > 5000 ($5B 大盘)
    e_t3 = f"trade_when(cap > 5000, {_H5_FULL}, -1)"
    out.append(Candidate(
        e_t3, "T", "T3 换门:cap > $5B(大盘股)替代 operating_income",
        {"gate": "cap > 5000", "cap_floor_mm": 5000, "decay_w": 10,
         "lever": "gate_swap",
         "note": "更严的 cap 门,减少 universe 约 60-70%"},
    ))

    # T4 —— compound:operating_income AND volume > adv20
    gate_t4 = "and(operating_income > 0, volume > adv20)"
    e_t4 = f"trade_when({gate_t4}, {_H5_FULL}, -1)"
    out.append(Candidate(
        e_t4, "T", "T4 叠门:operating_income AND volume > adv20",
        {"gate": gate_t4, "decay_w": 10,
         "lever": "gate_compound",
         "note": "赚钱 + 当日有流动性,gate 最严"},
    ))

    # T5 —— compound:operating_income AND cap > 1000
    gate_t5 = "and(operating_income > 0, cap > 1000)"
    e_t5 = f"trade_when({gate_t5}, {_H5_FULL}, -1)"
    out.append(Candidate(
        e_t5, "T", "T5 叠门:operating_income AND cap > $1B",
        {"gate": gate_t5, "decay_w": 10,
         "lever": "gate_compound",
         "note": "赚钱 + 大盘,结构性 edge 叠加"},
    ))

    # T6 —— #2 + #3 组合押注:compound gate AND decay=5
    gate_t6 = "and(operating_income > 0, volume > adv20)"
    e_t6 = f"trade_when({gate_t6}, {_H5_FULL_D5}, -1)"
    out.append(Candidate(
        e_t6, "T", "T6 **双押**:compound gate + decay=5(Fitness/Margin 双救)",
        {"gate": gate_t6, "decay_w": 5,
         "lever": "gate_compound + decay_shortening",
         "note": "最激进的双管齐下 —— 如果 T6 过门,就是本轮最优路径"},
    ))

    return out


# ---------------------------------------------------------------------------
# 家族 U —— 2019 慢牛 regime 修复
#    (2026-12-09 晚第七次增补)
#
# 用户在 TOP1000 把 trade_when(volume > adv20, H5, -1) 跑到 Sharpe=1.54 /
# Turnover=27% / Margin=4.36bps。Fitness 0.72,差临门一脚。
#
# 平台诊断暴露了真正的瓶颈:
#   2019 Sharpe = -1.17(慢牛,方向性强,低波动)
#   2020-2022 Sharpe > 1.70
# 所有指标的总损耗都压在 2019 这一年上。社交情绪反转在**趋势性慢牛**里失效:
#   - 高情绪的票本来就是涨势股,反转假设让你空它们 → 它们继续涨 → 亏
#   - 低情绪的票没人关注 → 继续被忽视 → 不涨 → 多头腿空转
#
# 四条思路(用户点名):
#   #1 regime 滤镜 —— 只在高波动 regime 交易(2019 这种低波年份直接 flat)
#   #2 trend-aware —— 只在"单股跌破均线"时反转,上涨趋势不反转
#   #3 asymmetric L/S —— 只做多 或 只做空(2019 空头亏钱 → 只做多应该救)
#   #4 fundamental overlay —— cap > $2B 只在大盘股上做反转
#
# **技术警告:asymmetric L/S 必须用居中信号**。原始 H#5 的 `-group_rank(...)`
# 在 [-1, 0],`max(-rank, 0) ≡ 0` 永远,等价于关掉 Alpha。所以 U5/U6 用
# `0.5 - group_rank(...)` 把信号居中到 [-0.5, 0.5] 再做 max/min。数学上
# 和原式在平台 INDUSTRY 中性化之后**完全等价**,但在公式内部可以切 L/S 了。
#
# 跑法:全部搭在用户 TOP1000 champion 的骨架上 —— `volume > adv20` 保留,
# 在它之上**再叠**条件。期待 2-3 条能把 2019 的 -1.17 Sharpe 拉到 0 附近,
# Fitness 整体顶过 1.0。
# ---------------------------------------------------------------------------

# 居中版 H#5 内核 —— 用于 U5/U6 的 asymmetric L/S
# 注意用 ( ) 包起来,因为后面会放到 max/min 的第一位,避免优先级歧义
_H5_CENTERED_RANK = f"(0.5 - {_H5_INNER_RANK})"


def family_U(available: set) -> list[Candidate]:
    """2019 慢牛 regime 修复:在 champion 上叠 regime/trend/asym/cap 过滤。"""
    required = {_H5_FIELD, "volume", "adv20", "returns", "close", "cap"}
    missing = [f for f in required if f not in available]
    out: list[Candidate] = []
    if missing:
        print(f"[Family U 跳过构造] arsenal 缺字段: {missing}", file=sys.stderr)
        return out

    liquidity = "volume > adv20"  # 用户 champion 的基础门,所有 U 变种都带

    # =======================================================================
    # 思路 #1 —— regime 滤镜(波动率)
    # =======================================================================

    # U1 —— own-history 高波动 regime:当前 20 日波动率 > 自己 60 日均值
    #        2019 本就是低波年份,这条应该在 2019 很少触发,整体样本偏向 2020-2022
    gate_u1 = (f"and({liquidity},"
               f" ts_std_dev(returns, 20) > ts_mean(ts_std_dev(returns, 20), 60))")
    e_u1 = f"trade_when({gate_u1}, {_H5_FULL}, -1)"
    out.append(Candidate(
        e_u1, "U", "U1 regime:own-history 高波动 + volume gate",
        {"base": "champion-TOP1000", "approach": "regime",
         "gate": gate_u1, "lever": "regime_own_history_vol",
         "hypothesis": "2019 低波年份会被 freeze 掉,2020-2022 保留全部采样"},
    ))

    # U2 —— 绝对阈值 regime:20 日波动率 > 2%(大致对应 32% 年化)
    #        2019 大盘年化波动 ~12%,很多票都在 15-20% → 这条会把 2019 大量剔除
    gate_u2 = f"and({liquidity}, ts_std_dev(returns, 20) > 0.02)"
    e_u2 = f"trade_when({gate_u2}, {_H5_FULL}, -1)"
    out.append(Candidate(
        e_u2, "U", "U2 regime:绝对阈值 20 日波动率 > 2%(日波) + volume gate",
        {"base": "champion-TOP1000", "approach": "regime",
         "gate": gate_u2, "lever": "regime_absolute_vol",
         "hypothesis": "硬门槛,regime switch 下覆盖率会飘,但可解释性高"},
    ))

    # =======================================================================
    # 思路 #2 —— trend-aware:只在单股跌破均线时反转
    # =======================================================================

    # U3 —— if_else 显式零仓:上涨趋势里 position=0,下跌时才反转
    #        跟 U4 的区别:U3 显式零仓,U4 冻结旧仓位(trade_when 语义)
    inner_u3 = f"if_else(close > ts_mean(close, 60), 0, {_H5_FULL})"
    e_u3 = f"trade_when({liquidity}, {inner_u3}, -1)"
    out.append(Candidate(
        e_u3, "U", "U3 trend:if_else 上涨趋势时 position=0,跌破 MA60 才反转",
        {"base": "champion-TOP1000", "approach": "trend_aware",
         "lever": "if_else_zero_in_uptrend",
         "hypothesis": "2019 大部分股票 close>MA60 → position=0 → 止损"},
    ))

    # U4 —— 把 close < MA60 塞进 trade_when 的 gate:上涨时冻结仓位(非零)
    gate_u4 = f"and({liquidity}, close < ts_mean(close, 60))"
    e_u4 = f"trade_when({gate_u4}, {_H5_FULL}, -1)"
    out.append(Candidate(
        e_u4, "U", "U4 trend:close < MA60 加入 gate(上涨时冻结仓位)",
        {"base": "champion-TOP1000", "approach": "trend_aware",
         "gate": gate_u4, "lever": "trade_when_trend_gate",
         "hypothesis": "和 U3 对比:冻结 vs 显式归零,看哪个 regime 响应更干净"},
    ))

    # =======================================================================
    # 思路 #3 —— asymmetric L/S(**必须用居中信号 (0.5 - rank)**)
    # =======================================================================

    # U5 —— 只做多:max(centered_rank, 0),高情绪票不再被空(救 2019)
    inner_u5 = f"ts_decay_linear(max({_H5_CENTERED_RANK}, 0), 10)"
    e_u5 = f"trade_when({liquidity}, {inner_u5}, -1)"
    out.append(Candidate(
        e_u5, "U", "U5 **只做多**:低情绪票反向长仓,高情绪票 position=0",
        {"base": "champion-TOP1000", "approach": "asymmetric_long",
         "lever": "long_only_max_clip",
         "hypothesis": "2019 空头亏钱 → 砍掉空头,多头 Sharpe 全年抬升",
         "technical_note": "必须用居中信号 0.5-rank,否则 max(负,0)≡0"},
    ))

    # U6 —— 只做空:min(centered_rank, 0),对照控制组
    inner_u6 = f"ts_decay_linear(min({_H5_CENTERED_RANK}, 0), 10)"
    e_u6 = f"trade_when({liquidity}, {inner_u6}, -1)"
    out.append(Candidate(
        e_u6, "U", "U6 只做空(对照组):高情绪票反向空仓,低情绪票 position=0",
        {"base": "champion-TOP1000", "approach": "asymmetric_short",
         "lever": "short_only_min_clip",
         "hypothesis": "2019 空头腿预计重灾区,对照组确认 2019 问题根源"},
    ))

    # =======================================================================
    # 思路 #4 —— fundamental overlay:只在大盘股上做反转
    # =======================================================================

    # U7 —— 大盘股限制:cap > 2000M($2B)+ volume > adv20
    gate_u7 = f"and({liquidity}, cap > 2000)"
    e_u7 = f"trade_when({gate_u7}, {_H5_FULL}, -1)"
    out.append(Candidate(
        e_u7, "U", "U7 大盘股限制:cap > $2B + volume gate",
        {"base": "champion-TOP1000", "approach": "large_cap_only",
         "gate": gate_u7, "cap_floor_mm": 2000, "lever": "cap_filter",
         "hypothesis": "大盘股社交情绪更多反映机构 flow,反转假设更稳",
         "universe_note": "TOP1000 本身已大盘,叠 cap>2000 实际 universe ≈ TOP500"},
    ))

    # =======================================================================
    # 思路 #5(未点名,但策略最有胜算)—— 组合押注:只做多 × regime 高波
    # =======================================================================

    # U8 —— 双押组合:只做多 + own-history 高波动 regime
    #        2019 的两大问题(空头腿 + 低波)一起砍掉
    inner_u8 = f"ts_decay_linear(max({_H5_CENTERED_RANK}, 0), 10)"
    gate_u8 = (f"and({liquidity},"
               f" ts_std_dev(returns, 20) > ts_mean(ts_std_dev(returns, 20), 60))")
    e_u8 = f"trade_when({gate_u8}, {inner_u8}, -1)"
    out.append(Candidate(
        e_u8, "U", "U8 **双押**:只做多 × regime 高波(2019 双重保险)",
        {"base": "champion-TOP1000", "approach": "long_only + regime",
         "gate": gate_u8, "lever": "long_only_x_high_vol",
         "hypothesis": "2019 两个问题根源(空头 + 低波)一起砍 —— 最有胜算"},
    ))

    return out


# ---------------------------------------------------------------------------
# 家族 W —— 分析师金矿(analyst4 × fundamental2 高覆盖字段,Day 4)
#
# 目标:Good 级(Sharpe>1.5 / Fitness>1.2)。分析师数据按季度/事件更新,天然低换手。
# 4 个逻辑 × 2 条变种 = 8 条。字段全部来自 analyst4,coverage 均 ≥0.99(见 vault 的
# 「高覆盖率字段清单」),eps_previous_estimate_value 是 VECTOR,必须 vec_avg。
#
#   W1 盈利预期修正   : EPS 一致预期 60 日变化 / 相对上一次预期的修正幅度
#   W2 业绩超预期     : (实际 - 预期均值)/|预期均值|,分母加地板防 0 附近爆炸
#   W3 现金流收益率   : 每股现金流指引 / close,及其时间序列分位
#   W4 分析师×散户背离: 分析师上调 + 社媒情绪低 → 做多(背离)
#
# 注意:
#   - W2 的 anl4_qfv4_eps_mean 究竟是"刚公布那一季"的预期还是"下一季"的预期,字段描述
#     没说清,以回测为准;若 Sharpe 反常,优先怀疑错期。
#   - W3 与 Day 1 ACTIVE 的 leExgkr2(operating_income/cap)同属"价值/规模"结构,
#     提交前必须看池内相关性,别默认它正交。
#   - W4 用户原话在逻辑描述处被截断,公式为我按"背离"语义补的,请确认。
# ---------------------------------------------------------------------------

def family_W(available: set) -> list[Candidate]:
    name = "分析师金矿 W(盈利修正/超预期/现金流/分析师×散户)"
    need = {
        "W1": ["earnings_per_share_average", "eps_previous_estimate_value"],
        "W2": ["actual_eps_value_quarterly", "anl4_qfv4_eps_mean"],
        "W3": ["cashflow_per_share_max_guidance", "close"],
        "W4": ["earnings_per_share_average", "scl12_sentiment"],
    }
    ok = {k: all(f in available for f in v) for k, v in need.items()}
    out: list[Candidate] = []

    def add(expr: str, **params):
        out.append(Candidate(expr, "W", name, params))

    if ok["W1"]:
        add("group_rank(ts_delta(earnings_per_share_average, 60), subindustry)",
            logic="W1", variant="eps_delta60")
        add("group_rank((earnings_per_share_average - vec_avg(eps_previous_estimate_value))"
            " / (abs(vec_avg(eps_previous_estimate_value)) + 0.01), industry)",
            logic="W1", variant="rev_vs_prev")
    if ok["W2"]:
        add("group_rank((actual_eps_value_quarterly - anl4_qfv4_eps_mean)"
            " / abs(anl4_qfv4_eps_mean), industry)",
            logic="W2", variant="surprise_pct")
        add("group_rank(ts_decay_linear((actual_eps_value_quarterly - anl4_qfv4_eps_mean)"
            " / (abs(anl4_qfv4_eps_mean) + 0.01), 20), subindustry)",
            logic="W2", variant="surprise_decay20")
    if ok["W3"]:
        add("group_rank(cashflow_per_share_max_guidance / close, industry)",
            logic="W3", variant="cfy")
        add("group_rank(ts_rank(cashflow_per_share_max_guidance / close, 126), subindustry)",
            logic="W3", variant="cfy_tsrank126")
    if ok["W4"]:
        add("group_rank(ts_delta(earnings_per_share_average, 60), industry)"
            " - group_rank(ts_zscore(scl12_sentiment, 20), industry)",
            logic="W4", variant="rank_diff")
        add("trade_when(ts_rank(scl12_sentiment, 20) < 0.3,"
            " group_rank(ts_delta(earnings_per_share_average, 60), subindustry), -1)",
            logic="W4", variant="gate_low_sentiment")
    return out


# ---------------------------------------------------------------------------
# 家族 X —— 冷门财务异象矿脉(fundamental2/fundamental6,Day 4 第二轮)
#
# 背景:Family W(analyst 一致预期赛道)全军覆没,最佳 Sharpe 仅 0.01,判定为噪音 ——
# 赛道太拥挤 + 数据对齐可疑。改方向挖四条有学术文献支撑但较少被直接套用的异象:
# 应计异象 / 资产扩张异象 / 股权稀释 / 递延税款+经营租赁隐性负债。
#
# 字段替换说明(CSV 里没有 net_income / total_assets_amount 这两个确切 id):
#   - "net_income"        → net_profit_loss  (fundamental2, coverage 0.597)
#   - "total_assets_amount" → assets          (fundamental6, coverage 0.5;
#                                              该 id 在 CSV 里属于 analyst 类目下同名
#                                              重复字段,这里用的是 fundamental 版本)
#   - cash_flow_operations → cashflow_op      (fundamental6, coverage 0.5)
#   两边都只有约一半覆盖,X1/X2 的截面宽度天然受限,回测时留意样本量。
#
#   X1 应计异象   : -(净利润 - 经营现金流) / 总资产,应计/资产比越高越做空
#   X2 资产扩张   : -总资产 250 日变化,扩张越猛越做空
#   X3 股权稀释   : -流通股数 250 日变化,增发越多越做空
#   X4 隐性负债   : 递延税款负债 / 总资产 + 经营租赁负债年化项 / 总资产,两种隐藏杠杆分别测
# ---------------------------------------------------------------------------

def family_X(available: set) -> list[Candidate]:
    name = "冷门财务异象 X(应计/资产扩张/股权稀释/递延税款+经营租赁)"
    need = {
        "X1": ["net_profit_loss", "cashflow_op", "assets"],
        "X2": ["assets"],
        "X3": ["common_stock_shares_outstanding_count"],
        "X4a": ["deferred_tax_liabilities_total_4", "assets"],
        "X4b": ["operating_leases_minimum_payments_due_year2", "assets"],
    }
    ok = {k: all(f in available for f in v) for k, v in need.items()}
    out: list[Candidate] = []

    def add(expr: str, **params):
        out.append(Candidate(expr, "X", name, params))

    if ok["X1"]:
        add("-group_rank((net_profit_loss - cashflow_op) / assets, industry)",
            logic="X1", variant="accruals_industry")
        add("-group_rank((net_profit_loss - cashflow_op) / assets, subindustry)",
            logic="X1", variant="accruals_subindustry")
    if ok["X2"]:
        add("-group_rank(ts_delta(assets, 250), industry)",
            logic="X2", variant="asset_growth_industry")
        add("-group_rank(ts_delta(assets, 250) / ts_delay(assets, 250), subindustry)",
            logic="X2", variant="asset_growth_pct_subindustry")
    if ok["X3"]:
        add("-group_rank(ts_delta(common_stock_shares_outstanding_count, 250), industry)",
            logic="X3", variant="dilution_abs_industry")
        add("-group_rank(ts_delta(common_stock_shares_outstanding_count, 250)"
            " / ts_delay(common_stock_shares_outstanding_count, 250), subindustry)",
            logic="X3", variant="dilution_pct_subindustry")
    if ok["X4a"]:
        add("group_rank(deferred_tax_liabilities_total_4 / assets, industry)",
            logic="X4", variant="deferred_tax_industry")
    if ok["X4b"]:
        add("group_rank(operating_leases_minimum_payments_due_year2 / assets, industry)",
            logic="X4", variant="operating_lease_industry")
    return out


# ---------------------------------------------------------------------------
# 家族 Y —— 经营租赁信号调参(X4b 破局者,Sharpe 0.90 / Turnover 0.0198 / Fitness 0.50)
#
# 基准(来自 day3_sentiment_results.jsonl,alpha=kqvZa0Wk,universe=TOP1000):
#   group_rank(operating_leases_minimum_payments_due_year2 / assets, industry)
#   Sharpe=0.90  Fitness=0.50  Turnover=0.0198  本地 verdict=DROP(Sharpe<1.25)
#
# 低换手是硬优点,但 Fitness 0.50 离 1.2 目标还远,Sharpe 0.90 离 1.5 也还差一截 ——
# 这批调参是"结构性探索",不是"稳过",大概率仍需再迭代。5 条变种覆盖三个维度:
#   - 分母替换(assets → cap / sales):换一种"规模"口径,测试是否对 beta/估值更敏感
#   - 极性反转:若真实机制是"长租赁负债占比越高,规避负债炸弹的股票反而更安全",
#     则应为正号;当前 +group_rank 已经是"负债占比高→排序高→做多"的方向,
#     反转测试空方向是否更吻合"负债地雷"原始假设(负债高做空)
#   - universe 切换(TOP3000 / TOP500):与分母/符号变种正交,
#     **用 --pick 对基准表达式本身重跑**,不生成新表达式(见下方运行命令)
# ---------------------------------------------------------------------------

def family_Y(available: set) -> list[Candidate]:
    name = "经营租赁信号调参 Y(X4b 衍生:分母替换 + 极性反转)"
    need = {
        "Y_cap": ["operating_leases_minimum_payments_due_year2", "cap"],
        "Y_sales": ["operating_leases_minimum_payments_due_year2", "sales"],
        "Y_sign": ["operating_leases_minimum_payments_due_year2", "assets"],
    }
    ok = {k: all(f in available for f in v) for k, v in need.items()}
    out: list[Candidate] = []

    def add(expr: str, **params):
        out.append(Candidate(expr, "Y", name, params))

    if ok["Y_cap"]:
        add("group_rank(operating_leases_minimum_payments_due_year2 / cap, industry)",
            logic="X4_variant", variant="denom_cap", base_fingerprint="a0c7bbc4cda7")
    if ok["Y_sales"]:
        add("group_rank(operating_leases_minimum_payments_due_year2 / sales, industry)",
            logic="X4_variant", variant="denom_sales", base_fingerprint="a0c7bbc4cda7")
    if ok["Y_sign"]:
        add("-group_rank(operating_leases_minimum_payments_due_year2 / assets, industry)",
            logic="X4_variant", variant="sign_flip", base_fingerprint="a0c7bbc4cda7")
    return out


# ---------------------------------------------------------------------------
# 家族 Z —— 王牌变种(今天已提交、平台实测 Sharpe 2.16 / Fitness 1.65 的种子的参数增强)
#
# 原式(未在本脚本的 tried.txt / day3_sentiment_results.jsonl 中找到记录,
# 是用户在 WQ 平台直接实测报回的数字,本脚本无法本地复核这两个指标 —— 这批变种
# 都是相对"用户报告的基准"做结构调整,不是相对本地可验证的历史记录):
#   if_else(rank(ts_mean(vec_avg(nws12_afterhsz_sl), 20)) > 0.5,
#           group_rank(ts_rank(operating_income/cap, 126), industry), 0)
#
#   Z1 极端分布   : signed_power(原式, 2) —— 整条表达式外包平方(保留符号),
#                   把仓位往两端挤,期望拉 Sharpe/Fitness,代价是可能推高 turnover
#   Z2 抗极值截断 : winsorize(原式, std=3) —— 比默认 std=4 更严,砍掉尾部极端仓位
#   Z3 情绪换源   : 新闻情绪 nws12_afterhsz_sl → 社交情绪向量 scl12_sentvec,
#                   门控逻辑不变,只换触发信号的数据源
#   Z4 双层过滤   : 在新闻情绪门之后再叠一层 trade_when(ts_rank(volume,20)>0.5, ...),
#                   只有"新闻情绪高 且 成交量活跃"两条都满足才持仓,否则 0
#   Z5 换池验证   : 原式一字不改,只用于在 --universe TOP3000 下重新走一遍本脚本的
#                   回测+评估+落盘流程(原式此前没经过这条 pipeline,这里是它在
#                   本脚本里的首次记录,因此走正常 tried.txt 去重不会被当成重复跳过)
# ---------------------------------------------------------------------------

_Z_BASE = ("if_else(rank(ts_mean(vec_avg(nws12_afterhsz_sl), 20)) > 0.5, "
           "group_rank(ts_rank(operating_income/cap, 126), industry), 0)")


def family_Z(available: set) -> list[Candidate]:
    name = "王牌变种 Z(signed_power/winsorize/情绪换源/双层过滤/换池验证)"
    need = {
        "Z_core": ["nws12_afterhsz_sl", "operating_income", "cap"],
        "Z3": ["scl12_sentvec", "operating_income", "cap"],
        "Z4": ["nws12_afterhsz_sl", "operating_income", "cap", "volume"],
    }
    ok = {k: all(f in available for f in v) for k, v in need.items()}
    out: list[Candidate] = []

    def add(expr: str, **params):
        out.append(Candidate(expr, "Z", name, params))

    if ok["Z_core"]:
        add(f"signed_power({_Z_BASE}, 2)",
            logic="Z1", variant="signed_power_2", source_note="unverified_locally")
        add(f"winsorize({_Z_BASE}, std=3)",
            logic="Z2", variant="winsorize_std3", source_note="unverified_locally")
        add(_Z_BASE,
            logic="Z5", variant="universe_top3000_check", source_note="unverified_locally")
    if ok["Z3"]:
        add("if_else(rank(ts_mean(vec_avg(scl12_sentvec), 20)) > 0.5, "
            "group_rank(ts_rank(operating_income/cap, 126), industry), 0)",
            logic="Z3", variant="sentiment_source_swap", source_note="unverified_locally")
    if ok["Z4"]:
        add("if_else(rank(ts_mean(vec_avg(nws12_afterhsz_sl), 20)) > 0.5, "
            "trade_when(ts_rank(volume, 20) > 0.5, "
            "group_rank(ts_rank(operating_income/cap, 126), industry), 0), 0)",
            logic="Z4", variant="double_gate_volume", source_note="unverified_locally")
    return out


# ---------------------------------------------------------------------------
# 家族 V —— "Good 骨架"衍生(用户观察到的一条平台 Good 评级因子的结构仿制)
#
# 原式(用户从平台上看到的 Good 因子,本脚本同样无法本地复核其平台评级):
#   rank(-(((close - low) - (high - close)) / (high - low)))
#     * rank(volume / ts_mean(volume, 20))
#     + 0.50 * group_rank(ts_rank(earnings_per_share_average / close, 252), subindustry)
#   即「CLV 反转 × 量能过滤 + 0.5×长线估值(EP ts_rank 252)」。
#
# 每条变种只动一个自由度,方便事后归因是哪个零件在起作用,而不是把换子+换权重
# 混在一条表达式里猜:
#   V1 CLV → 短期反转 ts_delta(close,5)   (保留量能 + EP,权重 0.5)
#   V2 CLV → 短期反转 returns              (保留量能 + EP,权重 0.5)
#   V3 EP/close → operating_income/cap    (保留 CLV + 量能,权重 0.5,昨天挖到的口径)
#   V4 EP/close → ebitda/enterprise_value (保留 CLV + 量能,权重 0.5,另一个估值口径)
#   V5 权重 0.50 → 0.30                    (结构不变,只压估值项权重)
#   V6 权重 0.50 → 0.70                    (结构不变,只拉高估值项权重)
#
# 注:(high-low) 做分母,若某票当天 high==low(极端停牌/无波动)会产生除零/NaN,
# 这是原始骨架自带的风险,不是本家族引入的新问题。
# ---------------------------------------------------------------------------

_V_CLV = "rank(-(((close - low) - (high - close)) / (high - low)))"
_V_VOL = "rank(volume / ts_mean(volume, 20))"
_V_EP = "group_rank(ts_rank(earnings_per_share_average / close, 252), subindustry)"
_V_OI = "group_rank(ts_rank(operating_income / cap, 252), subindustry)"
_V_EBITDA_EV = "group_rank(ts_rank(ebitda / enterprise_value, 252), subindustry)"
_V_REV_TSDELTA = "-rank(ts_delta(close, 5))"
_V_REV_RETURNS = "-rank(returns)"


def family_V(available: set) -> list[Candidate]:
    name = "Good 骨架衍生 V(反转换子 / 估值换口径 / 权重 0.3-0.7)"
    need = {
        "core": ["close", "low", "high", "volume", "earnings_per_share_average"],
        "oi": ["operating_income", "cap"],
        "ebitda_ev": ["ebitda", "enterprise_value"],
        "returns": ["returns"],
    }
    ok = {k: all(f in available for f in v) for k, v in need.items()}
    out: list[Candidate] = []

    def add(expr: str, **params):
        out.append(Candidate(expr, "V", name, params))

    if ok["core"]:
        if ok["returns"]:
            add(f"{_V_REV_TSDELTA} * {_V_VOL} + 0.50 * {_V_EP}",
                logic="V1", variant="clv_to_tsdelta5")
            add(f"{_V_REV_RETURNS} * {_V_VOL} + 0.50 * {_V_EP}",
                logic="V2", variant="clv_to_returns")
        if ok["oi"]:
            add(f"{_V_CLV} * {_V_VOL} + 0.50 * {_V_OI}",
                logic="V3", variant="ep_to_oi_cap")
        if ok["ebitda_ev"]:
            add(f"{_V_CLV} * {_V_VOL} + 0.50 * {_V_EBITDA_EV}",
                logic="V4", variant="ep_to_ebitda_ev")
        add(f"{_V_CLV} * {_V_VOL} + 0.30 * {_V_EP}",
            logic="V5", variant="weight_0.30")
        add(f"{_V_CLV} * {_V_VOL} + 0.70 * {_V_EP}",
            logic="V6", variant="weight_0.70")
    return out


# ---------------------------------------------------------------------------
# 家族 O —— 结构性新骨架(放弃 CLV×量能,Family V 全军 vs 已 ACTIVE 的 wp3Mg1Wv 撞车后的重建)
#
# 诊断回顾:wp3Mg1Wv(已 ACTIVE,Sharpe 2.27)本身就是
#   rank(-(((close-low)-(high-close))/(high-low))) * rank(volume/ts_mean(volume,20)) * ...
#   Family V 只在这条骨架上调权重/换估值分母,对 ACTIVE 相关 0.72~0.95,全部会在平台挂
#   SELF_CORRELATION。这次不保留 CLV 或量能过滤任何一部分,换四条结构不同的左半边:
#
#   O1 纯量价均值回归   : -rank(ts_delta(close, 20))                         (20日超买/超卖)
#   O2 均线偏离反转     : -group_rank(close/ts_mean(close,60) - 1, industry) (偏离60日均线)
#   O3a 事件门控(新闻)  : trade_when(新闻情绪>0.5, 估值因子, 0) —— 不含任何反转项
#   O3b 事件门控(期权)  : trade_when(call IV 分位>0.5, 估值因子, 0) —— 用 IV 当开关
#   O4a 算子替换         : O1 骨架,ts_rank(估值,252) 换成 ts_zscore(估值,252)
#   O4b 非线性整形       : O1 骨架整体套 signed_power(..., 2)
#
# O4a/O4b 固定搭配 O1 的反转项,只变一个自由度,方便事后归因;若 O1 本身就撞车,
# O4 系自然也撞,到时候换 O2 的反转项重做 O4 即可。
# ---------------------------------------------------------------------------

_O_VALUE_EP = "group_rank(ts_rank(earnings_per_share_average / close, 252), subindustry)"
_O_VALUE_EP_ZSCORE = "group_rank(ts_zscore(earnings_per_share_average / close, 252), subindustry)"
_O_LEFT_TSDELTA20 = "-rank(ts_delta(close, 20))"
_O_LEFT_MA60 = "-group_rank(close / ts_mean(close, 60) - 1, industry)"


def family_O(available: set) -> list[Candidate]:
    name = "结构性新骨架 O(弃 CLV×量能:纯反转/均线偏离/事件门控/算子替换)"
    need = {
        "core": ["close", "earnings_per_share_average"],
        "news": ["nws12_afterhsz_sl"],
        "option": ["implied_volatility_call_120"],
    }
    ok = {k: all(f in available for f in v) for k, v in need.items()}
    out: list[Candidate] = []

    def add(expr: str, **params):
        out.append(Candidate(expr, "O", name, params))

    if ok["core"]:
        add(f"{_O_LEFT_TSDELTA20} + 0.50 * {_O_VALUE_EP}",
            logic="O1", variant="mean_reversion_20d")
        add(f"{_O_LEFT_MA60} + 0.50 * {_O_VALUE_EP}",
            logic="O2", variant="ma60_deviation")
        add(f"{_O_LEFT_TSDELTA20} + 0.50 * {_O_VALUE_EP_ZSCORE}",
            logic="O4a", variant="tsrank_to_tszscore")
        add(f"signed_power({_O_LEFT_TSDELTA20} + 0.50 * {_O_VALUE_EP}, 2)",
            logic="O4b", variant="signed_power_reshape")
    if ok["core"] and ok["news"]:
        add(f"trade_when(rank(ts_mean(vec_avg(nws12_afterhsz_sl), 20)) > 0.5, {_O_VALUE_EP}, 0)",
            logic="O3a", variant="gate_news_sentiment")
    if ok["core"] and ok["option"]:
        add(f"trade_when(rank(implied_volatility_call_120) > 0.5, {_O_VALUE_EP}, 0)",
            logic="O3b", variant="gate_option_iv")
    return out


# ---------------------------------------------------------------------------
# 入口:枚举 + 去重
# ---------------------------------------------------------------------------

FAMILIES = {
    "A": family_A,
    "B": family_B,
    "C": family_C,
    "D": family_D,
    "E": family_E,
    "F": family_F,
    "G": family_G,
    "H": family_H,
    "I": family_I,
    "J": family_J,
    "K": family_K,
    "L": family_L,
    "M": family_M,
    "N": family_N,
    "P": family_P,
    "Q": family_Q,
    "R": family_R,
    "T": family_T,
    "U": family_U,
    "W": family_W,
    "X": family_X,
    "Y": family_Y,
    "Z": family_Z,
    "V": family_V,
    "O": family_O,
}

FAMILY_NAMES = {
    "A": "Buzz×Volume ts_regression  (教程方法 1)",
    "B": "Sentiment scalar ts_rank    (想法 1+2+3)",
    "C": "Sentiment vec_avg          (想法 1 — 向量平均)",
    "D": "News L/S vec_avg           (教程方法 2)",
    "E": "News mean sentiment        (想法 1+3)",
    "F": "Conditional trade_when     (想法 4)",
    "G": "轻量精选公式               (日内增补,放弃 regression 后)",
    "H": "-Family C + decay + gated   (C 翻号反向因子工坊)",
    "I": "H5 调参:z-score 窗口拉长     (20/30/60) — 已证伪,方向错",
    "J": "H5 调参:decay 窗口拉长        (20/30) — 已证伪,方向错",
    "K": "H5 调参:双层时间平滑          (ts_mean 外包) — 已证伪,方向错",
    "L": "H5 调参:换 ts_rank 长窗口     (60/126/252) — 已证伪,方向错",
    "M": "H5 调参:hump 外包过滤        (0.005/0.01/0.02/0.05) — 已证伪,M#1-9 Sharpe 塌到 0.16",
    "N": "H5 调参:trade_when 门控      (volume/buzz 阀值)",
    "P": "H5 调参:winsorize 截断 z-score (std 2/3/4)",
    "Q": "H5 调参:**非线性尾部集中**    (截面权重再分配,中段压 0)",
    "R": "H5 调参:**波动率门控**        (trade_when 只在低波动股票交易)",
    "T": "H5 调参:**operating_income 破冰变种** (换池 / 换门控 / decay=5)",
    "U": "H5 调参:**2019 regime 修复**  (regime / trend / asym L-S / cap)",
    "W": "分析师金矿(analyst4×fundamental2:盈利修正/超预期/现金流/分析师×散户)",
    "X": "冷门财务异象(应计/资产扩张/股权稀释/递延税款+经营租赁)",
    "Y": "经营租赁信号调参(X4b 衍生:分母替换 cap/sales + 极性反转)",
    "Z": "王牌变种(今日 Sharpe 2.16/Fitness 1.65 种子的参数增强)",
    "V": "Good 骨架衍生(CLV反转×量能×EP估值 骨架的 6 个单变量变种)",
    "O": "结构性新骨架(弃 CLV×量能:纯反转/均线偏离/事件门控/算子替换)",
}

# 全家族字符串 —— enumerate、CLI、miner 共用。O 和 S 跳过(S 预留给 Q+R 组合路线)。
ALL_FAMILIES = "ABCDEFGHIJKLMNPQRTUWXYZVO"


def enumerate_candidates(arsenal: dict, families: str | None = None) -> list[Candidate]:
    """按家族枚举候选,去重(按 fingerprint),返回稳定顺序的列表。

    families: ALL_FAMILIES 任意子集,传 None 等价于全家族。
    """
    available = _all_field_ids(arsenal)
    want = set((families or ALL_FAMILIES).upper())
    seen, out = set(), []
    for key in ALL_FAMILIES:
        if key not in want:
            continue
        for c in FAMILIES[key](available):
            if c.fingerprint in seen:
                continue
            seen.add(c.fingerprint)
            out.append(c)
    return out


# ---------------------------------------------------------------------------
# --dry-run CLI:只打印,不走 API
# ---------------------------------------------------------------------------

def _load_arsenal(path: Path) -> dict:
    if not path.exists():
        print(f"[错误] 找不到 arsenal:{path} —— 请先在项目根下跑 bootstrap.py")
        sys.exit(1)
    return json.loads(path.read_text())


def main():
    ap = argparse.ArgumentParser(description="Day 3 情绪/新闻 alpha 预置公式(纯本地)")
    ap.add_argument("--arsenal", default="wq_workspace/arsenal_usa.json",
                    help="arsenal_usa.json 路径")
    ap.add_argument("-f", "--families", default="ABCDEF",
                    help="要枚举的家族字母,如 AB / CDE / F(默认全部)")
    ap.add_argument("--dry-run", action="store_true",
                    help="打印候选(与不传效果相同;留着这个 flag 是为了和 miner 对齐)")
    ap.add_argument("--sample", type=int, default=3,
                    help="每个家族打印多少个样本表达式(默认 3)")
    args = ap.parse_args()

    arsenal = _load_arsenal(Path(args.arsenal))
    cands = enumerate_candidates(arsenal, args.families)

    # 按家族分桶打印
    from collections import defaultdict
    by_family: dict[str, list[Candidate]] = defaultdict(list)
    for c in cands:
        by_family[c.family].append(c)

    print(f"[arsenal] region={arsenal.get('region')} universe={arsenal.get('universe')} delay={arsenal.get('delay')}")
    print(f"[枚举] 共 {len(cands)} 条候选(families={args.families})\n")
    for key in ALL_FAMILIES:
        if key not in by_family:
            continue
        group = by_family[key]
        print(f"=== 家族 {key} — {FAMILY_NAMES[key]}  ({len(group)} 条) ===")
        for c in group[:args.sample]:
            print(f"  [{c.fingerprint}] {c.expression}")
        if len(group) > args.sample:
            print(f"  ... +{len(group) - args.sample} 条未打印")
        print()


if __name__ == "__main__":
    main()
