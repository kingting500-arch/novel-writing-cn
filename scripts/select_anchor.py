#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""高对话单整段同构锚点检索脚本（novel-writing-cn v2.4.0）。

用于轨道 B（直写模式 / 改写模式）从用户自备本地合法参考书（.txt）中，
自动筛选满足实证低 AIGC 底盘的「单整段连续、零拼贴、高对话、低 MATTR、低静默段」锚点。

硬筛条件（基于 60+ 轮真实腾讯朱雀消融实验）：
  1. 单整段连续（不含章节标题断层与分割线），默认 3,600–4,600 字；
  2. 高对话节律：对话段占比 55%–80%，最长无对话静默段 ≤ 240 字（杜绝长独白倒退）；
  3. 优质白话底盘：MATTR ≤ 71.5、二字组前50覆盖 ≥ 14.0%、虚词密度 ≥ 115/千、定语均长 ≤ 6.6；
  4. 场景拓扑过滤：支持 --keywords（正向场景动作/空间词）与 --exclude（剔除尸检/古墓/系统面板等异构词）。

用法：
    python scripts/select_anchor.py --corpus-dir ./my_books --keywords "房间,手机,敲门,走廊,老板,咖啡" --exclude "尸体,蛆虫,解剖,古墓,系统"
    python scripts/select_anchor.py --files book1.txt book2.txt --top 5 --export anchor.txt
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_novel as cn  # noqa: E402

CHAPTER_HEAD_RE = re.compile(r"^(?:第.{1,12}[章节回部卷节]|楔子|尾声|番外|序言|引子|后记)")
DIVIDER_RE = re.compile(r"^[\-\—\_\*\=☆·\s]{4,}$")
QUOTE_OPEN = ("\u201c", "「", '"')


def load_paragraphs(path: Path) -> list:
    raw = cn.read_text(path)
    out = []
    for line in raw.splitlines():
        s = line.strip()
        if len(s) < 3:
            continue
        if CHAPTER_HEAD_RE.match(s) or DIVIDER_RE.match(s):
            out.append("__BREAK__")
            continue
        out.append(s)
    return out


def has_dialogue(p: str) -> bool:
    return any(q in p for q in QUOTE_OPEN)


