---
title: Fitness 公式
tags: [规则, 指标, 核心]
---

# Fitness 公式

```
Fitness = Sharpe × sqrt( |returns| / max(turnover, 0.125) )
```

**值得刻进脑子的一点:turnover 在根号里的分母上。** turnover 越大,Fitness 越小。

推论:一个信号预测力再好(Sharpe 高),如果每天疯狂调仓(turnover 高),Fitness 也会被拖垮。

`max(turnover, 0.125)` 这个下限意味着 **turnover 压到 0.125 以下不再有额外收益** —— 压到 ~0.10 附近就够了,再低是浪费算力。

数字直觉表和具体救法见 [[换手与 Fitness]]。

相关:[[三道提交硬门槛]]

章索引: [[WorldQuant MOC]] · [[01-规则与计分/_索引|一 规则与计分]]
