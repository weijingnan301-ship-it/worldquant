# 速查已搬进 Obsidian vault

这份速查的正式版现在是 vault 里的 **`worldquant/06-执行/本机速查.md`**(Obsidian 里搜 `本机速查`)。
保留一份单一来源,避免两边抄着抄着就不一致了。

Vault 入口:`worldquant/WorldQuant MOC.md`,第一次来读 `worldquant/00-开始这里.md`。

## 最常用的几条命令(完整版见 vault)

```bash
cd ~/金融科技+数字资产学习/worldquant
set -a && . ./wq.env && set +a
S=.claude/skills/wq-challenge-gold-week/scripts

python3 $S/mine.py --limit 20     # 挖矿
python3 $S/submit_daily.py        # 每日精提(逐个 y/N 人工确认)
python3 $S/check_score.py         # 查分

python3 vault_import.py           # 把 worldquant/09-收件箱/ 里的 .docx 转成笔记
python3 vault_import.py 学习worldquant的笔记.docx   # 也可以直接指定文件
```

三条记死的规则:当天分是**所有提交的平均值**(掺弱的 = 降分)· 每天只提最优 1-2 个 · 断更一天永久少一天额度。
