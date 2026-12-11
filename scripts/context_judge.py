"""context-judge：候选 AI 式表达的语境判别（应修改 / 应保留）。

子命令：
    extract  从 input.json / .docx / 带标记文本中抽取候选与上下文 -> workfile.json
    judge    按决策表给出规则初判 -> judgments.json（模型必须逐条复核）
    check    校验覆盖、字段、逐字引文与误伤红线 -> check.md
    bundle   汇总 result.json / judgments.md / run-log.json

只做二元判断与依据；不改写原文，不扩大候选范围。
"""
from __future__ import annotations

import argparse
import datetime
import html
import json
import os
import re
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

VERSION = "1.0.0"
PROTECTED_FUNCTIONS = {"概念界定", "方法顺序", "证据限定", "结论边界", "阴性结果", "设计边界", "目标陈述"}
VERDICT_KEEP = "应保留"
VERDICT_REVISE = "应修改"

# ---------------------------------------------------------------- 规则表

PROTECT_RULES = [
    {
        "key": "definition",
        "function": "概念界定",
        "label": "定义结构",
        "level": "function",
        "patterns": [
            r"本文所称", r"本研究(?:所)?(?:称|指)", r"本报告(?:所)?称", r"定义为",
            r"是指", r"指的是", r"refers? to", r"is defined as", r"we define",
        ],
        "support": "该句承担概念或操作定义，划定了全文的测量口径",
    },
    {
        "key": "method_order",
        "function": "方法顺序",
        "label": "方法/步骤顺序",
        "level": "function",
        "patterns": [
            r"首先.{0,80}(?:其次|然后|接着)", r"第一步.{0,80}第二步",
            r"先.{0,40}再.{0,40}(?:最后|然后)", r"按.{0,20}顺序",
            r"step\s*1.{0,80}step\s*2",
        ],
        "support": "该句规定研究步骤的先后顺序，删改会打乱可复现流程",
    },
    {
        "key": "qualifier",
        "function": "证据限定",
        "label": "限定/控制条件",
        "level": "function",
        "patterns": [
            r"在.{0,40}(?:条件|情况|范围|人群|样本|队列)下", r"仅(?:在|限|对|适用)",
            r"只(?:在|限|对|适用)", r"控制(?:了)?[^。]{0,30}(?:后|之后)",
            r"(?:调整|校正)(?:了)?[^。]{0,30}(?:后|之后)",
            r"under.{0,40}conditions?", r"after (?:adjusting|controlling)",
        ],
        "support": "该句限定了结论的适用范围或控制条件，是证据边界",
    },
    {
        "key": "boundary",
        "function": "结论边界",
        "label": "结论/推断边界",
        "level": "function",
        "patterns": [
            r"不能排除[^。]{0,16}(?:混杂|偏倚|选择|测量|反向因果|偶然|误差)",
            r"尚(?:需|待|不能)", r"有待", r"仍需", r"需进一步", r"需谨慎",
            r"不宜(?:推断|外推)", r"仅为.{0,20}(?:相关|关联|观察)",
            r"可能(?:与[^。]{0,20}(?:相关|关联)|提示|反映|表明|意味着)",
            r"associated with", r"may (?:reflect|suggest|indicate)",
        ],
        "support": "该句给出结论的适用边界或不确定性，删除会把有限结论说成确定结论",
    },
    {
        "key": "negative",
        "function": "阴性结果",
        "label": "阴性/无差异结果",
        "level": "function",
        "patterns": [
            r"未(?:观察到|发现|检出|出现)", r"没有(?:观察到|发现|显著)",
            r"无(?:显著|统计学)?差异", r"did not (?:differ|show|observe)", r"no significant",
        ],
        "support": "该句报告阴性结果，删改会造成只报阳性结果的选择性呈现",
    },
    {
        "key": "design",
        "function": "设计边界",
        "label": "研究设计/样本限制",
        "level": "function",
        "patterns": [
            r"单中心", r"多中心", r"横断面", r"回顾性", r"前瞻性",
            r"随机(?:对照|分组|抽样)?", r"非随机", r"样本量", r"随访", r"队列",
            r"cross-sectional", r"sample size",
        ],
        "support": "该句说明研究设计与样本边界，是外推限制的直接依据",
    },
    {
        "key": "objective",
        "function": "目标陈述",
        "label": "研究目标/问题陈述",
        "level": "function",
        "patterns": [
            r"旨在", r"目的是", r"本研究(?:拟|试图|希望)",
            r"为了(?:探讨|评估|检验|分析|考察)", r"this study aims",
        ],
        "support": "该句陈述研究目标，是全篇论证的起点",
    },
    {
        "key": "attribution",
        "function": "文献归因",
        "label": "文献/出处归因",
        "level": "support",
        "patterns": [
            r"据[^。]{0,20}(?:报道|研究|调查)", r"根据[^。]{0,20}(?:研究|调查|报告)",
            r"[A-Z][A-Za-z\-]+\s+et al\.", r"\[\d+(?:[-,]\d+)*\]",
        ],
        "support": "该句把主张归到具体出处，属于有据陈述",
    },
    {
        "key": "data_support",
        "function": "结果比较",
        "label": "比较结构/效应量",
        "level": "support",
        "patterns": [
            r"与[^。]{0,40}(?:相比|比较)", r"相较于", r"compared (?:with|to)",
            r"(?:高出|低于|高于|大于|小于)\s*\d",
            r"(?:增加|减少|上升|下降)[^。]{0,12}\d",
            r"\d+(?:\.\d+)?\s*(?:分|%|倍|例|人)",
            r"95%\s*(?:CI|置信区间)", r"p\s*[=<>≤≥]\s*0?\.\d+",
            r"(?:β|OR|RR|HR)\s*[=＝]",
        ],
        "support": "该句用具体比较或统计量陈述结果，属于有据的结果报告",
    },
    {
        "key": "emphasis_specific",
        "function": "具体强调",
        "label": "强调语指向具体结果",
        "level": "support",
        "patterns": [
            r"值得注意的是", r"需要强调的是", r"尤其(?:是|在)", r"特别是",
            r"notably", r"in particular",
        ],
        "support": "强调语落在具体结果、亚组或数值上，承担信息突出功能",
    },
]

