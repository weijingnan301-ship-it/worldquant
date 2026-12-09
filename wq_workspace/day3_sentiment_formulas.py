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
    "I": "H5 调参:z-score 窗口拉长     (20/30/60)",
    "J": "H5 调参:decay 窗口拉长        (20/30)",
    "K": "H5 调参:双层时间平滑          (ts_mean 外包)",
    "L": "H5 调参:换 ts_rank 长窗口     (60/126/252)",
}


def enumerate_candidates(arsenal: dict, families: str | None = None) -> list[Candidate]:
    """按家族枚举候选,去重(按 fingerprint),返回稳定顺序的列表。

    families: "ABCDEFGHIJKL" 任意子集,传 None 等价于全家族。
    """
    available = _all_field_ids(arsenal)
    want = set((families or "ABCDEFGHIJKL").upper())
    seen, out = set(), []
    for key in "ABCDEFGHIJKL":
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
    for key in "ABCDEFGHIJKL":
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
