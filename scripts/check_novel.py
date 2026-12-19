#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""小说稿检查 v2.4.0：
  - 继承 v1.2 15 项跨书不变量（男频 11 本 9359 章 + 女频 8 本 + 57 本经典网文扩展校验）
  - 新增四题材档位：male / female / suspense / history
  - 新增 2026 现代中文 AI 强指纹扫描（不是…而是… / 结论冒号 / 衔接过度顺滑 / 相邻段高重合复述）
  - 新增反「反 AI 味电报腔」护栏（连续极短碎句 / 碎片对举）
  - v2.1–v2.3：去精描过饱和警报、280 字纯静场孤岛、反套壳逻辑穿帮拦截、多参考书原创度校验
  - v2.4.0 新增（基于改写模式 17 轮真机朱雀实证）：
    * 修复单章「单句段占比」下限误杀（36.36% → 28.0%，兼容高信息密度刑侦/现实真书单章）
    * 新增 --anchor（精确连续锚点 4-gram + 600 字滚动窗断崖洞检测，防全书随机碰撞假象）
    * 新增 --ai-src（改写模式原 AI 稿句骨残留全篇 + 600 字滚动窗检测，红线全篇 ≤7.5% / 单窗 ≤12%）
    * 轨道 B（--track rhythm）下将极端无对话静默长段（≥320 字）升级为硬红线，杜绝长独白倒退

用法：
    python check_novel.py 稿件.txt
    python check_novel.py 稿件.txt --genre suspense --register
    python check_novel.py 稿件.txt --genre female --track free --ref 热身范本.txt
    python check_novel.py 稿件.txt --genre suspense --track rhythm --anchor 连续锚点.txt --ref 参考书.txt --ai-src 原AI稿.txt
    python check_novel.py 稿件.txt --json