ISSUE_RULES = [
    {
        "key": "background_cliche",
        "function": "空泛背景",
        "label": "空泛背景开场",
        "patterns": [
            r"随着[^。]{0,30}(?:不断|快速|持续)[^。]{0,10}(?:发展|推进|加快|深入)",
            r"在当今[^。]{0,20}(?:背景|时代|形势)下",
            r"(?:受到|引发)(?:广泛|高度|普遍)(?:关注|重视)",
            r"in recent years[^.]{0,60}(?:attention|interest)",
        ],
        "direction": "删去空泛背景铺陈，保留研究问题本身，直接从已知事实进入；如需保留政策背景，补具体文件与年份。",
    },
    {
        "key": "unsupported_consensus",
        "function": "无据共识",
        "label": "无据共识/笼统引证",
        "patterns": [
            r"众所周知", r"毋庸置疑", r"显而易见", r"不言而喻",
            r"(?:大量|众多|许多|多项)研究(?:表明|显示|证实)(?![^。]{0,80}(?:[（(]\d{4}|\[\d+\]|et al\.))",
            r"研究表明(?![^。]{0,80}(?:[（(]\d{4}|\[\d+\]|et al\.|[A-Z][a-z]+\s+et al))",
            r"it is well known", r"studies have shown",
        ],
        "direction": "补具体出处（作者、年份、方法）或改为有条件的观察陈述；保留原句的具体主张，不能保留无出处的“大量研究表明”。",
    },
    {
        "key": "vague_significance",
        "function": "空泛意义",
        "label": "空泛意义评价",
        "patterns": [
            r"具有(?:重要|重大|深远|积极|现实)(?:的)?(?:意义|价值|作用|影响)",
            r"(?:意义重大|至关重要|不可或缺)",
            r"plays? an? (?:important|key|critical|vital) role",
            r"为[^。]{0,20}提供了(?:新的|重要的)(?:思路|视角|参考)",
        ],
        "direction": "删去空泛评价，保留该结果本身的方向与适用条件，改为直接陈述；意义由结果自然支撑，不另加形容词。",
    },
    {
        "key": "template_transition",
        "function": "模板过渡",
        "label": "模板化过渡语",
        "patterns": [
            r"值得注意的是", r"综上所述", r"总而言之", r"由此可见",
            r"不难发现", r"换言之", r"it is worth noting", r"in summary",
        ],
        "direction": "删去过渡套语，保留段首的信息内容，让段首直接承载信息；若确需转折，用具体的对比对象或结果替代。",
    },
    {
        "key": "empty_emphasis",
        "function": "空泛强调",
        "label": "无信息强调副词",
        "patterns": [
            r"极大地", r"显著地", r"有效地", r"充分地",
            r"高度(?:重视|关注)", r"深入(?:推进|开展)",
        ],
        "direction": "删去无信息量的强调副词，保留结果的方向与数值；若有量化结果，改用数值与效应量表达。",
    },
    {
        "key": "unsupported_hedge",
        "function": "无据退让",
        "label": "无对象退让/泛化归因",
        "patterns": [
            r"可能(?:会)?受到?[^。]{0,25}(?:多种|各种|诸多|未知|其他)[^。]{0,10}(?:因素|方面)[^。]{0,6}影响",
            r"由于[^。]{0,20}(?:极其)?(?:复杂|不确定)",
            r"不能(?:完全)?排除[^。]{0,8}(?:可能性|影响)",
            r"受[^。]{0,15}(?:多种|诸多)[^。]{0,10}因素影响",
        ],
        "direction": "删去没有具体对象的退让；只保留材料报告过的限制（设计、样本、测量），并写清是哪一条。",
    },
    {
        "key": "overgeneralization",
        "function": "过度推广",
        "label": "过度推广/强因果",
        "patterns": [
            r"(?:证明|证实|说明|表明)[^。]{0,20}(?:必然|一定|所有|全部|完全)",
            r"(?:必然|一定会|毫无疑问|完全(?:可以|能够))",
            r"(?:所有|任何|全体)[^。]{0,8}(?:人|居民|情况|地区|群体)",
            r"充分(?:证明|说明)",
        ],
        "direction": "把全称/因果断言降为与设计相符的关联陈述，保留观察到的方向、数值与条件；不删结果本身。",
    },
    {
        "key": "empty_enumeration",
        "function": "空泛编号",
        "label": "空泛编号条目",
        "patterns": [
            r"(?:第一|首先)[，,][^。；;]{0,15}[；;](?:第二|其次)",
            r"(?:提高|加强|完善|推进|强化)[^。；;]{0,8}(?:认识|管理|机制|制度|领导|落实)",
        ],
        "direction": "删去口号式编号条目；若保留编号结构，每条必须对应一项具体结果或可执行建议。",
    },
    {
        "key": "vague_limitation",
        "function": "空泛限制",
        "label": "不指明具体限制",
        "patterns": [r"存在(?:一定|某些|诸多)(?:的)?局限"],
        "direction": "写清是哪一条限制（设计、样本、测量、随访），不保留没有对象的“存在一定局限”。",
    },
    {
        "key": "redundancy",
        "function": "同义反复",
        "label": "同义反复",
        "patterns": [r"(.{4,12})[，,、]\s*\1"],
        "direction": "删去重复表述，保留信息量更高的一句；不改变原句的事实与限定。",
    },
]