def scan_file(path: Path, args, kw_re, ex_re) -> list:
    paras = load_paragraphs(path)
    n = len(paras)
    hits = []
    i = 0
    while i < n - args.min_paras:
        if paras[i] == "__BREAK__":
            i += 1
            continue
        c = 0
        j = i
        broken = False
        while j < n and c < args.target_len:
            if paras[j] == "__BREAK__":
                broken = True
                break
            c += len(paras[j]) + 2
            j += 1
        if broken:
            i = j + 1
            continue
        cnt = j - i
        if args.min_paras <= cnt <= args.max_paras:
            sp = paras[i:j]
            txt = "\n\n".join(sp)
            tlen = len(txt)
            if args.min_len <= tlen <= args.max_len:
                if not (ex_re and ex_re.search(txt)):
                    dp = sum(1 for x in sp if has_dialogue(x)) * 100.0 / cnt
                    if args.min_dial <= dp <= args.max_dial:
                        ms, _, _ = cn.max_silent_stretch(sp)
                        if ms <= args.max_silent:
                            kh = len(kw_re.findall(txt)) if kw_re else 0
                            if kh >= args.min_kw:
                                m = cn.measure(txt)["m"]
                                if (
                                    m["MATTR"] <= args.max_mattr
                                    and m["二字组前50覆盖"] >= args.min_bg
                                    and m["虚词密度"] >= args.min_fw
                                    and m["定语均长"] <= args.max_attr
                                ):
                                    hits.append({
                                        "file": path.name,
                                        "path": str(path),
                                        "start": i,
                                        "end": j,
                                        "paras": cnt,
                                        "chars": tlen,
                                        "kw_hits": kh,
                                        "mattr": round(m["MATTR"], 1),
                                        "bg": round(m["二字组前50覆盖"], 1),
                                        "fw": round(m["虚词密度"], 1),
                                        "attr": round(m["定语均长"], 2),
                                        "dial_pct": round(dp, 1),
                                        "max_sil": ms,
                                        "first_person": txt.count("我"),
                                        "head": sp[0][:46],
                                        "tail": sp[-1][:46],
                                        "span": sp,
                                    })
                                    i += max(20, cnt // 2)
                                    continue
        i += args.step
    hits.sort(key=lambda x: (-x["kw_hits"], x["mattr"], -x["bg"]))
    return hits[: args.per_book]


def main():
    ap = argparse.ArgumentParser(description="高对话单整段连续锚点检索脚本（novel-writing-cn v2.4.0）")
    ap.add_argument("--corpus-dir", type=Path, default=None, help="本地合法参考书 .txt 所在目录")
    ap.add_argument("--files", type=Path, nargs="+", default=None, help="指定一本或多本本地 .txt 参考书")
    ap.add_argument("--keywords", type=str, default="", help="逗号分隔的正向场景/动作词，如 '房间,手机,敲门,走廊,老板'")
    ap.add_argument("--exclude", type=str, default="", help="逗号分隔的排除词，如 '尸体,蛆虫,解剖,古墓,系统'")
    ap.add_argument("--min-kw", type=int, default=0, help="最少命中正向关键词次数")
    ap.add_argument("--min-len", type=int, default=3500)
    ap.add_argument("--target-len", type=int, default=4100)
    ap.add_argument("--max-len", type=int, default=4800)
    ap.add_argument("--min-paras", type=int, default=40)
    ap.add_argument("--max-paras", type=int, default=120)
    ap.add_argument("--min-dial", type=float, default=55.0, help="最低对话段占比 (%%)")
    ap.add_argument("--max-dial", type=float, default=80.0, help="最高对话段占比 (%%)")
    ap.add_argument("--max-silent", type=int, default=240, help="最长连续无对话静默段上限 (字)")
    ap.add_argument("--max-mattr", type=float, default=71.5)
    ap.add_argument("--min-bg", type=float, default=14.0, help="最低二字组前50覆盖 (%%)")
    ap.add_argument("--min-fw", type=float, default=115.0, help="最低虚词密度 (/千)")
    ap.add_argument("--max-attr", type=float, default=6.6, help="最高定语均长")
    ap.add_argument("--step", type=int, default=10, help="滑动步长（段）")
    ap.add_argument("--per-book", type=int, default=4, help="每本书最多保留候选数")
    ap.add_argument("--top", type=int, default=15, help="总共展示前 N 条")
    ap.add_argument("--export", type=Path, default=None, help="将排名第 1 的连续锚点导出到指定文件")
    ap.add_argument("--pick", type=int, default=1, help="配合 --export 导出第 K 条候选（从 1 开始）")
    args = ap.parse_args()

    files = []
    if args.files:
        files.extend(args.files)
    if args.corpus_dir:
        files.extend(sorted(args.corpus_dir.glob("*.txt")))
    if not files:
        print("请通过 --corpus-dir 或 --files 提供本地合法 .txt 参考书。", file=sys.stderr)
        sys.exit(1)

    kw_list = [w.strip() for w in re.split(r"[,，|]", args.keywords) if w.strip()]
    ex_list = [w.strip() for w in re.split(r"[,，|]", args.exclude) if w.strip()]
    kw_re = re.compile("|".join(re.escape(w) for w in kw_list)) if kw_list else None
    ex_re = re.compile("|".join(re.escape(w) for w in ex_list)) if ex_list else None

    all_hits = []
    for fp in files:
        if fp.exists() and fp.is_file():
            all_hits.extend(scan_file(fp, args, kw_re, ex_re))

    all_hits.sort(key=lambda x: (-x["kw_hits"], x["mattr"], -x["bg"], x["max_sil"]))
    print(f"扫描 {len(files)} 本书，命中符合 E8 低 AI 底盘的单整段连续锚点：{len(all_hits)} 条")
    for rank, h in enumerate(all_hits[: args.top], 1):
        print(
            f"  #{rank:02d} {h['file']:<18s} [{h['start']:5d}:{h['end']:5d}] "
            f"{h['paras']:3d}p {h['chars']:4d}c | kw={h['kw_hits']:2d} MATTR={h['mattr']:4.1f} "
            f"BG={h['bg']:4.1f}% FW={h['fw']:5.1f} attr={h['attr']:4.2f} "
            f"Dial={h['dial_pct']:4.1f}% MaxSil={h['max_sil']:3d}c 我={h['first_person']:2d}"
        )
        print(f"      起：{h['head']}")
        print(f"      止：{h['tail']}")

    if args.export and all_hits:
        idx = max(0, min(len(all_hits) - 1, args.pick - 1))
        chosen = all_hits[idx]
        args.export.parent.mkdir(parents=True, exist_ok=True)
        args.export.write_text("\n\n".join(chosen["span"]) + "\n", encoding="utf-8")
        print(f"\n已导出 #{idx + 1} 连续锚点到：{args.export}（{chosen['paras']} 段，{chosen['chars']} 字）")


if __name__ == "__main__":
    main()
