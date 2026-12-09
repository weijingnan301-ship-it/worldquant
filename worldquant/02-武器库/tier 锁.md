---
title: tier 锁
tags: [武器库, 限制]
---

# tier 锁(tier-gating)

平台按账号 tier 逐级解锁算子、地区、universe。低等级实测会撞到两类报错:

- 用了锁住的算子 → `inaccessible operator: <name>`(常见于向量统计算子,如 `vec_stddev` 等 VECTOR-scope 算子)
- 选了锁住的地区 → `Region not available`(低等级往往只开 **USA**,EUR / ASI / CHN 需升级)

**别把这当 bug**,这是设计。等级上去,`/operators` 和 `/data-fields` 返回的清单会自动变长。

## 开局策略

1. **地区**只用 USA,**universe** 从 TOP3000 起步(小 universe 质量分往往更高)
2. **算子**只用实测返回、且 level 不高于你的那些
3. 撞到锁,不要硬刚 —— **记进待解锁清单**,等级上去再回来用。代码里维护一张本地表自动跳过

另一个硬上限不是 tier 锁但同样绕不过:**并发回测 K=2(账号级)**。见 [[红线]]。

我当前被锁的:`vec_stddev`。详见 [[我的武器库快照 2026-12-06]]。

相关:[[武器库探测]] · [[常用算子]]

章索引: [[WorldQuant MOC]] · [[02-武器库/_索引|二 武器库]]