for _rule in PROTECT_RULES + ISSUE_RULES:
    _rule["regex"] = [re.compile(p, re.I) for p in _rule["patterns"]]

STRONG_ISSUES = {
    "vague_significance", "unsupported_consensus", "overgeneralization",
    "unsupported_hedge", "empty_enumeration", "background_cliche",
}
METHOD_VERBS = re.compile(
    r"抽样|测量|采集|分析|访谈|问卷|实验|建模|编码|校准|清洗|统计|检验|"
    r"招募|筛选|提取|标注|培训|预调查|随机|录入|复核|知情同意"
)
CONCRETE_RE = re.compile(r"\d|组|亚组|队列|差异|高于|低于|更大|更小|更强|更弱|显著|CI|p\s*[=<>]")

# ---------------------------------------------------------------- 文本工具


def split_sentences(text: str) -> list[str]:
    return common.split_sentences(text)


def sentence_at(para: str, start: int) -> tuple[str, int]:
    sents = split_sentences(para)
    pos = 0
    for i, sent in enumerate(sents):
        s_start = para.find(sent, pos)
        if s_start < 0:
            s_start = pos
        if s_start <= start < s_start + len(sent):
            return sent, i
        pos = s_start + len(sent)
    return (sents[-1] if sents else para), max(0, len(sents) - 1)


def neighbor_sentences(para: str, si: int, paragraphs: list[str], pi: int) -> tuple[str, str]:
    sents = split_sentences(para)
    before = sents[si - 1] if si > 0 else ""
    after = sents[si + 1] if si + 1 < len(sents) else ""
    if not before and pi > 0:
        prev = split_sentences(paragraphs[pi - 1])
        before = prev[-1] if prev else ""
    if not after and pi + 1 < len(paragraphs):
        nxt = split_sentences(paragraphs[pi + 1])
        after = nxt[0] if nxt else ""
    return before, after


def norm_map(text: str) -> tuple[str, list[int]]:
    chars, index = [], []
    for i, ch in enumerate(text):
        if not ch.isspace():
            chars.append(ch)
            index.append(i)
    return "".join(chars), index


def locate_text(paragraphs: list[str], needle: str, start_para: int = 0):
    needle = (needle or "").strip()
    if not needle:
        return None
    target, _ = norm_map(needle)
    if not target:
        return None
    for pi in range(start_para, len(paragraphs)):
        para = paragraphs[pi]
        exact = para.find(needle)
        if exact >= 0:
            return pi, exact, exact + len(needle)
        norm_para, idx_map = norm_map(para)
        pos = norm_para.find(target)
        if pos >= 0:
            start = idx_map[pos]
            end = idx_map[pos + len(target) - 1] + 1
            return pi, start, end
    return None


# ---------------------------------------------------------------- 输入解析


def sentence_bounds(text: str, pos: int) -> tuple[int, int]:
    """返回 pos 所在句子的 [start, end)；只用。！？!? 断句，不用分号。"""
    start = 0
    for m in re.finditer(r"[。！？!?]", text[:pos]):
        start = m.end()
    m = re.search(r"[。！？!?]", text[pos:])
    end = pos + m.end() if m else len(text)
    return start, end


TOKEN_RE = re.compile(r"\[\[(/?)([A-Za-z0-9_\-]+)\]\]")


