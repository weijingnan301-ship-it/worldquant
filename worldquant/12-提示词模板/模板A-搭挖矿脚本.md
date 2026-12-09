---
title: 模板A-搭挖矿脚本
tags: [提示词模板]
用途: 一次性,搭建挖矿脚本
---

# 模板 A —— 让 AI 搭建挖矿脚本(一次性)

> 本机已有现成实现(`mine.py`),这个模板留着用于**改造搜索空间**或迁移到别的平台。

```text
你是我的量化研究助手。帮我用 Python 写一个 BRAIN alpha 挖矿脚本,要求:

1. 认证:POST /authentication 用 HTTP Basic 读环境变量里的账密(不要硬编码)。
2. 元数据:先 GET /operators 和 GET /data-fields,把"我当前 tier 实际可用"的
   算子和字段落地到本地缓存——不要假设某算子可用,一切以 API 返回为准。
3. 搜索空间(把这些做成可配置的变量,而不是写死):
   - SIGNAL 基本面比率列表 = [由我指定的一组通用比率,如 ROE、盈利收益率]
   - 分母列表 = [equity, close, assets, cap, sales, enterprise_value]
   - 时间窗列表 = [20, 60, 126, 252, 504]
   - 分组列表 = [industry, subindustry, sector, market]
   - 模板 = group_rank(ts_rank(SIGNAL, 窗口), 分组)  ← 也允许我传别的模板
4. 执行:笛卡尔积生成表达式,批量 POST /simulations,尊重 K=2 并发上限,
   轮询 status 到 COMPLETE。
5. 结果:每条读回 Sharpe/Fitness/turnover/自相关/in-sample D1,写入一个
   append 模式的 log 文件(jsonl 或 csv),字段包含表达式、参数、全部硬指标、日期。
6. 健壮性:超时/失败自动重试并记录,绝不因为一条挂掉就整批崩。

先把脚本结构和搜索空间打印给我确认,再实际跑。
```

相关:[[武器库探测]] · [[高产骨架]] · [[分母杠杆]] · [[别过度工程化]]

章索引: [[WorldQuant MOC]] · [[12-提示词模板/_索引|十二 提示词模板]]