退出码：0 = 通过（硬性红线全清且结构不变量合格）；1 = 存在硬性红线或出界。
"""
import argparse
import json
import math
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

# ---------------------------------------------------------------- 指标定义
STRUCT = {
    "定语≥4字占比": (74.33, 82.87, "%", "修饰语长度：真人写意象短语，AI 写一个形容词"),
    "定语均长": (5.62, 7.35, "", "同上，看平均值"),
    "MATTR": (66.74, 78.52, "", "词汇丰富度：过低重复，过高则是 AI 同义词轮换"),
    "段落转移熵": (3.47, 4.46, "", "段落功能乱度：低于下限说明功能单一"),
    "感官通道数": (3.77, 5.02, "", "视/听/嗅/味/触/体，一章平均用几种"),
    "句首多样性": (54.62, 78.19, "%", "换主语能力"),
    "虚词密度": (77.08, 118.05, "/千", "的了着过是在和与就都也还又很把被从对向"),
    "单句段占比": (55.53, 93.75, "%", "排版形态：中文网文本就大量一句一段"),
    "二字组前50覆盖": (11.71, 19.80, "%", "高频词重复度"),
    "数字密度": (20.34, 35.22, "/千", "具体性：过高是拿数字冒充具体"),
}
TOTAL_LEN_SENSITIVE = {"字种比": (16.00, 27.55, "%", "字种/总字，2000 字以上才可比")}

TIC = {
    "动作套话密度": (0.008, 0.175, "/千", "皱眉/叹气/深吸一口气/嘴角上扬/缓缓说道"),
    "情绪直述密度": (0.000, 0.007, "/千", "心里一沉/心中一紧/五味杂陈"),
    "环境套话密度": (0.000, 0.036, "/千", "空气凝固/夜色如墨/死一般的寂静"),
    "外貌表情密度": (0.006, 0.839, "/千", "嘴角/眼眸/睫毛/下颌/眼眶"),
}

CLAUSE = {
    "逗号句号比": (3.00, 1.65, 1.34, 6.78, "逗号数÷句号数：低=短句堆叠（57本范围 1.34–6.78）"),
    "分句数每句": (3.31, 2.10, 1.85, 5.80, "1+逗号数÷句末标点数：一句里塞几个分句"),
    "极短句占比": (11.54, 16.67, 4.38, 40.86, "≤8 字句子的占比：高=碎"),
    "长句占比": (38.46, 4.63, 7.32, 64.29, "≥40 字句子的占比"),
}

# 57 本经典网文扩展校验后的书级包络
BOOKRANGE = {
    "定语≥4字占比": (72.50, 91.00),
    "定语均长": (5.40, 7.80),
    "MATTR": (66.78, 78.58),
    "段落转移熵": (3.40, 4.60),
    "感官通道数": (3.8, 5.6),
    "句首多样性": (54.49, 79.61),
    "虚词密度": (75.41, 122.00),
    "单句段占比": (32.00, 97.87),
    "二字组前50覆盖": (11.50, 19.80),
    "数字密度": (20.34, 35.30),
    "字种比": (16.00, 27.85),
    "逗号句号比": (1.34, 6.78),
    "分句数每句": (1.85, 5.80),
    "极短句占比": (4.38, 40.86),
    "长句占比": (7.32, 64.29),
    "最长句": (78.0, 210.0),
    "句≥80字": (1.0, 15.0),
    "句≥100字": (0.0, 10.0),
    "段均": (24.60, 105.00),
    "句均": (16.70, 61.30),
}

BOOKSPREAD = {
    "定语≥4字占比": 0.11, "MATTR": 0.16, "段落转移熵": 0.22, "感官通道数": 0.25,
    "定语均长": 0.25, "句首多样性": 0.36, "字种比": 0.37, "虚词密度": 0.38,
    "单句段占比": 0.46, "二字组前50覆盖": 0.50, "数字密度": 0.56,
    "最长句": 0.94, "段均": 1.06, "分句数每句": 1.10, "句均": 1.31,
    "逗号句号比": 1.50, "长句占比": 1.81, "句≥80字": 2.67,
    "极短句占比": 3.59, "句≥100字": 5.33,
}

CHAPTER = {
    "定语≥4字占比": (61.25, 91.28),
    "定语均长": (4.97, 8.71),
    "MATTR": (64.36, 80.49),
    "段落转移熵": (2.69, 4.74),
    "感官通道数": (3.0, 6.0),
    "句首多样性": (46.63, 92.31),
    "虚词密度": (69.06, 145.00),
    "单句段占比": (28.00, 100.0),
    "二字组前50覆盖": (10.38, 23.89),
    "数字密度": (13.44, 48.05),
    "字种比": (13.28, 32.60),
    "动作套话密度": (0.0, 0.83),
    "情绪直述密度": (0.0, 0.09),
    "环境套话密度": (0.0, 0.34),
    "外貌表情密度": (0.0, 2.11),
}

FEMALE_FIX = {
    "段落转移熵": (3.90, 4.60),
    "感官通道数": (3.80, 5.60),
    "虚词密度": (90.0, 122.0),
    "单句段占比": (50.0, 88.0),
}
FEMALE_MULT = {"情绪直述密度": 2.5, "动作套话密度": 2.0}

# 悬疑/规则怪谈（57本语料中13本悬疑/灵异/规则实测：允许更高数字/时间与短段节奏）
SUSPENSE_FIX = {
    "定语≥4字占比": (72.50, 85.00),
    "单句段占比": (40.00, 95.00),
    "感官通道数": (3.50, 5.50),
}
SUSPENSE_MULT = {"数字密度": 1.25, "情绪直述密度": 1.5, "动作套话密度": 1.2}

# 历史权谋/现实（9本历史/现实实测：长段高信息密度，允许更高定语占比与更低单句段）
HISTORY_FIX = {
    "定语≥4字占比": (76.00, 91.00),
    "单句段占比": (32.00, 85.00),
}

PHRASES = {
    "动作套话密度": ["皱起眉头", "皱了皱眉", "叹了口气", "深吸一口气", "缓缓开口", "淡淡说道",
                     "冷冷说道", "轻声说道", "嘴角上扬", "嘴角勾起", "眼神一凝", "目光一闪",
                     "浑身一震", "猛地转身", "缓缓点头", "轻轻摇头", "眉头一皱", "冷哼一声"],
    "情绪直述密度": ["心里一沉", "心中一紧", "心头一暖", "五味杂陈", "百感交集", "不由一愣",
                     "内心一震", "心中一凉", "心脏一缩", "心里一酸", "瞳孔骤缩", "指尖一寒"],
    "环境套话密度": ["空气仿佛凝固", "气氛骤然紧张", "夜色如墨", "月色如水", "寒风刺骨",
                     "死一般的寂静", "时间仿佛静止", "刹那间", "顷刻之间", "忽然之间"],
    "外貌表情密度": ["嘴角", "眼眸", "睫毛", "下颌", "薄唇", "锁骨", "指尖", "耳根", "脸颊", "眼眶", "眉头"],
}

# T1：真书≈0，AI 高频（硬性清零）
T1 = [
    (r"这一刻[，,][^。！？\n]{0,24}(?:明白|懂|知道)了[^。！？\n]{0,14}(?:什么叫|什么是|什么才是)", "升华式收尾"),
    (r"从(?:今天|此刻|这一刻|今以后)起[，,][^。！？\n]{0,24}(?:都|将|再)", "意义拔高旁白"),
    (r"一切(?:都)?(?:将|会)(?:不同|改变|不一样)", "意义拔高旁白"),
    (r"标志着|里程碑|分水岭|奠定了基础|拉开了[^。！？\n]{0,6}序幕|折射出|是[^。！？\n]{0,8}的缩影", "意义拔高"),
    (r"(?:他|她|我)(?:总结|归纳)(?:了|出)[^。！？\n]{0,8}(?:三|四|两)(?:点|条|个)", "清单化旁白"),
    (r"故事要从|让我们把视线|镜头转到|与此同时在另一边|命运的齿轮|新的篇章", "机械开场收尾"),
    (r"(?:他|她)并不知道|可(?:他|她)不知道的是|真正的考验(?:才|还)|一场更大的风暴", "机械开场收尾"),
    (r"(?:他|她|我)(?:不知道|没意识到)[^。！？\n]{0,20}(?:意味着|代表着)", "替读者总结"),
    (r"空气(?:仿佛|似乎|好像)?(?:都)?凝固", "环境套话（硬）"),
    (r"时间(?:仿佛|似乎)?(?:在)?这一刻(?:静止|停止|凝固)", "环境套话（硬）"),
]

# T2：真书文体惯例（严禁误杀）
T2 = [
    (r"(?:^|[。！？\n])\s*(?:首先|其次|再次|第一|第二|第三|最后)[，,、]", "枚举词（真书惯例）"),
    (r"(?:因此|因而|所以|于是|然而|从而)[，,]", "逻辑连接（真书惯例）"),
    (r"——", "破折号（拟声/打断合法）"),
    (r"……", "省略号（真书惯例）"),
]

# T3：密度型
T3 = {
    "书面学术腔": (["某种程度上", "本质上", "在于", "体现为", "构成了", "形成了", "实现了",
                    "进行了", "呈现出", "折射出", "从心理学角度", "逻辑闭环"], 0.25),
    "叙事填充": (["事实上", "实际上", "严格来说", "一般来说", "这意味着", "这说明", "并非偶然", "换句话说"], 0.20),
    "抽象空泛": (["命运", "成长", "蜕变", "升华", "抉择", "信念", "初心", "绝望", "勇气", "正义"], 1.20),
    "比喻词": (["像", "似", "如", "仿佛", "宛如", "犹如", "好似"], 8.00),
}

# 2026 现代中文 AI 强指纹（lieflat 520万字 + 57本经典网文实证：56/57本不是而是中位=0.00/万字）
MODERN_AI = [
    (r"不是[^，。！？\n]{1,20}[，,]?而是", "翻案对举「不是…而是…」(56/57本经典中位=0)"),
    (r"不仅是[^，。！？\n]{1,20}[，,]?更是", "拔高对举「不仅是…更是…」"),
    (r"(?:核心是|真相是|残酷的现实是|关键在于|可怕的是|最致命的是)[：:]", "结论提示冒号（讲义腔）"),
    (r"(?:^|\n)\s*(?:这也解释了为什么|从这个角度看|换句话说|毫无疑问[，,])", "段首过度顺滑承接"),
]

# 反「反 AI 味电报腔」与「AI 电影感精描」护栏
ANTI_SLOP_REGISTER = [
    (r"不是[^。！？\n]{1,10}[。！？]\s*是[^。！？\n]{1,10}[。！？]", "破碎无连词对举（反AI味电报腔）"),
    (r"(?:^|\n)\s*(?:没有[^。！？\n]{1,8}[。！]\s*){2,}只有[^。！？\n]{1,12}[。！]", "排比碎片腔（反AI味电报腔）"),
    (r"(?:目光|视线)[^。！？\n]{0,18}(?:滑过|扫过|停在)[^。！？\n]{0,22}(?:最后|最终)(?:落到|落在|停在)", "三步镜头视线扫描（朱雀 0.9999 高敏句式）"),
    (r"整(?:条|间|个)[^。！？\n]{1,10}里[，,]只剩下[^。！？\n]{8,45}[。！？]\s*$", "电影感抒情长尾收尾（朱雀 0.9999 高敏收法）"),
]

VIS = "看望见瞧盯瞪瞥瞅光色亮暗影晃闪映照"
AUD = "听声响叫喊嚷静默哑嗡轰哗啸嘶吼"
SMELL = "味香臭腥膻馊霉"
TASTE = "甜苦辣咸涩鲜腻"
TOUCH = "冷热凉烫硬软湿滑糙腻疼痒麻"
BODY = "晕恶心喘心跳颤栗抖酸胀饿渴累乏困"
FUNC = "的了着过是在和与就都也还又很把被从对向"
ACT = "走站坐蹲拿抓推拉转抬低放扔踢跑跳靠撞握递接拍撕翻点摇捏抿掏拽拖甩抱扛"
PSY = ["想", "觉得", "知道", "明白", "以为", "记得", "忘了", "猜到", "担心", "害怕", "希望", "打算", "后悔"]
PUNCT = "，。！？、；：“”「」（）『』…"
PART = "吧呢啊嘛呗呀哦嗯哎唉嘿哈嘞咯哟喔咦啧呐啦哇"
PRON = ["他", "她", "它", "我", "你", "您", "这", "那", "自己", "谁", "什么", "怎么",
        "哪", "这样", "那样", "这么", "那么", "我们", "他们", "你们", "她们", "它们",
        "别人", "人家", "大家"]
YU = ["呀", "呢", "吧", "啊", "么", "嘛", "哟", "哪", "啦", "呗"]
WEN = ["之", "其", "亦", "乃", "遂", "矣", "焉", "哉", "兮", "曰", "乎", "耶", "欤",
       "夫", "盖", "是以", "故而", "方今", "便", "却是", "莫非", "难道", "这般", "那般"]
SPEECH_RE = re.compile(r"(说|问|答|喊|叫|劝|骂|道)")
PRON_REG = ["他", "她", "它", "他们", "她们", "它们", "自己"]


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def strip_markup(text: str) -> str:
    out, fence = [], False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("```"):
            fence = not fence
            continue
        if fence:
            continue
        if re.match(r"^#{1,6}\s", s) or re.match(r"^-{3,}$", s) or re.match(r"^\*{3,}$", s):
            continue
        out.append(line)
    return "\n".join(out)


def split_sents(body: str) -> list:
    return [s for s in re.split(r"[。！？!?]+", body) if len(re.sub(r"\s+", "", s)) >= 2]


def clause_of(body: str) -> dict:
    L = [len(re.sub(r"\s+", "", s)) for s in split_sents(body)]
    plain = re.sub(r"\s+", "", body)
    comma = plain.count("，") + plain.count(",")
    ju = plain.count("。")
    ends = sum(plain.count(c) for c in "。！？!?")
    return {
        "逗号句号比": comma / ju if ju else 0,
        "分句数每句": 1 + comma / ends if ends else 0,
        "极短句占比": sum(1 for x in L if x <= 8) / len(L) * 100 if L else 0,
        "长句占比": sum(1 for x in L if x >= 40) / len(L) * 100 if L else 0,
    }


def register_of(body: str) -> dict:
    paras = [p.strip() for p in re.split(r"\n\s*", body) if p.strip()]
    plain = re.sub(r"\s+", "", "".join(paras))
    n = len(plain) or 1
    sents_reg = [s for s in re.findall(r"[^。！？…]+[。！？…]?", plain) if s.strip()]
    slen = [len(s) for s in sents_reg] or [1]
    dlg = [b for b in paras if re.match(r'^[「\u201c"]', b)]
    s1 = sum(1 for b in paras if len(re.findall(r"[。！？…]", b)) <= 1)
    nar = [b for b in paras if not re.search(r'[「\u201c"]', b)]
    sp = sum(len(SPEECH_RE.findall(b)) for b in nar)
    return {
        "句均长": round(statistics.mean(slen), 1),
        "最长句": max(slen),
        "分句/句": round(1 + sum(s.count("，") for s in sents_reg) / len(sents_reg), 2),
        "段均长": round(n / len(paras), 1) if paras else 0,
        "单句段%": round(100 * s1 / len(paras), 1) if paras else 0,
        "对话行%": round(100 * len(dlg) / len(paras), 1) if paras else 0,
        "语气词%": round(100 * sum(1 for l in dlg if any(y in l for y in YU)) / len(dlg), 1) if dlg else 0.0,
        "转述/千": round(1000 * sp / n, 1),
        "文言/千": round(1000 * sum(plain.count(w) for w in WEN) / n, 1),
        "代词/百": round(100 * sum(plain.count(p) for p in PRON_REG) / n, 2),
    }


def adjacent_redundancy(paras: list) -> list:
    """Detect adjacent paragraphs saying the same thing (bigram Jaccard >= 0.30, len >= 25)."""
    hits = []
    for i in range(len(paras) - 1):
        a = re.sub(r"[^\u4e00-\u9fff]", "", paras[i])
        b = re.sub(r"[^\u4e00-\u9fff]", "", paras[i + 1])
        if len(a) < 25 or len(b) < 25:
            continue
        sa = {a[k:k + 2] for k in range(len(a) - 1)}
        sb = {b[k:k + 2] for k in range(len(b) - 1)}
        if not sa or not sb:
            continue
        jac = len(sa & sb) / len(sa | sb)
        if jac >= 0.28:
            hits.append((i + 1, i + 2, round(jac, 2), paras[i][:22], paras[i + 1][:22]))
    return hits


def staccato_runs(body: str) -> list:
    """Detect >=3 consecutive ultra-short narrative sentences (<=8 chars) — anti-slop telegraph voice."""
    paras = [p.strip() for p in re.split(r"\n\s*", body) if p.strip()]
    hits = []
    for idx, p in enumerate(paras, 1):
        if re.match(r'^(?:[「\u201c"]|\d+[\.、]|[一二三四五六七八九十]+、)', p):
            continue
        sents = split_sents(p)
        run, buf = 0, []
        for s in sents:
            slen = len(re.sub(r"\s+", "", s))
            if slen <= 8:
                run += 1
                buf.append(s)
            else:
                if run >= 3:
                    hits.append((idx, run, "。".join(buf)[:36]))
                run, buf = 0, []
        if run >= 3:
            hits.append((idx, run, "。".join(buf)[:36]))
    return hits


def max_silent_stretch(paras: list) -> tuple:
    """Find longest consecutive character run with zero dialogue quotes (silent scene island)."""
    best_len, best_start, best_end = 0, 0, 0
    cur_len, cur_start = 0, 1
    for i, p in enumerate(paras, 1):
        has_dlg = ("“" in p or "「" in p or '"' in p)
        if has_dlg:
            if cur_len > best_len:
                best_len, best_start, best_end = cur_len, cur_start, i - 1
            cur_len = 0
            cur_start = i + 1
        else:
            if cur_len == 0:
                cur_start = i
            cur_len += len(re.sub(r"\s+", "", p))
    if cur_len > best_len:
        best_len, best_start, best_end = cur_len, cur_start, len(paras)
    return best_len, best_start, best_end


def check_headless_opening(paras: list) -> list:
    """v2.3.0: Detect headless backward references in the very first body paragraph (Mad-Libs anchor copy bug)."""
    title_re = re.compile(r"^(?:《[^》]+》|第[零一二三四五六七八九十百千万0-9]+[章节回卷节]|卷[一二三四五六七八九十0-9]+|序言|楔子|尾声|番外|#)")
    first_idx, first_p = 0, ""
    for i, p in enumerate(paras, 1):
        s = p.strip()
        if not s or (len(s) <= 36 and title_re.match(s)):
            continue
        first_idx, first_p = i, s
        break
    if not first_p:
        return []
    head = first_p[:150]
    hits = []
    # 1. Referencing a prior speech before any dialogue quote has occurred (ignore scare quotes like “冷面”)
    m_hear = re.search(r"(?:听完|听了)[^，。！？；：]{1,8}的话(?:后|之后)?|听完这(?:番|句)?话", head)
    if m_hear:
        before = head[:m_hear.start()]
        if not re.search(r"[：:][“「\"]|^[“「\"]", before):
            hits.append((first_idx, "首段无头回指（尚未有人发言即“听完某某的话”）", m_hear.group(0)))
    # 2. Vague backward reference in opening sentence before any event is defined
    first_sent = re.split(r"[。！？!?]", head)[0]
    m_vague = re.search(r"(?:忌讳|怕|讨厌|遇到|见过)(?:这样|这种|那般)的(?:事|话)", first_sent)
    if m_vague:
        hits.append((first_idx, "首句悬空指代（开篇未交代事件即称“这样的事/话”）", m_vague.group(0)))
    # 3. Mid-conversation opener
    m_mid = re.match(r"^(?:既然如此|这么说来|于是乎|听了这话|听到这里|话音刚落|话音未落)", first_sent)
    if m_mid:
        hits.append((first_idx, "首句承接无头前文（疑误借锚点书中段）", m_mid.group(0)))
    return hits


def check_dialogue_logic(paras: list) -> tuple:
    """v2.3.0: Detect same-speaker self-interruption (hard) and consecutive solo self-talk padding (warn)."""
    non_names = {"我们", "你们", "他们", "她们", "大家", "大伙", "众人", "有人", "旁边", "前排", "后面", "外头", "门外", "屋里", "心里", "自己", "对方", "这人", "那人", "老板", "同事", "保安", "安保", "民警", "警察"}
    spk_re = re.compile(r"(?:^|[”」])([\u4e00-\u9fff]{2,3})[^\n“”「」]{0,12}(?:说|道|问|喊|叫|骂|回道|开口|低声|小声|冷声|沉声|笑着|冷笑)[^\n“”「」]{0,6}[：:,，]?[“「]?")
    int_re = re.compile(r"^([\u4e00-\u9fff]{2,3})[^\n“”「」]{0,6}(?:插话|打断|抢着说|接过话|截口)[^\n“”「」]{0,6}[：:][“「]")
    self_int_hits = []
    for i in range(len(paras) - 1):
        m2 = int_re.match(paras[i + 1])
        if not m2:
            continue
        nm = m2.group(1)
        if nm in non_names:
            continue
        m1 = spk_re.search(paras[i])
        if m1 and m1.group(1) == nm and ("“" in paras[i] or "「" in paras[i]):
            self_int_hits.append((i + 1, i + 2, nm, paras[i + 1][:36]))

    # Consecutive solo self-talk lines (padding empty-room slots with fake spoken quotes)
    solo_re = re.compile(r"^(?:我|他|她)[^\n“”「」]{0,20}(?:低声|小声|轻声|自言自语|对着屏幕|看着大屏|看着手机|真想笑)[^\n“”「」]{0,18}[：:][“「]")
    solo_hits = []
    run_start, run_cnt, run_samples = 0, 0, []
    for i, p in enumerate(paras, 1):
        if solo_re.match(p):
            if run_cnt == 0:
                run_start = i
            run_cnt += 1
            run_samples.append(p[:26])
        else:
            if run_cnt >= 2:
                solo_hits.append((run_start, i - 1, run_cnt, " / ".join(run_samples[:3])))
            run_cnt, run_samples = 0, []
    if run_cnt >= 2:
        solo_hits.append((run_start, len(paras), run_cnt, " / ".join(run_samples[:3])))
    return self_int_hits, solo_hits


def check_room_consistency(paras: list) -> list:
    """v2.3.0: Detect when the same character name is tightly bound to different 3-digit room numbers."""
    # Find candidate character names (2-3 CJK chars followed by speech/action verbs >=3 times)
    joined = "\n".join(paras)
    cand = Counter(re.findall(r"([\u4e00-\u9fff]{2,3})(?:说|道|问|笑|喊|看|走|听|坐|站|拿|拍|冲|盯着|冷笑|小声|低声|皱眉|抬头|点头|摇头)", joined))
    stop_n = {"我们", "你们", "他们", "她们", "大家", "大伙", "众人", "有人", "旁边", "前排", "外头", "门外", "里头", "屋里", "心里", "自己", "对方", "这人", "那人", "一个", "几个", "两个", "同事", "保安", "安保", "导游", "民警", "警察", "老板", "总监", "经理", "掌柜", "小姐", "先生", "师傅", "时候", "事情", "东西", "地方", "声音", "眼睛", "手机", "门锁", "走廊", "大堂", "房间", "抽屉", "台面", "小声", "低声", "大声", "轻声", "冷声", "沉声", "连忙", "赶紧", "急忙", "顺手", "一边", "刚才", "回头", "抬头", "转身", "低头", "笑了", "冷笑", "微笑", "说着", "问道", "答道", "说道", "突然", "忽然", "立刻", "马上", "随即", "直接", "赶紧", "默默", "悄悄", "慢慢", "缓缓", "淡淡", "轻轻", "狠狠", "死死", "紧盯", "一愣", "愣住", "笑了", "点头", "摇头", "皱眉", "叹气"}
    names = [k for k, v in cand.items() if v >= 3 and k not in stop_n and not any(ch in "的一是不了在有人这中大为上个国我以要他时来用们生到作地于出就分对成会可主发年动同工也能下过子说产种面而方后多定行学法所民得经十三之进着等部度家电力里如水化高自二理起小物现实加量都两体制机当使点从业本去把性好应开它合还因由其些然前外天政四日那社义事平形相全表间样与关各重新线内数正心反你明看原又么利比或但质气第向道命此变条只没结解问意建月公无系军很情者最立代想已通并提直题党程展五果料象员革位入常文总次品式活设及管特件长求老头基资边流路级少图山统接知较将组见计别她手角期根论运农指几九区强放决西被干做必战先回则任取据处队南给色光门即保治北造百规热领七海口东导器压志世金增争济阶油思术极交受联什认六共权收证改清己美再采转更单风切打白教速花带安场身车例真务具万每目至达走积示议声报斗完类八离华名确才科张信马节话米整空元况今集温传土许步群广石记需段研界拉林律叫且究观越织装影算低持音众书布复容儿须际商非验连断深难近矿千周委素技备半办青省列习响约支般史感劳便团往酸历市克何除消构府称太准精值号率族维划选标写存候毛亲快效斯院查江型眼王按格养易置派层片始却专状育厂京识适属圆包火住调满县局照参红细引听该铁价严" for ch in k[:1]) or (v >= 5 and k not in stop_n)]
    # Better: any 2-3 char token appearing >=4 times before speech/action verb and not in stop_n
    names = [k for k, v in cand.items() if v >= 4 and k not in stop_n and not re.search(r"[的一是在不了有和人这中为上个我你他她它就也都还要把被让从向往到吗呢吧啊呀哦嗯]", k)]
    room_re = re.compile(r"(?:住在?|是|隔壁|往|回|拍起?了?|停在|进|敲|推开|门外|号房|房)[^\n\d]{0,4}([1-9]\d{2})(?!\d)|(?<!\d)([1-9]\d{2})(?:房|号房|室|的门|门口)")
    ignore_rooms = {"100", "110", "119", "120", "200", "300", "400", "500", "600", "700", "800", "900"}
    bindings = {}
    for idx, p in enumerate(paras, 1):
        # Also peek next paragraph when a room door is knocked/opened and a character responds immediately
        win = p + (" " + paras[idx] if idx < len(paras) and ("门锁" in paras[idx] or "开了门" in paras[idx] or "门外" in paras[idx]) else "")
        for m in room_re.finditer(p):
            rm = m.group(1) or m.group(2)
            if rm in ignore_rooms:
                continue
            pre = p[max(0, m.start() - 4):m.start()]
            if any(x in pre for x in ("你的", "我的", "他的", "她的")):
                continue
            for nm in names:
                for nm_m in re.finditer(re.escape(nm), win):
                    if abs(nm_m.start() - m.start()) <= 28:
                        # Exclude clear villain/knocker moving between rooms ("拍起了305的门" when character is knocking)
                        near = p[max(0, nm_m.start() - 2):min(len(p), m.end() + 4)]
                        if re.search(rf"{re.escape(nm)}[^，。]{{0,10}}(?:拍起?了?|去|踹|走|看|盯)", near):
                            continue
                        bindings.setdefault(nm, {})
                        bindings[nm].setdefault(rm, idx)
    conflicts = []
    for nm, rmap in bindings.items():
        if len(rmap) >= 2:
            detail = " 与 ".join(f"{r}（第{pno}段）" for r, pno in sorted(rmap.items(), key=lambda x: x[1]))
            conflicts.append((nm, detail))
    return conflicts


def check_originality(body: str, ref_path: Path) -> dict:
    """Check longest contiguous CJK+punct overlap and 4-gram overlap against a warm-up reference."""
    a = re.sub(r"\s+", "", body)
    b = re.sub(r"\s+", "", strip_markup(read_text(ref_path)))
    if not a or not b:
        return {"max_match": 0, "sample": "", "gram4_overlap": 0.0}
    # Longest common substring via rolling hash / dynamic suffix search (fast for <=20k chars)
    best_len, best_str = 0, ""
    # Build 5-gram index on reference
    idx = {}
    for i in range(len(b) - 4):
        idx.setdefault(b[i:i + 5], []).append(i)
    for i in range(len(a) - 4):
        g = a[i:i + 5]
        if g not in idx:
            continue
        for j in idx[g]:
            k = 5
            while i + k < len(a) and j + k < len(b) and a[i + k] == b[j + k]:
                k += 1
            if k > best_len:
                best_len = k
                best_str = a[i:i + k]
    ga = {a[i:i + 4] for i in range(len(a) - 3)}
    gb = {b[i:i + 4] for i in range(len(b) - 3)}
    ov = len(ga & gb) / len(ga) * 100 if ga else 0.0
    return {"max_match": best_len, "sample": best_str[:30], "gram4_overlap": round(ov, 2)}


def measure(body: str) -> dict:
    paras = [p.strip() for p in re.split(r"\n\s*", body) if p.strip()]
    joined = "".join(paras)
    plain = re.sub(r"\s+", "", joined)
    n = len(plain) or 1
    sents = split_sents(body)
    L = [len(re.sub(r"\s+", "", s)) for s in sents]
    han = [c for c in plain if "\u4e00" <= c <= "\u9fff"]

    dl, cur = [], 0
    for ch in plain:
        if ch == "的":
            dl.append(cur)
            cur = 0
        elif ch in PUNCT:
            cur = 0
        else:
            cur += 1

    bi = [plain[i:i + 2] for i in range(n - 1)]
    bc = Counter(bi)
    heads = [re.sub(r'[\s"“”「」『』\']', "", s)[:2] for s in sents]

    def ptype(p):
        s = p.strip()
        if re.match(r'^\s*["“「『]', s):
            return "D"
        h = s[:30]
        if any(w in h for w in PSY):
            return "P"
        if any(c in h for c in ACT):
            return "A"
        if "的" in h or "着" in h:
            return "S"
        if any(w in h for w in ("是", "就是", "不是", "其实")):
            return "J"
        return "O"

    seq = [ptype(p) for p in paras]
    if len(seq) >= 2:
        cc = Counter(zip(seq[:-1], seq[1:]))
        tot = sum(cc.values())
        ent = -sum((v / tot) * math.log2(v / tot) for v in cc.values())
    else:
        ent = 0.0

    chans = [sum(1 for c in plain if c in s) / n * 1000
             for s in (VIS, AUD, SMELL + TASTE, TOUCH, BODY)]

    m = {
        "定语≥4字占比": sum(1 for x in dl if x >= 4) / len(dl) * 100 if dl else 0,
        "定语均长": statistics.mean(dl) if dl else 0,
        "MATTR": (statistics.mean([len(set(han[i:i + 120])) / 120
                                   for i in range(0, max(1, len(han) - 120), 60)]) * 100) if len(han) >= 120 else 0,
        "段落转移熵": ent,
        "感官通道数": sum(1 for x in chans if x > 0.5),
        "句首多样性": len(set(heads)) / len(heads) * 100 if heads else 0,
        "虚词密度": sum(plain.count(w) for w in FUNC) / n * 1000,
        "单句段占比": sum(1 for p in paras if len(re.split(r"[。！？!?]+", p.strip())) <= 2) / len(paras) * 100 if paras else 0,
        "二字组前50覆盖": sum(x for _, x in bc.most_common(50)) / len(bi) * 100 if bi else 0,
        "数字密度": len(re.findall(r"[0-9]+|[一二三四五六七八九十百千万亿两]", plain)) / n * 1000,
        "字种比": len(set(han)) / len(han) * 100 if han else 0,
    }
    m.update(clause_of(body))
    m["最长句"] = max(L) if L else 0
    m["句≥80字"] = sum(1 for x in L if x >= 80)
    m["句≥100字"] = sum(1 for x in L if x >= 100)
    m["句长CV"] = round(statistics.stdev(L) / statistics.mean(L), 2) if len(L) > 1 and statistics.mean(L) > 0 else 0
    m["段均"] = round(n / len(paras), 1) if paras else 0
    m["句均"] = round(statistics.mean(L), 1) if L else 0
    for k, words in PHRASES.items():
        m[k] = sum(plain.count(w) for w in words) / n * 1000

    parts = []
    if len(paras) >= 9:
        acc, target, cur_p = 0, n / 3, []
        for p in paras:
            cur_p.append(p)
            acc += len(re.sub(r"\s+", "", p))
            if acc >= target and len(parts) < 2:
                parts.append(clause_of("\n".join(cur_p)))
                cur_p, acc = [], 0
        if cur_p:
            parts.append(clause_of("\n".join(cur_p)))
    return {
        "m": m, "n": n, "paras": len(paras), "paras_list": paras,
        "sents": len(sents), "parts": parts,
        "段均": m["段均"], "句均": m["句均"],
    }


def scan(body: str, patterns):
    hits = []
    for pat, label in patterns:
        for mm in re.finditer(pat, body):
            hits.append((label, mm.group(0).strip()[:40]))
    return hits


def rolling_gram4(body: str, ref_path: Path, win_size: int = 600, step: int = 300) -> dict:
    """v2.4.0: Compute full + 600-char rolling-window 4-gram overlap against an exact anchor or AI source."""
    a = re.sub(r"\s+", "", body)
    b = re.sub(r"\s+", "", strip_markup(read_text(ref_path)))
    if not a or not b:
        return {"ref_name": ref_path.name, "full": 0.0, "min": 0.0, "med": 0.0, "max": 0.0, "windows": []}
    gb = {b[i:i + 4] for i in range(len(b) - 3)}
    ga_full = {a[i:i + 4] for i in range(len(a) - 3)}
    full_ov = round(len(ga_full & gb) / len(ga_full) * 100, 2) if ga_full else 0.0
    wins = []
    if len(a) <= win_size:
        wins.append(round(full_ov, 1))
    else:
        for pos in range(0, max(1, len(a) - (win_size - 200)), step):
            seg = a[pos:pos + win_size]
            if len(seg) < 120:
                continue
            gs = {seg[i:i + 4] for i in range(len(seg) - 3)}
            wins.append(round(len(gs & gb) / len(gs) * 100, 1) if gs else 0.0)
    if not wins:
        wins = [round(full_ov, 1)]
    s_wins = sorted(wins)
    return {
        "ref_name": ref_path.name,
        "full": full_ov,
        "min": min(wins),
        "med": s_wins[len(s_wins) // 2],
        "max": max(wins),
        "windows": wins,
    }


def dialogue_para_ratio(paras: list) -> float:
    if not paras:
        return 0.0
    cnt = sum(1 for p in paras if ("“" in p or "「" in p or '"' in p))
    return round(cnt * 100.0 / len(paras), 1)


def report(path: Path, genre="male", quiet=False, as_json=False, show_reg=False,
           ref_paths=None, track="free", anchor_path=None, ai_src_path=None) -> int:
    body = strip_markup(read_text(path))
    if not re.sub(r"\s+", "", body):
        print("空文件或只有标题，没有正文。")
        return 1

    d = measure(body)
    m, n = d["m"], d["n"]
    reg = register_of(body)

    checks = dict(STRUCT)
    if n >= 2000:
        checks.update(TOTAL_LEN_SENSITIVE)
    if n < 1500:
        checks.pop("MATTR", None)
    checks.update(TIC)

    if genre == "female":
        for k, (flo, fhi) in FEMALE_FIX.items():
            if k in checks:
                lo, hi, unit, note = checks[k]
                checks[k] = (min(lo, flo), max(hi, fhi), unit, note + "｜女频外扩")
    elif genre == "suspense":
        for k, (slo, shi) in SUSPENSE_FIX.items():
            if k in checks:
                lo, hi, unit, note = checks[k]
                checks[k] = (min(lo, slo), max(hi, shi), unit, note + "｜悬疑外扩")
    elif genre == "history":
        for k, (hlo, hhi) in HISTORY_FIX.items():
            if k in checks:
                lo, hi, unit, note = checks[k]
                checks[k] = (min(lo, hlo), max(hi, hhi), unit, note + "｜历史外扩")

    rows, passed = [], 0
    use_chapter = n < 8000
    for k, (blo, bhi, unit, note) in checks.items():
        v = m[k]
        lo, hi = CHAPTER[k] if (use_chapter and k in CHAPTER) else (blo, bhi)
        if genre == "female" and k in FEMALE_MULT:
            hi *= FEMALE_MULT[k]
        elif genre == "suspense" and k in SUSPENSE_MULT:
            hi *= SUSPENSE_MULT[k]
        ok = lo <= v <= hi
        passed += ok
        rows.append((k, v, unit, lo, hi, ok, note))

    t1 = scan(body, T1)
    t2 = scan(body, T2)
    t3 = []
    plain = re.sub(r"\s+", "", body)
    for label, (words, limit) in T3.items():
        dens = sum(plain.count(w) for w in words) / n * 1000
        if dens > limit:
            t3.append((label, round(dens, 2), limit))

    modern_hits = scan(body, MODERN_AI)
    antislop_hits = scan(body, ANTI_SLOP_REGISTER)
    stac_hits = staccato_runs(body)
    adj_hits = adjacent_redundancy(d["paras_list"])
    silent_len, silent_s, silent_e = max_silent_stretch(d["paras_list"])
    dial_para_pct = dialogue_para_ratio(d["paras_list"])
    headless_hits = check_headless_opening(d["paras_list"])
    self_int_hits, solo_talk_hits = check_dialogue_logic(d["paras_list"])
    room_conflicts = check_room_consistency(d["paras_list"])
    orig_list = []
    if ref_paths:
        for rp in ref_paths:
            res = check_originality(body, rp)
            res["ref_name"] = rp.name
            orig_list.append(res)
    anchor_diag = None
    if anchor_path:
        anchor_diag = rolling_gram4(body, anchor_path)
        anchor_orig = check_originality(body, anchor_path)
        anchor_diag["max_match"] = anchor_orig["max_match"]
        anchor_diag["sample"] = anchor_orig["sample"]
    ai_src_diag = rolling_gram4(body, ai_src_path) if ai_src_path else None

    # v2.2.0 L4 朱雀反演预警：优等生精描/同义词硬洗过饱和 / 纯静场孤岛 / 句长过均匀
    overpolish_flags = []
    if n >= 1500:
        if m["MATTR"] >= 78.5 and m["虚词密度"] < 95.0 and genre in ("male", "female", "suspense"):
            overpolish_flags.append(
                f"同义词拔高/书面紧缩高危区（MATTR {m['MATTR']:.1f} ≥ 78.5 且 虚词 {m['虚词密度']:.1f}/千 < 95：实测 ch01_D/E2 易反杀至朱雀 0.94–0.99）"
            )
        elif m["MATTR"] >= 77.0 and m["二字组前50覆盖"] < 10.5:
            overpolish_flags.append(f"AI优等生精描过饱和（MATTR {m['MATTR']:.1f} 偏高 + 二字组覆盖 {m['二字组前50覆盖']:.2f}% 偏低：不敢重复日常词）")
        elif m["虚词密度"] < 105.0 and genre in ("male", "female", "suspense"):
            overpolish_flags.append(f"白话虚词偏低（{m['虚词密度']:.1f}/千，真低分白话多在 110–128/千）：书面修饰过紧")
        if m["句长CV"] < 0.62:
            overpolish_flags.append(f"句长节奏偏均匀（CV={m['句长CV']:.2f} < 0.62，建议拉大极短顿笔与口语长句落差）")
        if silent_len >= 280:
            overpolish_flags.append(f"连续纯静场孤岛达 {silent_len} 字（第{silent_s}–{silent_e}段无对白，实测 302 字即触发朱雀 0.9986）")

    # Heuristic L2/L3/L4-proxy AI-flavor penalty index (0=clean, higher=stronger AI flavor; NOT a blackbox detector)
    tail_penalty = 0
    if n >= 1200:
        if m["最长句"] < 70:
            tail_penalty += 15
        elif m["最长句"] < 80:
            tail_penalty += 6
        if m["段均"] < 24:
            tail_penalty += 10
        if m["句均"] < 18:
            tail_penalty += 10
    mid_collapse = 0
    if len(d["parts"]) == 3:
        if all(pt["逗号句号比"] < 1.80 for pt in d["parts"]):
            mid_collapse += 12
        elif d["parts"][1]["逗号句号比"] < 1.50:
            mid_collapse += 6

    ai_risk_pts = (
        len(t1) * 18
        + len(headless_hits) * 20
        + len(self_int_hits) * 15
        + len(solo_talk_hits) * 8
        + len(room_conflicts) * 10
        + len(modern_hits) * 10
        + len(t3) * 6
        + len(adj_hits) * 12
        + len(antislop_hits) * 10
        + len(stac_hits) * 5
        + len(overpolish_flags) * 9
        + (len(rows) - passed) * 8
        + tail_penalty
        + mid_collapse
    )
    ai_risk_pts = min(100, ai_risk_pts)
    risk_band = "极低（自然人味）" if ai_risk_pts <= 15 else (
        "低（轻度毛刺）" if ai_risk_pts <= 30 else (
            "中（有明显AI或电报腔痕迹）" if ai_risk_pts <= 55 else "高（需结构级重写）"
        )
    )

    orig_limit = 10 if track == "free" else 18
    orig_fail = any(o["max_match"] > orig_limit for o in orig_list)
    if anchor_diag and anchor_diag["max_match"] > orig_limit:
        orig_fail = True
    silent_hard_fail = (track == "rhythm" and n >= 1500 and silent_len >= 320)
    ai_src_hard_fail = bool(ai_src_diag and (ai_src_diag["full"] > 7.5 or ai_src_diag["max"] > 12.0))
    anchor_hard_fail = bool(anchor_diag and track == "rhythm" and (anchor_diag["full"] < 16.0 or anchor_diag["min"] < 8.5))
    anchor_cliff_warn = bool(anchor_diag and (anchor_diag["full"] < 18.0 or anchor_diag["min"] < 10.0))
    rhythm_vocab_hard_fail = bool(track == "rhythm" and anchor_diag and (m["MATTR"] > 75.5 or m["虚词密度"] < 105.0))
    logic_hard_fail = bool(headless_hits) or bool(self_int_hits)
    hard_fail = (
        bool(t1) or orig_fail or logic_hard_fail
        or silent_hard_fail or ai_src_hard_fail
        or anchor_hard_fail or rhythm_vocab_hard_fail
    )
    ok_all = (passed == len(rows)) and not hard_fail

    if as_json:
        print(json.dumps({
            "file": str(path), "genre": genre, "track": track, "version": "2.4.1",
            "scale": {"字数": n, "段数": d["paras"], "句数": d["sents"],
                      "段均": d["段均"], "句均": d["句均"], "句长CV": m["句长CV"],
                      "对话段占比": dial_para_pct, "最长静默段": silent_len},
            "register": reg,
            "passed": passed, "total": len(rows),
            "metrics": {r[0]: {"value": round(r[1], 3), "range": [round(r[3], 2), round(r[4], 2)], "ok": r[5]} for r in rows},
            "t1": t1, "t2_count": len(t2), "t3": t3,
            "logic_guards": {
                "headless_opening": headless_hits,
                "self_interrupt": self_int_hits,
                "solo_selftalk": solo_talk_hits,
                "room_conflicts": room_conflicts,
            },
            "modern_ai_tells": modern_hits,
            "anti_slop_register": antislop_hits,
            "staccato_runs": stac_hits,
            "adjacent_redundancy": adj_hits,
            "overpolish_flags": overpolish_flags,
            "originality": orig_list,
            "anchor_rolling": anchor_diag,
            "ai_src_residual": ai_src_diag,
            "hard_flags": {
                "t1": bool(t1),
                "orig_fail": orig_fail,
                "logic_hard_fail": logic_hard_fail,
                "silent_hard_fail": silent_hard_fail,
                "ai_src_hard_fail": ai_src_hard_fail,
                "anchor_hard_fail": anchor_hard_fail,
                "rhythm_vocab_hard_fail": rhythm_vocab_hard_fail,
            },
            "heuristic_ai_risk": {"score": ai_risk_pts, "band": risk_band},
        }, ensure_ascii=False, indent=2))
        return 0 if ok_all else 1

    print(f"《{path.name}》  {n} 字 / {d['paras']} 段 / {d['sents']} 句  [novel-writing-cn v2.4.1]")
    print(f"段均 {d['段均']} 字 ｜ 句均 {d['句均']} 字 ｜ 句长CV {m['句长CV']} ｜ 对话段 {dial_para_pct}% ｜ 最长静默 {silent_len} 字 ｜ 档位 {genre}")
    print(f"启发式 AI 味风险分：{ai_risk_pts}/100（{risk_band}）  *注：规则/结构诊断分，非商业黑盒检测器")

    if d["parts"]:
        seg = []
        for i, pt in enumerate(d["parts"]):
            nm = ("开头", "中段", "结尾")[i] if len(d["parts"]) == 3 else f"第{i + 1}段"
            seg.append(f"{nm} 逗/句 {pt['逗号句号比']:.2f}·极短 {pt['极短句占比']:.0f}%")
        print("三段节奏：" + " ｜ ".join(seg))

    if show_reg:
        print("\n【10 项语域坐标】")
        print("  " + " ｜ ".join(f"{k} {v}" for k, v in reg.items()))

    if n >= 1200 and (m["最长句"] < 80 or m["段均"] < 24 or mid_collapse > 0):
        print("\n【句尾放长与节奏形态诊断】")
        if m["最长句"] < 80:
            print(f"  ⚠️ 最长句仅 {m['最长句']} 字（57本经典下限 ~78，中位 110+）：整章无放长句，易呈机器匀速碎句")
        if m["段均"] < 24:
            print(f"  ⚠️ 段均仅 {m['段均']} 字（57本经典最低 24.6）：信息切得过碎，呈 AI 线性单点输出")
        if mid_collapse > 0:
            print("  ⚠️ 三段/中段逗号句号比塌陷（<1.80）：全章缺乏长短分句起伏")

    print(f"\n【15 项跨书不变量】区间：{'单章 p1–p99' if use_chapter else '书级均值'}（{passed}/{len(rows)} 合格）")
    for k, v, unit, lo, hi, ok, _ in rows:
        flag = "✓" if ok else ("低" if v < lo else "高")
        if not quiet or not ok:
            print(f"  {k:<14}{f'{v:.2f}{unit}':>10}  [{lo:g}–{hi:g}{unit}]  {flag}")

    if headless_hits or self_int_hits or solo_talk_hits or room_conflicts:
        print("\n【v2.3 反套壳逻辑穿帮拦截（硬红线/冷读必核）】")
        for pno, lb, s in headless_hits:
            print(f"  ✗ [硬红线] 第{pno}段 {lb}：「{s}」")
        for p1, p2, nm, s in self_int_hits:
            print(f"  ✗ [硬红线] 第{p1}→{p2}段 同角色「{nm}」连续自插话冲突：{s}…")
        for p1, p2, cnt, s in solo_talk_hits:
            print(f"  ⚠️ 第{p1}–{p2}段连续 {cnt} 段独处自言自语（疑为凑锚点对话槽位）：{s}…")
        for nm, detail in room_conflicts:
            print(f"  ⚠️ 实体房号疑冲突：角色「{nm}」附近分别关联 {detail}，请冷读核对")
    else:
        print("\n【v2.3 反套壳逻辑穿帮拦截】0 处 ✓")

    if t1:
        print(f"\n【T1 硬性 AI 指纹：{len(t1)} 处，必须清零】")
        for lb, s in t1:
            print(f"  ✗ {lb}：{s}")
    else:
        print("【T1 硬性 AI 指纹】0 处 ✓")

    if modern_hits:
        print(f"\n【2026 现代中文 AI 强指纹：{len(modern_hits)} 处】")
        for lb, s in modern_hits:
            print(f"  ⚠️ {lb}：{s}")
    else:
        print("【2026 现代中文 AI 强指纹】0 处 ✓")

    if adj_hits:
        print(f"\n【L3 结构病·相邻段高重合复述：{len(adj_hits)} 处（实测 +0.217）】")
        for i1, i2, jac, s1, s2 in adj_hits:
            print(f"  ⚠️ 第{i1}↔{i2}段 (Jaccard={jac})：{s1}… / {s2}…")

    if antislop_hits or stac_hits:
        print(f"\n【反「反AI味电报腔」预警：{len(antislop_hits) + len(stac_hits)} 处】")
        for lb, s in antislop_hits:
            print(f"  ⚠️ {lb}：{s}")
        for idx, run, s in stac_hits:
            print(f"  ⚠️ 第{idx}段连续 {run} 句≤8字电报碎句：{s}")

    if overpolish_flags:
        print(f"\n【v2.2 L4 去精描 / 反静场 / 防同义词反杀预警：{len(overpolish_flags)} 项（朱雀实测高敏项）】")
        for fl in overpolish_flags:
            print(f"  ⚠️ {fl}")

    if t3:
        print("\n【T3 密度超标】")
        for lb, v, lim in t3:
            print(f"  ⚠️ {lb} {v}/千（上限 {lim}）")

    if silent_hard_fail:
        print(f"\n【v2.4 轨道 B 静默孤岛硬红线】✗ [硬红线] 连续无对白静默段达 {silent_len} 字（第{silent_s}–{silent_e}段，红线 <320 字；低对话独白锚点必致朱雀切段涨分）")

    if anchor_diag:
        st_match = f"✓ ≤{orig_limit}字" if anchor_diag["max_match"] <= orig_limit else f"✗ >{orig_limit}字"
        if anchor_hard_fail:
            st_cov = "✗ [硬红线] 严重脱锚/断崖洞（轨道 B 须全篇 ≥16% 且 600字最低窗 ≥8.5%，脱锚必被朱雀切黄！）"
        elif anchor_cliff_warn:
            st_cov = "⚠️ 接近边界（建议全篇 ≥18% 且 600字最低窗 ≥10%）"
        else:
            st_cov = "✓ 连续贴合稳健"
        print(f"\n【v2.4.1 精确锚点滚动窗校验 vs {anchor_diag['ref_name']}】")
        print(f"  全篇真实 4-gram：{anchor_diag['full']}% ｜ 600字滚动窗 最低 {anchor_diag['min']}% / 中位 {anchor_diag['med']}% → {st_cov}")
        print(f"  最长连续重合：{anchor_diag['max_match']} 字 → {st_match}" + (f"（「{anchor_diag['sample']}」）" if anchor_diag["max_match"] > 6 else ""))
        print(f"  600字窗序列：{anchor_diag['windows']}")

    if rhythm_vocab_hard_fail:
        print(f"\n【v2.4.1 轨道 B 词汇紧缩硬红线】✗ [硬红线] MATTR={m['MATTR']:.2f}（红线 ≤75.5）或 虚词={m['虚词密度']:.1f}/千（红线 ≥105.0）：脱锚回落 AI 书面词密度必涨分")

    if ai_src_diag:
        st_ai = "✗ [硬红线] 原 AI 稿句骨残留超标（需全篇 ≤7.5% 且 600字最高窗 ≤12.0%）" if ai_src_hard_fail else "✓ 残留已清净"
        print(f"\n【v2.4 改写模式·原 AI 稿残留校验 vs {ai_src_diag['ref_name']}】")
        print(f"  全篇残留 4-gram：{ai_src_diag['full']}% ｜ 600字最高窗：{ai_src_diag['max']}% → {st_ai}")
        print(f"  600字残留窗序列：{ai_src_diag['windows']}")

    for orig in orig_list:
        if orig["max_match"] <= orig_limit:
            status = f"✓ 安全（≤{orig_limit}字，track={track}）"
        else:
            status = f"✗ 超红线（>{orig_limit}字，track={track}，需改写）"
        print(f"\n【原创度校验 vs {orig['ref_name']}】最长连续重合 {orig['max_match']} 字（4-gram 重合 {orig['gram4_overlap']}%）→ {status}")
        if orig["max_match"] > 6:
            print(f"  最大重合片段：「{orig['sample']}」")

    if t2 and not quiet:
        seen = Counter(lb for lb, _ in t2)
        print("\n【T2 文体惯例（真书正常用法，严禁误删）】" + "、".join(f"{k}×{v}" for k, v in seen.most_common()))

    if ok_all:
        print("\n结论：通过 ✓（全部硬红线已清零；按 v2.4 熔断规则请立即停手交稿，勿为软参考带小数点反复返工）")
    else:
        print("\n结论：未通过 ✗（仅修复上述 [硬红线] 与出界包络项，单块最多返工 2 轮，严禁死磕软指标小数点）")
    return 0 if ok_all else 1


def main():
    ap = argparse.ArgumentParser(description="中文小说去 AI 味与语域检查 v2.4.0")
    ap.add_argument("file", type=Path, help="待检稿件路径")
    ap.add_argument("--genre", choices=("male", "female", "suspense", "history"), default="male")
    ap.add_argument("--track", choices=("free", "rhythm"), default="free",
                    help="free=轨道A纯原创(红线≤10字)；rhythm=轨道B跨题材虚词借骨(红线≤18字)")
    ap.add_argument("--register", action="store_true", help="打印 10 项语域坐标")
    ap.add_argument("--ref", type=Path, nargs="+", default=None, help="与一本或多本参考书比对全书原创度")
    ap.add_argument("--anchor", type=Path, default=None, help="v2.4: 与本次实际借用的单整段精确锚点比对全篇+600字滚动窗")
    ap.add_argument("--ai-src", type=Path, default=None, help="v2.4: 改写模式与原 AI 初稿比对全篇+600字句骨残留")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    sys.exit(report(args.file, args.genre, args.quiet, args.json, args.register, args.ref,
                    args.track, args.anchor, args.ai_src))


if __name__ == "__main__":
    main()