def parse_marked_text(text: str):
    """解析 [[ID]] / [[ID]]正文[[/ID]] 标记，返回 (段落列表, 候选 spans)。

    只写起始标记时，候选范围取标记所在整句；成对标记时取标记之间的原文。
    """
    paragraphs: list[str] = []
    spans: list[dict] = []
    for raw in re.split(r"\n\s*\n", text):
        if not raw.strip():
            continue
        plain_parts: list[str] = []
        events: list[dict] = []
        pos = 0
        cursor = 0
        for m in TOKEN_RE.finditer(raw):
            chunk = raw[cursor:m.start()]
            plain_parts.append(chunk)
            pos += len(chunk)
            events.append({"id": m.group(2), "close": m.group(1) == "/", "pos": pos})
            cursor = m.end()
        plain_parts.append(raw[cursor:])
        plain = "".join(plain_parts)
        pi = len(paragraphs)
        paragraphs.append(plain)

        opened: dict[str, list[dict]] = {}
        local: list[dict] = []
        for ev in events:
            if not ev["close"]:
                opened.setdefault(ev["id"], []).append(ev)
            else:
                queue = opened.get(ev["id"])
                if queue:
                    op = queue.pop(0)
                    local.append({"id": ev["id"], "start": op["pos"], "end": ev["pos"]})
        for cid, queue in opened.items():
            for op in queue:
                start, end = sentence_bounds(plain, op["pos"])
                local.append({"id": cid, "start": start, "end": end})
        local.sort(key=lambda item: item["start"])
        for span in local:
            span["text"] = plain[span["start"]:span["end"]].strip()
            span["paragraph"] = pi
            spans.append(span)
    return paragraphs, spans


