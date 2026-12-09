#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 Word 笔记导入 WorldQuant Obsidian vault。

用法(在项目根目录,即本文件所在目录):

    python3 vault_import.py              # 导入 vault/09-收件箱/ 里的所有 .docx
    python3 vault_import.py --dry-run    # 只打印会做什么,不动文件
    python3 vault_import.py --force      # 覆盖同名的已有笔记
    python3 vault_import.py a.docx b.docx   # 只导入指定文件

做的事:
  1. .docx → Markdown(优先 pandoc,没有就用内置的 stdlib 转换器)
  2. 加 YAML frontmatter(标题 / 来源文件 / 导入日期 / tags)
  3. 扫描正文关键词,自动插入 [[wikilink]] 指向 vault 里的概念笔记
  4. 写进 10-Word笔记/,原件归档到 附件/
  5. 在 10-Word笔记/Word 笔记索引.md 里登记一行

空文档(只有标题、没有正文)会被跳过并提示 —— 不产生空笔记。
"""

import argparse
import datetime as _dt
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
VAULT = os.path.join(HERE, "worldquant")
INBOX = os.path.join(VAULT, "09-收件箱")
NOTES = os.path.join(VAULT, "10-Word笔记")
ATTACH = os.path.join(VAULT, "附件")
INDEX = os.path.join(NOTES, "Word 笔记索引.md")

START_MARK = "<!-- IMPORT-INDEX-START -->"
END_MARK = "<!-- IMPORT-INDEX-END -->"

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# 关键词 -> vault 里的笔记名。第一次出现时替换成 [[笔记名|原词]]。
# 想加新词就在这里加一行(键是正则,值是笔记名)。
KEYWORD_LINKS = [
    (r"自相关", "可过性预测器"),
    (r"可过性", "可过性预测器"),
    (r"Fitness", "换手与 Fitness"),
    (r"turnover|换手", "换手与 Fitness"),
    (r"Sharpe", "三道提交硬门槛"),
    (r"硬门槛|三道门", "三道提交硬门槛"),
    (r"中性化|neutraliz\w*", "中性化选择"),
    (r"分母", "分母杠杆"),
    (r"骨架", "高产骨架"),
    (r"group_rank|ts_rank", "常用算子"),
    (r"universe", "每日收割策略"),
    (r"tier", "tier 锁"),
    (r"并发|K=2", "红线"),
    (r"3AM EDT|刷新", "Challenge 计分规则"),
    (r"GOLD|等级", "等级门槛"),
    (r"平均值|取平均", "当天分是平均值"),
    (r"覆盖率", "FRAME-CHECK 覆盖率纪律"),
    (r"exploit|explore|探索", "exploit 与 explore"),
    (r"活页手册", "活页手册法"),
    (r"论文", "论文投喂"),
    (r"武器库|data-fields|operators", "武器库探测"),
    (r"blend|组合", "组合法五式"),
    (r"提交|submit", "提交生命周期"),
]


# ---------------------------------------------------------------- 转换


def _docx_text_stdlib(path):
    """只用标准库把 .docx 转成粗略 Markdown(pandoc 不可用时的后备)。

    支持:段落、标题级别(Heading N / 中文样式名)、无序/有序列表、表格。
    """
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml")
    root = ET.fromstring(xml)
    body = root.find(f"{W_NS}body")
    if body is None:
        return ""

    out = []

    def para_text(p):
        return "".join(t.text or "" for t in p.iter(f"{W_NS}t"))

    def para_md(p):
        txt = para_text(p).strip()
        if not txt:
            return ""
        ppr = p.find(f"{W_NS}pPr")
        style = ""
        if ppr is not None:
            st = ppr.find(f"{W_NS}pStyle")
            if st is not None:
                style = st.get(f"{W_NS}val", "") or ""
        m = re.search(r"(?:Heading|heading|标题)\s*(\d)", style)
        if m:
            return "#" * min(int(m.group(1)) + 1, 6) + " " + txt
        if style.lower() in ("title", "标题"):
            return "## " + txt
        if ppr is not None and ppr.find(f"{W_NS}numPr") is not None:
            return "- " + txt
        return txt

    # 块之间用空行分隔,但**表格行和连续列表项必须留在同一个块里**,
    # 中间插空行会让 Obsidian 不把它当表格/当成两个列表。
    for child in body:
        tag = child.tag
        if tag == f"{W_NS}p":
            md = para_md(child)
            if not md:
                continue
            if md.startswith("- ") and out and out[-1].startswith("- "):
                out[-1] = out[-1] + "\n" + md      # 接到上一个列表块
            else:
                out.append(md)
        elif tag == f"{W_NS}tbl":
            rows = []
            for tr in child.findall(f"{W_NS}tr"):
                cells = []
                for tc in tr.findall(f"{W_NS}tc"):
                    cells.append(
                        " ".join(
                            para_text(p).strip()
                            for p in tc.findall(f"{W_NS}p")
                        ).strip()
                    )
                if cells:
                    rows.append(cells)
            if rows:
                width = max(len(r) for r in rows)
                rows = [r + [""] * (width - len(r)) for r in rows]
                lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
                lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
                out.append("\n".join(lines))       # 整张表作为一个块
    return "\n\n".join(out)


def docx_to_markdown(path):
    """返回 (markdown, 用了哪个转换器)。"""
    if shutil.which("pandoc"):
        # gfm 而不是 pandoc 自己的 markdown:ATX 标题(## x)+ 管道表格,
        # 这才是 Obsidian 认的格式。pandoc 的 markdown 会输出 setext 标题
        # (下面一行 ---)和缩进表格,在 Obsidian 里渲染不出来。
        try:
            r = subprocess.run(
                ["pandoc", "-t", "gfm", "--wrap=none", path],
                capture_output=True,
                timeout=120,
            )
            if r.returncode == 0:
                return r.stdout.decode("utf-8", "replace").strip(), "pandoc"
            sys.stderr.write(
                f"  [提示] pandoc 退出码 {r.returncode},改用内置转换器\n"
            )
        except (subprocess.TimeoutExpired, OSError) as e:
            sys.stderr.write(f"  [提示] pandoc 调用失败({e}),改用内置转换器\n")
    return _docx_text_stdlib(path).strip(), "stdlib"


# ---------------------------------------------------------------- 加链接


def _split_protected(md):
    """把正文切成 [(是否受保护, 文本)],代码块/行内代码/已有链接不改。"""
    pattern = re.compile(
        r"(```.*?```|`[^`\n]+`|\[\[[^\]]+\]\]|\[[^\]]*\]\([^)]*\))",
        re.S,
    )
    parts, last = [], 0
    for m in pattern.finditer(md):
        if m.start() > last:
            parts.append((False, md[last : m.start()]))
        parts.append((True, m.group(0)))
        last = m.end()
    if last < len(md):
        parts.append((False, md[last:]))
    return parts


def autolink(md, existing_notes):
    """每个关键词只在第一次出现处插入一个 wikilink。返回 (新正文, 命中的笔记)。

    每插入一个链接就重新切分一次 —— 否则后面的关键词会匹配到
    前面刚插进去的链接内部,产生 [[三道[[提交生命周期|提交]]硬门槛|Sharpe]] 这种嵌套。
    """
    hits = []
    for pattern, note in KEYWORD_LINKS:
        if note not in existing_notes or note in hits:
            continue
        rx = re.compile(pattern, re.I)
        parts = _split_protected(md)          # 每轮重新切,保护已插入的链接
        placed = False
        for i, (protected, text) in enumerate(parts):
            if protected:
                continue
            m = rx.search(text)
            if not m:
                continue
            word = m.group(0)
            link = f"[[{note}|{word}]]" if word != note else f"[[{note}]]"
            parts[i] = (False, text[: m.start()] + link + text[m.end() :])
            hits.append(note)
            placed = True
            break
        if placed:
            md = "".join(t for _, t in parts)
    return md, hits


# ---------------------------------------------------------------- 索引


def update_index(entries, dry_run=False):
    """把新导入的笔记登记进索引笔记的标记区块之间。"""
    if not entries or not os.path.exists(INDEX):
        return
    with open(INDEX, encoding="utf-8") as f:
        content = f.read()
    if START_MARK not in content or END_MARK not in content:
        sys.stderr.write("  [提示] 索引笔记里找不到标记区块,跳过登记\n")
        return
    head, rest = content.split(START_MARK, 1)
    _, tail = rest.split(END_MARK, 1)

    lines = []
    for e in entries:
        links = (
            " —— 涉及 " + " · ".join(f"[[{n}]]" for n in e["hits"])
            if e["hits"]
            else ""
        )
        lines.append(f"- [[{e['title']}]](导入 {e['date']}){links}")

    block = "\n".join(lines)
    new = f"{head}{START_MARK}\n{block}\n{END_MARK}{tail}"
    if dry_run:
        print(f"  [dry-run] 会在索引里登记 {len(entries)} 条")
        return
    with open(INDEX, "w", encoding="utf-8") as f:
        f.write(new)


# ---------------------------------------------------------------- 主流程


def import_one(path, existing_notes, force=False, dry_run=False):
    base = os.path.splitext(os.path.basename(path))[0]
    md, engine = docx_to_markdown(path)

    # pandoc 会把标题也输出成正文;去掉与文件名重复的首行标题。
    # 注意只能去掉首尾空行,**不能过滤掉所有空行** —— 空行就是段落分隔,
    # 全删掉会把整篇文章挤成一个段落。
    body_lines = md.splitlines()
    while body_lines and not body_lines[0].strip():
        body_lines.pop(0)
    if body_lines and body_lines[0].strip().lstrip("#").strip() == base:
        body_lines.pop(0)
    body = "\n".join(body_lines).strip()

    if not body:
        print(f"  跳过(文档是空的,只有标题或完全无正文):{os.path.basename(path)}")
        return None

    target = os.path.join(NOTES, base + ".md")
    if os.path.exists(target) and not force:
        print(f"  跳过(同名笔记已存在,要覆盖请加 --force):{base}.md")
        return None

    linked, hits = autolink(body, existing_notes)
    today = _dt.date.today().isoformat()
    fm = (
        "---\n"
        f"title: {base}\n"
        f"source: {os.path.basename(path)}\n"
        f"imported: {today}\n"
        f"converter: {engine}\n"
        "tags: [word导入, 笔记]\n"
        "---\n\n"
    )
    rel_attach = f"附件/{os.path.basename(path)}"
    footer = (
        "\n\n---\n\n"
        f"> 本笔记由 `{os.path.basename(path)}` 自动转换而来(转换器:{engine})。"
        f"原件归档在 `{rel_attach}`。\n"
        "> 回到 [[Word 笔记索引]] · [[WorldQuant MOC]]\n"
    )
    out = fm + f"# {base}\n\n" + linked + footer

    if dry_run:
        print(f"  [dry-run] 会写 {base}.md({len(body)} 字,{engine};"
              f"自动链接 {len(hits)} 个:{', '.join(hits) or '无'})")
        return {"title": base, "date": today, "hits": hits}

    with open(target, "w", encoding="utf-8") as f:
        f.write(out)
    os.makedirs(ATTACH, exist_ok=True)
    shutil.move(path, os.path.join(ATTACH, os.path.basename(path)))
    print(f"  导入 {base}.md({engine},自动链接 {len(hits)} 个)")
    return {"title": base, "date": today, "hits": hits}


def main():
    ap = argparse.ArgumentParser(description="把 Word 笔记导入 WorldQuant vault")
    ap.add_argument("files", nargs="*", help="指定 .docx(默认扫描收件箱)")
    ap.add_argument("--dry-run", action="store_true", help="只打印,不动文件")
    ap.add_argument("--force", action="store_true", help="覆盖同名笔记")
    args = ap.parse_args()

    if not os.path.isdir(VAULT):
        sys.exit(f"找不到 vault:{VAULT}")
    os.makedirs(NOTES, exist_ok=True)
    os.makedirs(INBOX, exist_ok=True)

    existing = set()
    for root, _dirs, files in os.walk(VAULT):
        if os.path.basename(root).startswith("."):
            continue
        for fn in files:
            if fn.endswith(".md"):
                existing.add(os.path.splitext(fn)[0])

    if args.files:
        targets = [os.path.abspath(p) for p in args.files]
    else:
        targets = sorted(
            os.path.join(INBOX, fn)
            for fn in os.listdir(INBOX)
            if fn.lower().endswith(".docx") and not fn.startswith("~$")
        )

    if not targets:
        print(f"收件箱是空的:{INBOX}")
        print("把 .docx 丢进去再跑一次。")
        return

    print(f"找到 {len(targets)} 个 .docx,vault 里有 {len(existing)} 篇笔记可供链接")
    if not shutil.which("pandoc"):
        print("[提示] 没装 pandoc,使用内置转换器(表格/标题支持较粗糙)。")
        print("       想要更高保真:brew install pandoc")

    entries = []
    for p in targets:
        if not os.path.exists(p):
            print(f"  找不到:{p}")
            continue
        got = import_one(p, existing, force=args.force, dry_run=args.dry_run)
        if got:
            entries.append(got)

    update_index(entries, dry_run=args.dry_run)
    print(f"\n完成:导入 {len(entries)} 篇。" + (" (dry-run,没有真的改动)" if args.dry_run else ""))


if __name__ == "__main__":
    main()
