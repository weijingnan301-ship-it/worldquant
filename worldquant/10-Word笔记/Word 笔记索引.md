---
title: Word 笔记索引
type: 索引
tags: [moc, word导入]
updated: 2026-12-09
---

# Word 笔记索引

在 Word 里写的笔记,转成 Markdown 后汇总在这里。

## 怎么导入

1. 把 `.docx` 丢进 vault 的 `09-收件箱/`
2. 在**项目根目录**(vault 的上一层)跑:

```bash
cd ~/金融科技+数字资产学习/worldquant
python3 vault_import.py             # 真的导入
python3 vault_import.py --dry-run   # 先看会做什么
python3 vault_import.py --force     # 覆盖同名
python3 vault_import.py file.docx   # 指定文件
```

脚本会:转 Markdown 放进 `10-Word笔记/` → 加 frontmatter(标题、来源、导入日期)→ **扫内容关键词自动插入 wikilink** 指向对应概念笔记 → 原件归档 `附件/` → 在本索引登记。

## 自动链接的关键词

脚本认识:Sharpe、Fitness、turnover/换手、自相关、universe、中性化、分母、骨架、ts_rank/group_rank、tier、并发、3AM EDT、GOLD/等级、覆盖率、exploit/explore、活页手册、论文。

想加新词改 `vault_import.py` 的 `KEYWORD_LINKS` 字典。

## 已导入

<!-- IMPORT-INDEX-START -->
- [[worldquant 12.06]](导入 2026-12-06)
- [[worldquant 12.07]](导入 2026-12-08)
- [[worldquant 12.08]](导入 2026-12-09)
<!-- IMPORT-INDEX-END -->

## 相关

[[收件箱说明]] · [[本机速查]] · [[Obsidian 使用指南]]

章索引:[[WorldQuant MOC]]