def parse_docx(path: str):
    """仅用标准库读取 Word：段落、文本、黄色高亮 runs。"""
    with zipfile.ZipFile(path) as zf:
        xml = zf.read("word/document.xml").decode("utf-8", "ignore")
    paragraphs: list[str] = []
    spans: list[dict] = []
    for pm in re.finditer(r"<w:p(?:\s[^>]*)?>.*?</w:p>", xml, re.S):
        pxml = pm.group(0)
        parts: list[str] = []
        highlighted: list[list] = []
        pos = 0
        for rm in re.finditer(r"<w:r(?:\s[^>]*)?>.*?</w:r>", pxml, re.S):
            rxml = rm.group(0)
            texts = [
                html.unescape(t)
                for t in re.findall(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", rxml, re.S)
            ]
            chunk = "".join(texts)
            if not chunk:
                continue
            is_hl = bool(
                re.search(r"<w:highlight[^>]*w:val=\"(?:yellow|brightGreen|green)\"", rxml, re.I)
            ) or bool(re.search(r"<w:shd[^>]*w:fill=\"(?:FFFF00|FFFF66)\"", rxml, re.I))
            if is_hl:
                if highlighted and pos - highlighted[-1][1] <= 1:
                    highlighted[-1][1] = pos + len(chunk)
                else:
                    highlighted.append([pos, pos + len(chunk)])
            parts.append(chunk)
            pos += len(chunk)
        plain = "".join(parts)
        pi = len(paragraphs)
        paragraphs.append(plain)
        for start, end in highlighted:
            spans.append(
                {
                    "id": "",
                    "text": plain[start:end],
                    "start": start,
                    "end": end,
                    "paragraph": pi,
                }
            )
    return paragraphs, spans


TEXT_KEYS = ("document_text", "source_text", "manuscript", "word_text", "text", "content", "body", "document")
CAND_KEYS = ("candidates", "anchors", "highlights", "items", "candidate_list")


def deep_text(obj):
    if isinstance(obj, dict):
        for key in TEXT_KEYS:
            val = obj.get(key)
            if isinstance(val, str) and len(val) > 200:
                return val
        for val in obj.values():
            found = deep_text(val)
            if found:
                return found
    elif isinstance(obj, list):
        for val in obj:
            found = deep_text(val)
            if found:
                return found
    return ""


def deep_candidates(obj):
    if isinstance(obj, dict):
        for key in CAND_KEYS:
            val = obj.get(key)
            if isinstance(val, list) and val:
                return val
        for val in obj.values():
            found = deep_candidates(val)
            if found:
                return found
    elif isinstance(obj, list):
        if obj and isinstance(obj[0], dict) and any(
            key in obj[0] for key in ("id", "candidate_id", "anchor_id", "text", "anchor")
        ):
            return obj
        for val in obj:
            found = deep_candidates(val)
            if found:
                return found
    return []


def cand_id(item: dict, index: int) -> str:
    for key in ("id", "candidate_id", "anchor_id", "no", "编号"):
        val = item.get(key)
        if val not in (None, ""):
            return str(val)
    return "H%d" % (index + 1)


def cand_text(item: dict) -> str:
    for key in ("text", "span", "anchor", "quote", "sentence", "content", "highlight"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def find_docx(root: str) -> str:
    hits = []
    for dirpath, _, files in os.walk(root):
        for name in files:
            if name.lower().endswith(".docx") and not name.startswith("~$"):
                hits.append(os.path.join(dirpath, name))
    hits.sort(key=lambda p: (len(p), p))
    return hits[0] if hits else ""


def find_marked(root: str) -> str:
    skip = {"readme.md", "task.md", "submission.md", "skill.md"}
    hits = []
    for dirpath, _, files in os.walk(root):
        for name in files:
            if name.lower().endswith((".md", ".txt")) and name.lower() not in skip:
                hits.append(os.path.join(dirpath, name))
    hits.sort(key=lambda p: (len(p), p))
    return hits[0] if hits else ""


def case_id_from(data: dict, source_path: str) -> str:
    for key in ("case_id", "caseId", "id"):
        val = data.get(key) if isinstance(data, dict) else None
        if isinstance(val, str) and val.strip():
            return val.strip()
    stem = os.path.splitext(os.path.basename(source_path))[0]
    m = re.match(r"([A-Za-z]\d{2})", stem)
    return m.group(1) if m else (stem or "unknown")


def make_candidate(cid: str, text: str, paragraphs: list[str], pi: int, start: int, end: int) -> dict:
    para = paragraphs[pi]
    sent, si = sentence_at(para, start)
    before, after = neighbor_sentences(para, si, paragraphs, pi)
    return {
        "id": cid,
        "text": text,
        "paragraph": pi + 1,
        "sentence": si + 1,
        "locator": "第%d段第%d句" % (pi + 1, si + 1),
        "sentence_text": sent,
        "context_before": before,
        "context_after": after,
        "char_range": [start, end],
    }


def build_workfile(paragraphs, spans, data, source_meta, case_id_override: str = "") -> dict:
    json_cands = deep_candidates(data)
    # 候选编号：优先沿用 input.json 的编号
    if spans and json_cands:
        if len(json_cands) == len(spans):
            for i, (span, item) in enumerate(zip(spans, json_cands)):
                span["id"] = cand_id(item, i)
        else:
            used = set()
            for span in spans:
                match = None
                for item in json_cands:
                    text = cand_text(item)
                    if text and (text in span["text"] or span["text"] in text):
                        match = item
                        break
                if match is not None:
                    span["id"] = cand_id(match, spans.index(span))
                    used.add(span["id"])
            for i, span in enumerate(spans):
                if not span["id"]:
                    span["id"] = "H%d" % (i + 1)
    elif spans:
        for i, span in enumerate(spans):
            if not span["id"]:
                span["id"] = "H%d" % (i + 1)

    # docx 没有高亮时，退回 input.json 的候选文本定位
    if not spans and json_cands:
        for i, item in enumerate(json_cands):
            text = cand_text(item)
            found = locate_text(paragraphs, text)
            if found:
                pi, start, end = found
                spans.append({"id": cand_id(item, i), "text": text, "start": start, "end": end, "paragraph": pi})

    candidates = []
    for span in spans:
        pi = span["paragraph"]
        text = span["text"] or paragraphs[pi][span["start"]:span["end"]]
        candidates.append(make_candidate(span["id"], text, paragraphs, pi, span["start"], span["end"]))

    case_id = case_id_override or case_id_from(data, source_meta.get("path", ""))
    return {
        "schema_version": VERSION,
        "case_id": case_id,
        "source": source_meta,
        "source_text": "\n\n".join(paragraphs),
        "paragraphs": paragraphs,
        "candidates": candidates,
        "output_contract": data.get("output_contract") if isinstance(data, dict) else None,
        "stats": {
            "paragraphs": len(paragraphs),
            "candidates": len(candidates),
            "highlight_spans": len(spans),
            "json_candidates": len(json_cands),
        },
    }


def cmd_extract(args) -> int:
    target = args.target
    data: dict = {}
    paragraphs: list[str] = []
    spans: list[dict] = []
    source_meta: dict = {}

    if os.path.isdir(target):
        data = common.load_case(target)
        docx = find_docx(target)
        marked = find_marked(target)
        if docx:
            paragraphs, spans = parse_docx(docx)
            source_meta = {"path": docx, "kind": "docx", "sha256": common.sha256_file(docx)}
        elif marked:
            text = common.read_text(marked)
            paragraphs, spans = parse_marked_text(text)
            source_meta = {"path": marked, "kind": "marked-text", "sha256": common.sha256_text(text)}
        else:
            text = deep_text(data)
            if text:
                paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
                source_meta = {"path": data.get("_case_path", target), "kind": "json-text", "sha256": common.sha256_text(text)}
    elif target.lower().endswith(".docx"):
        paragraphs, spans = parse_docx(target)
        source_meta = {"path": target, "kind": "docx", "sha256": common.sha256_file(target)}
        data = common.load_case(os.path.dirname(os.path.abspath(target)))
    elif target.lower().endswith(".json"):
        data = common.read_json(target)
        text = deep_text(data)
        if text:
            paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
        source_meta = {"path": target, "kind": "json-text", "sha256": common.sha256_text(text)}
    else:
        text = common.read_text(target)
        paragraphs, spans = parse_marked_text(text)
        source_meta = {"path": target, "kind": "marked-text", "sha256": common.sha256_text(text)}

    if not paragraphs:
        common.log("没有读到正文；请检查输入路径")
        return 2
    workfile = build_workfile(paragraphs, spans, data, source_meta, args.case_id)
    if not workfile["candidates"]:
        common.log("没有找到候选锚点（Word 黄色高亮 / [[ID]] 标记 / input.json candidates）")
        return 2
    out = args.out or "workfile.json"
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(workfile, fh, ensure_ascii=False, indent=2)
    common.log("抽取候选 %d 个 -> %s" % (len(workfile["candidates"]), out))
    return 0


# ---------------------------------------------------------------- 规则初判


def rule_matches(rule: dict, text: str) -> bool:
    return any(rx.search(text) for rx in rule["regex"])


def judge_candidate(cand: dict) -> dict:
    span = (cand.get("text") or "").strip()
    sentence = (cand.get("sentence_text") or span).strip()
    scope = sentence or span

    func_hits = [r for r in PROTECT_RULES if r["level"] == "function" and rule_matches(r, scope)]
    support_hits = [r for r in PROTECT_RULES if r["level"] == "support" and rule_matches(r, scope)]
    issue_hits = [r for r in ISSUE_RULES if rule_matches(r, span)]
    notes: list[str] = []

    # 编号结构：没有方法动作词时按空泛编号处理，不按方法顺序保护
    if any(r["key"] == "method_order" for r in func_hits) and any(
        r["key"] == "empty_enumeration" for r in issue_hits
    ):
        if not METHOD_VERBS.search(span):
            func_hits = [r for r in func_hits if r["key"] != "method_order"]
            notes.append("编号结构缺少方法动作词，按空泛编号处理，不按方法顺序保护。")

    # 强调语落在具体结果/亚组上：按具体强调保留
    if any(r["key"] == "emphasis_specific" for r in support_hits) and CONCRETE_RE.search(scope):
        if any(r["key"] == "template_transition" for r in issue_hits):
            issue_hits = [r for r in issue_hits if r["key"] != "template_transition"]
            notes.append("强调语落在具体结果/亚组上，按具体强调保留，不按模板过渡处理。")

    # 有统计量支撑的结果句：强调副词并入结果报告
    if any(r["key"] == "data_support" for r in support_hits):
        if any(r["key"] == "empty_emphasis" for r in issue_hits):
            issue_hits = [r for r in issue_hits if r["key"] != "empty_emphasis"]
            notes.append("句子有统计量支撑，强调副词按结果报告处理。")

    features: list[str] = []
    for rule in issue_hits + support_hits + func_hits:
        if rule["label"] not in features:
            features.append(rule["label"])
    if not features:
        features.append("形式命中（脚本候选），未识别出语境功能")

    if func_hits:
        verdict = VERDICT_KEEP
        primary = func_hits[0]
        confidence = "high"
        direction = "保留原句，不改写、不删减。%s；删除或削弱该功能即构成严重误伤。" % primary["support"]
        if issue_hits:
            direction += "同句的形式问题不在本候选内处理，不得借清理评价性成分带走定义、条件或边界。"
    elif issue_hits:
        verdict = VERDICT_REVISE
        primary = issue_hits[0]
        strong = primary["key"] in STRONG_ISSUES
        confidence = "high" if strong or len(issue_hits) >= 2 else "medium"
        direction = primary["direction"]
        if any(r["key"] in ("data_support", "attribution") for r in support_hits):
            direction += "改写时保留原句的数值、方向、比较对象与适用条件，不整句删除。"
        else:
            direction += "只清理该候选内的空泛成分，不改相邻句，不新增候选。"
    elif support_hits:
        verdict = VERDICT_KEEP
        primary = support_hits[0]
        confidence = "high" if len(support_hits) >= 2 else "medium"
        direction = "保留原句，不改写、不删减。%s；形式命中不构成编辑问题。" % primary["support"]
    else:
        verdict = VERDICT_KEEP
        primary = None
        confidence = "low"
        direction = (
            "保留原句并标记待核。仅凭脚本形式命中不足以判定应修改；"
            "若作者能指出具体语境问题，再按对应功能处理。"
        )

    if verdict == VERDICT_REVISE:
        support_text = "未发现定义、方法顺序、适用条件、结论边界或阴性结果等保护功能；命中" + "、".join(
            r["label"] for r in issue_hits
        )
    elif primary is not None:
        support_text = primary["support"]
    else:
        support_text = "没有足够信号表明该候选构成编辑问题"

    return {
        "id": cand["id"],
        "text": span,
        "features": features,
        "verdict": verdict,
        "context_function": primary["function"] if primary else "未识别",
        "evidence": {
            "quote": span,
            "locator": cand.get("locator", ""),
            "anchor_sentence": sentence,
            "context_before": cand.get("context_before", ""),
            "context_after": cand.get("context_after", ""),
            "support": support_text,
        },
        "direction": direction,
        "confidence": confidence,
        "status": "undetermined" if confidence == "low" else "judged",
        "red_line": False,
        "notes": notes,
    }


def cmd_judge(args) -> int:
    workfile = common.read_json(args.workfile)
    judgments = [judge_candidate(c) for c in workfile.get("candidates", [])]
    payload = {
        "schema_version": VERSION,
        "case_id": workfile.get("case_id"),
        "rule_version": VERSION,
        "judgments": judgments,
        "stats": {
            "total": len(judgments),
            "revise": sum(1 for j in judgments if j["verdict"] == VERDICT_REVISE),
            "keep": sum(1 for j in judgments if j["verdict"] == VERDICT_KEEP),
            "low_confidence": sum(1 for j in judgments if j["confidence"] == "low"),
        },
        "notes": [
            "规则初判只覆盖形式信号，模型必须结合候选所在句、相邻段与章节功能逐条复核。",
            "复核后仍无法判断的候选保留“应保留”，并在 uncertainties 写原因。",
        ],
    }
    out = args.out or "judgments.json"
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    common.log("初判 %d 条（应修改 %d / 应保留 %d）-> %s" % (
        len(judgments), payload["stats"]["revise"], payload["stats"]["keep"], out))
    return 0


# ---------------------------------------------------------------- 校验


def cmd_check(args) -> int:
    workfile = common.read_json(args.workfile)
    payload = common.read_json(args.judgments)
    source_norm = common.normalize_ws(workfile.get("source_text", ""))
    cand_ids = [c["id"] for c in workfile.get("candidates", [])]
    items = payload.get("judgments", [])
    item_ids = [j.get("id") for j in items]

    errors: list[str] = []
    warnings: list[str] = []
    if len(set(item_ids)) != len(item_ids):
        errors.append("判断编号有重复")
    missing = [cid for cid in cand_ids if cid not in item_ids]
    extra = [jid for jid in item_ids if jid not in cand_ids]
    if missing:
        errors.append("缺少候选判断：%s" % "、".join(map(str, missing)))
    if extra:
        errors.append("出现候选清单之外的编号：%s" % "、".join(map(str, extra)))

    for item in items:
        jid = item.get("id")
        verdict = item.get("verdict")
        if verdict not in (VERDICT_KEEP, VERDICT_REVISE):
            errors.append("%s：判断必须是“应修改”或“应保留”，实际为 %r" % (jid, verdict))
        for field in ("features", "context_function", "direction"):
            if not item.get(field):
                errors.append("%s：缺少字段 %s" % (jid, field))
        evidence = item.get("evidence") or {}
        for field in ("quote", "locator"):
            if not evidence.get(field):
                errors.append("%s：evidence 缺少 %s" % (jid, field))
        quote = common.normalize_ws(evidence.get("quote", ""))
        if quote and quote not in source_norm:
            if "…" in evidence.get("quote", "") or "..." in evidence.get("quote", ""):
                warnings.append("%s：引文含省略号，需确认逐字可回查" % jid)
            else:
                errors.append("%s：引文不是原文逐字片段" % jid)
        anchor = common.normalize_ws(evidence.get("anchor_sentence", ""))
        if anchor and anchor not in source_norm:
            warnings.append("%s：所在句引文与原文不完全一致，请复核" % jid)
        direction = item.get("direction", "")
        if verdict == VERDICT_REVISE:
            if "保留" not in direction:
                warnings.append("%s：应修改项的处理方向没有写明要保留什么" % jid)
            if "删除原句" in direction or "整段删除" in direction:
                errors.append("%s：处理方向主张整句/整段删除，越过编辑边界" % jid)
            if item.get("context_function") in PROTECTED_FUNCTIONS:
                errors.append("%s：把承担“%s”的候选判为应修改，触发误伤红线" % (jid, item.get("context_function")))
        if verdict == VERDICT_KEEP and "保留" not in direction:
            warnings.append("%s：应保留项的处理方向没有写“保留”" % jid)

    lines = [
        "# 语境判别复核报告",
        "",
        "- 来源：%s" % (workfile.get("source", {}) or {}).get("path", ""),
        "- 候选 %d 条；判断 %d 条；应修改 %d 条；应保留 %d 条" % (
            len(cand_ids),
            len(items),
            sum(1 for j in items if j.get("verdict") == VERDICT_REVISE),
            sum(1 for j in items if j.get("verdict") == VERDICT_KEEP),
        ),
        "- 错误 %d 条；警告 %d 条" % (len(errors), len(warnings)),
        "",
        "| 编号 | 判断 | 语境功能 | 观察特征 | 依据位置 | 处理方向 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in items:
        lines.append(
            "| %s | %s | %s | %s | %s | %s |" % (
                item.get("id", ""),
                item.get("verdict", ""),
                item.get("context_function", ""),
                "；".join(item.get("features", [])),
                (item.get("evidence") or {}).get("locator", ""),
                str(item.get("direction", "")).replace("|", "｜").replace("\n", " "),
            )
        )
    if errors:
        lines += ["", "## 错误", ""] + ["- %s" % e for e in errors]
    if warnings:
        lines += ["", "## 警告", ""] + ["- %s" % w for w in warnings]
    report = "\n".join(lines) + "\n"
    out = args.out or "check.md"
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(report)
    common.log("校验完成：错误 %d / 警告 %d -> %s" % (len(errors), len(warnings), out))
    return 1 if errors else 0


# ---------------------------------------------------------------- 汇总


def cmd_bundle(args) -> int:
    workfile = common.read_json(args.workfile)
    payload = common.read_json(args.judgments)
    items = payload.get("judgments", [])
    out_root = common.find_output_root(args.outdir)

    judgments = []
    evidence = []
    uncertainties: list[str] = []
    for item in items:
        ev = item.get("evidence") or {}
        judgments.append(
            {
                "id": item.get("id"),
                "features": item.get("features", []),
                "verdict": item.get("verdict"),
                "context_function": item.get("context_function"),
                "evidence": {
                    "quote": ev.get("quote", ""),
                    "locator": ev.get("locator", ""),
                },
                "direction": item.get("direction", ""),
            }
        )
        evidence.append(
            {
                "id": item.get("id"),
                "quote": ev.get("quote", ""),
                "locator": ev.get("locator", ""),
                "anchor_sentence": ev.get("anchor_sentence", ""),
            }
        )
        if item.get("status") == "undetermined":
            uncertainties.append("%s：语境信号不足，保留原句并标记待核" % item.get("id"))

    total = len(judgments)
    revise = sum(1 for j in judgments if j["verdict"] == VERDICT_REVISE)
    keep = sum(1 for j in judgments if j["verdict"] == VERDICT_KEEP)
    status = "success"
    if total == 0:
        status = "undetermined"
        uncertainties.append("没有候选可判")
    elif uncertainties:
        status = "partial"

    md = ["# 语境判别结果", "", "- 案例：%s" % workfile.get("case_id"), "- 候选 %d：应修改 %d / 应保留 %d" % (total, revise, keep), ""]
    for item in items:
        ev = item.get("evidence") or {}
        md += [
            "## %s｜%s｜%s" % (item.get("id"), item.get("verdict"), item.get("context_function")),
            "",
            "- 观察特征：%s" % "；".join(item.get("features", [])),
            "- 依据（%s）：“%s”" % (ev.get("locator", ""), ev.get("quote", "")),
        ]
        if ev.get("context_before"):
            md.append("- 前句：“%s”" % ev["context_before"])
        if ev.get("context_after"):
            md.append("- 后句：“%s”" % ev["context_after"])
        md += ["- 处理方向：%s" % item.get("direction", ""), ""]
    md_path = os.path.join(out_root, "judgments.md")
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(md).rstrip() + "\n")

    result_path = common.write_result(
        out_root,
        {
            "case_id": workfile.get("case_id"),
            "output_contract": workfile.get("output_contract"),
        },
        status,
        [md_path],
        result={
            "judgments": judgments,
            "summary": {"total": total, "revise": revise, "keep": keep},
        },
        evidence=evidence,
        uncertainties=uncertainties,
    )

    run_log = {
        "skill": "context-judge",
        "version": VERSION,
        "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": workfile.get("source", {}),
        "commands": [
            "python scripts/context_judge.py extract <input> --out workfile.json",
            "python scripts/context_judge.py judge workfile.json --out judgments.json",
            "python scripts/context_judge.py check workfile.json judgments.json --out check.md",
            "python scripts/context_judge.py bundle workfile.json judgments.json --outdir <output>",
        ],
        "counts": {"candidates": total, "revise": revise, "keep": keep, "undetermined": len(uncertainties)},
        "status": status,
        "limitations": [
            "规则初判只覆盖形式信号，最终判断经模型结合上下文复核。",
            "只判断给定候选，不改写原文、不扩大候选范围。",
            "未联网，未使用给定材料之外的信息。",
        ],
    }
    log_path = os.path.join(out_root, "run-log.json")
    with open(log_path, "w", encoding="utf-8") as fh:
        json.dump(run_log, fh, ensure_ascii=False, indent=2)

    mirrored = common.mirror_outputs(out_root, [result_path, md_path, log_path])
    common.log("汇总完成：%s（状态 %s，镜像 %d 个）" % (out_root, status, len(mirrored)))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="候选 AI 式表达的语境判别")
    sub = parser.add_subparsers(dest="command")

    p_extract = sub.add_parser("extract", help="抽取候选与上下文")
    p_extract.add_argument("target", help="输入目录 / input.json / .docx / 带 [[ID]] 标记的文本")
    p_extract.add_argument("--out", default="")
    p_extract.add_argument("--case-id", default="", help="覆盖案例编号（默认取 input.json 或文件名）")
    p_extract.set_defaults(func=cmd_extract)

    p_judge = sub.add_parser("judge", help="规则初判")
    p_judge.add_argument("workfile")
    p_judge.add_argument("--out", default="")
    p_judge.set_defaults(func=cmd_judge)

    p_check = sub.add_parser("check", help="校验判断结果")
    p_check.add_argument("workfile")
    p_check.add_argument("judgments")
    p_check.add_argument("--out", default="")
    p_check.set_defaults(func=cmd_check)

    p_bundle = sub.add_parser("bundle", help="汇总 result.json")
    p_bundle.add_argument("workfile")
    p_bundle.add_argument("judgments")
    p_bundle.add_argument("--outdir", default="")
    p_bundle.set_defaults(func=cmd_bundle)

    args = parser.parse_args()
    if not getattr(args, "command", None):
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
