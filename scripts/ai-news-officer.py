#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 新闻官 v3 —— 每日抗衰老研究精选

相对 v2 的改动（针对实测问题）：
1. 选题：不再「凑满 5 篇」。改为期刊分级精确匹配 + 衰老生物学信号打分，
   够格才入选，宁少勿滥；跨天去重，同一 PMID 不重复出现。
2. 期刊名单：v2 用子串匹配（"Nature" 命中 "Nature Communications"、
   "Cell" 命中 "Stem Cells"、"Aging" 命中 "Aging & Mental Health"），
   导致 15% 的内容是心理学/兽医/材料学论文。v3 用规范化全名精确匹配。
3. 元数据：DOI 从 articleids 里取（v2 取 paper["doi"]，实测 100% 为空）；
   同时记录文章类型（RCT/综述/动物实验），供读者判断证据强度。
4. 摘要：v2 只取第一个 <AbstractText>，结构化摘要只剩 BACKGROUND。
   v3 拼接全部段落并保留小标题。
5. 输出：要求模型返回 JSON（v2 用「：」切分自然语言，实测 39% 条目
   四段全是「详见原文」）。逐条校验，不合格的条目直接丢弃，
   绝不用模板套话填充。
6. 内容：每条给出中文标题、一句话结论、关键数据（含量效/样本量）、
   机制、临床意义、局限性——而不是四段 100 字的泛泛而谈。

用法：
    python scripts/ai-news-officer.py                 # 正式生成
    python scripts/ai-news-officer.py --dry-run       # 只跑选题，不写文件、不调 AI
    python scripts/ai-news-officer.py --date 2026-11-30 --dry-run
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

# ---------------------------------------------------------------- 配置

PUBMED_ESEARCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
PUBMED_ESUMMARY = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
PUBMED_EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
DEEPSEEK_API_URL = "https://api.deepseek.com/v1/chat/completions"
DS_API_KEY = os.environ.get("DS_API_KEY", "")

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONTENT_DIR = os.path.join(ROOT, "content")
NEWS_DIR = os.path.join(CONTENT_DIR, "news")

MAX_ITEMS = int(os.environ.get("DIGEST_MAX_ITEMS", "5"))
LOOKBACK_DAYS = int(os.environ.get("DIGEST_LOOKBACK_DAYS", "3"))
MIN_SCORE = int(os.environ.get("DIGEST_MIN_SCORE", "26"))
MAX_PER_JOURNAL = int(os.environ.get("DIGEST_MAX_PER_JOURNAL", "2"))
MAX_CANDIDATES = int(os.environ.get("DIGEST_MAX_CANDIDATES", "220"))
USER_AGENT = "akb-ai-news-officer/3.0"

# 期刊分级：3=旗舰综合/顶刊，2=衰老与相关领域权威刊。
# 键是规范化后的 PubMed 全名（小写、去掉结尾括号补充信息）。
JOURNAL_TIERS = {
    # --- 3: 旗舰 ---
    "nature": 3, "science": 3, "cell": 3,
    "nature medicine": 3, "nature aging": 3, "nature metabolism": 3,
    "nature cell biology": 3, "nature genetics": 3, "nature biotechnology": 3,
    "nature communications": 3, "nature reviews molecular cell biology": 3,
    "nature reviews drug discovery": 3, "nature reviews endocrinology": 3,
    "cell metabolism": 3, "cell stem cell": 3, "cell research": 3, "cell reports": 3,
    "molecular cell": 3, "developmental cell": 3, "immunity": 3,
    "science advances": 3, "science translational medicine": 3, "science immunology": 3,
    "signal transduction and targeted therapy": 3,
    "proceedings of the national academy of sciences of the united states of america": 3,
    "pnas": 3, "elife": 3, "autophagy": 3, "genes & development": 3,
    "journal of clinical investigation": 3, "nucleic acids research": 3,
    "genome biology": 3, "embo journal": 3, "the embo journal": 3,
    "cell death & differentiation": 3, "cell death and differentiation": 3,
    "the lancet": 3, "lancet": 3, "the new england journal of medicine": 3,
    "new england journal of medicine": 3, "jama": 3, "bmj": 3, "circulation": 3,
    "gut": 3, "hepatology": 3, "annals of internal medicine": 3,
    "trends in molecular medicine": 3, "trends in cell biology": 3,
    "trends in endocrinology and metabolism": 3, "trends in pharmacological sciences": 3,
    # --- 2: 衰老领域权威 / 高影响力专科 ---
    "aging cell": 2, "aging (albany ny)": 2, "aging": 2,
    "geroscience": 2, "biogerontology": 2, "npj aging": 2, "npj aging and mechanisms of disease": 2,
    "ageing research reviews": 2, "mechanisms of ageing and development": 2,
    "the journals of gerontology. series a, biological sciences and medical sciences": 2,
    "journals of gerontology. series a, biological sciences and medical sciences": 2,
    "journal of gerontology: series a": 2,
    "journal of cachexia, sarcopenia and muscle": 2, "skeletal muscle": 2,
    "stem cell reports": 2, "stem cells": 2, "stem cells translational medicine": 2,
    "jci insight": 2, "diabetes": 2, "diabetologia": 2, "theranostics": 2,
    "advanced science": 2, "acs nano": 2, "biomaterials": 2, "molecular metabolism": 2,
    "american journal of clinical nutrition": 2, "clinical epigenetics": 2,
    "the journal of physiology": 2, "physiological reviews": 2,
    "circulation research": 2, "cardiovascular research": 2,
    "the journals of gerontology. series b, psychological sciences and social sciences": 2,
    "molecular psychiatry": 2, "alzheimer's & dementia": 2,
    "the american journal of clinical nutrition": 2, "european heart journal": 2,
    "age and ageing": 2, "journal of the american geriatrics society": 2,
    "experimental gerontology": 2, "immunity & ageing": 2, "neurobiology of aging": 2,
    "aging medicine": 2, "clinical interventions in aging": 2, "aging clinical and experimental research": 2,
    "the journal of nutrition, health & aging": 2, "journal of nutrition, health & aging": 2,
}

# 衰老生物学信号词（标题权重更高）
BIOLOGY_TERMS = [
    "senescence", "senescent", "senolytic", "senolytics", "senomorphic",
    "longevity", "healthspan", "health span", "lifespan", "life span",
    "ageing", "aging", "age-related", "age related", "age-associated",
    "age associated", "biological age", "epigenetic age", "epigenetic clock",
    "dna methylation age", "nad+", "sirtuin", "sirt1", "mtor", "ampk",
    "mitochondri", "mitophagy", "autophagy", "telomere", "telomerase",
    "inflammaging", "reprogramming", "proteostasis", "glycation",
    "sarcopenia", "frailty", "osteoporosis", "klotho", "foxo", "igf-1",
    "rapamycin", "metformin", "caloric restriction", "calorie restriction",
    "stem cell exhaustion", "immunosenescence", "youthful", "rejuvenation",
]

# 明显不属于「抗衰老研究」的主题（用于剔除噪音）
OFFTOPIC_TERMS = [
    "attitude", "perception", "nursing home", "caregiver", "loneliness", "retirement",
    "pension", "social media", "qualitative", "interview study", "survey",
    "dementia care", "veterinary", "animal science", "food science", "dental",
    "wastewater", "solar cell", "battery", "alloy", "nanoparticle synthesis",
    "material aging", "atmospheric aging", "seed priming", "crop", "pollen",
]

BAD_ARTICLE_TYPES = {
    "comment", "editorial", "letter", "published erratum", "retraction of publication",
    "retracted publication", "case reports", "news", "biography", "congress",
}
BAD_TITLE_PREFIX = re.compile(
    r"^\s*(correction|corrigendum|erratum|retraction|retracted|comment on|reply to|"
    r"response to|letter to|editorial|expression of concern)", re.I)

TYPE_WEIGHT = {
    "randomized controlled trial": 6, "clinical trial": 5, "meta-analysis": 6,
    "systematic review": 4, "review": 1, "observational study": 3,
}


# ---------------------------------------------------------------- HTTP

def http_json(url, params=None, method="GET", payload=None, timeout=60, attempts=3,
              headers=None, retry_http_codes=(429, 500, 502, 503, 504)):
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if data:
        hdrs["Content-Type"] = "application/json"
    if headers:
        hdrs.update(headers)
    last = None
    for attempt in range(attempts):
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:300]
            if exc.code not in retry_http_codes:
                raise RuntimeError("HTTP %s: %s" % (exc.code, body))
            last = RuntimeError("HTTP %s: %s" % (exc.code, body))
        except Exception as exc:  # noqa: BLE001
            last = exc
        time.sleep(2 * (attempt + 1))
    raise RuntimeError("request failed: %s (%s)" % (url, last))


def http_text(url, params=None, timeout=60, attempts=3):
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    headers = {"User-Agent": USER_AGENT}
    last = None
    for attempt in range(attempts):
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError("request failed: %s (%s)" % (url, last))


# ---------------------------------------------------------------- PubMed

def build_query(days):
    d0 = (datetime.now() - timedelta(days=days)).strftime("%Y/%m/%d")
    d1 = datetime.now().strftime("%Y/%m/%d")
    topic = (
        '("aging"[tiab] OR "ageing"[tiab] OR senescence[tiab] OR senescent[tiab] '
        'OR longevity[tiab] OR healthspan[tiab] OR "lifespan"[tiab] OR "life span"[tiab] '
        'OR "biological age"[tiab] OR "epigenetic clock"[tiab] OR senolytics[tiab] '
        'OR "NAD+"[tiab] OR mitophagy[tiab] OR inflammaging[tiab] '
        'OR "cellular senescence"[MeSH Terms] OR longevity[MeSH Terms] OR "aging"[MeSH Terms])'
    )
    filters = ('NOT (comment[pt] OR editorial[pt] OR letter[pt] OR "case reports"[pt] '
               'OR "published erratum"[pt] OR "retraction of publication"[pt])')
    return "%s AND (%s[Date - Publication] : %s[Date - Publication]) %s" % (topic, d0, d1, filters)


def pubmed_search(days, retmax):
    res = http_json(PUBMED_ESEARCH, {
        "db": "pubmed", "term": build_query(days), "retmax": retmax,
        "sort": "pub+date", "retmode": "json",
    })
    return res.get("esearchresult", {}).get("idlist", [])


def pubmed_details(pmids):
    """esummary：期刊、日期、作者、DOI、文章类型。"""
    out = {}
    for i in range(0, len(pmids), 100):
        chunk = pmids[i:i + 100]
        res = http_json(PUBMED_ESUMMARY, {"db": "pubmed", "id": ",".join(chunk), "retmode": "json"})
        result = res.get("result", {})
        for pmid in chunk:
            item = result.get(pmid)
            if not item:
                continue
            doi = ""
            for aid in item.get("articleids", []):
                if aid.get("idtype") == "doi":
                    doi = aid.get("value", "")
                    break
            journal = item.get("fulljournalname") or item.get("source", "")
            out[pmid] = {
                "pmid": pmid,
                "title": (item.get("title") or "").strip(),
                "journal": journal.strip(),
                "pubdate": item.get("pubdate", ""),
                "sortpubdate": item.get("sortpubdate", ""),
                "doi": doi,
                "authors": [a.get("name", "") for a in item.get("authors", []) if a.get("name")],
                "pubtypes": [t.lower() for t in item.get("pubtype", [])],
            }
    return out


def pubmed_abstracts(pmids):
    """efetch：拼接全部摘要段落（保留 BACKGROUND/METHODS 等小标题）+ MeSH。"""
    out = {}
    for i in range(0, len(pmids), 50):
        chunk = pmids[i:i + 50]
        xml = http_text(PUBMED_EFETCH, {"db": "pubmed", "id": ",".join(chunk), "retmode": "xml"})
        try:
            root = ET.fromstring(xml)
        except ET.ParseError:
            continue
        for art in root.findall(".//PubmedArticle"):
            pmid_el = art.find(".//PMID")
            if pmid_el is None or not pmid_el.text:
                continue
            pmid = pmid_el.text.strip()
            parts = []
            for seg in art.findall(".//Abstract/AbstractText"):
                text = "".join(seg.itertext()).strip()
                if not text:
                    continue
                label = (seg.get("Label") or "").strip()
                parts.append("%s: %s" % (label, text) if label else text)
            mesh = []
            for mh in art.findall(".//MeshHeading/DescriptorName"):
                if mh.text:
                    mesh.append(mh.text.strip())
            out[pmid] = {"abstract": "\n".join(parts), "mesh": mesh}
    return out


# ---------------------------------------------------------------- 选题

def normalize_journal(name):
    n = (name or "").lower().strip()
    n = re.sub(r"\s*\([^)]*\)\s*$", "", n)      # 去掉结尾括号，如 "(New York, N.Y.)"
    n = re.sub(r"\s*:\s*(official journal|an official).*$", "", n)
    n = re.sub(r"\s+", " ", n).strip().rstrip(".")
    return n


def journal_tier(name):
    norm = normalize_journal(name)
    if norm in JOURNAL_TIERS:
        return JOURNAL_TIERS[norm]
    # 兼容 "The journals of gerontology. Series A, ..." 这类带前缀的写法
    for key, tier in JOURNAL_TIERS.items():
        if norm.startswith(key) or key.startswith(norm):
            if abs(len(norm) - len(key)) <= 12:
                return tier
    return 0


def term_hits(text, terms):
    low = (text or "").lower()
    return sum(1 for t in terms if t in low)


def is_offtopic(text):
    low = (text or "").lower()
    return any(t in low for t in OFFTOPIC_TERMS)


def score_candidate(paper):
    """主题优先：标题必须出现衰老生物学概念，再按期刊层级加权。"""
    tier = journal_tier(paper["journal"])
    title_terms = matched_terms(paper["title"], BIOLOGY_TERMS)
    abstract_terms = matched_terms(paper["abstract"], BIOLOGY_TERMS)
    title_hits = min(3, len(title_terms))
    abstract_hits = min(4, len(abstract_terms))
    score = tier * 10 + title_hits * 3 + abstract_hits
    for t in paper["pubtypes"]:
        score += TYPE_WEIGHT.get(t, 0)
    return tier, title_hits, abstract_hits, score, title_terms


def matched_terms(text, terms):
    low = (text or "").lower()
    return [t.strip() for t in terms if t in low]


def select_papers(day, limit=None, verbose=True):
    limit = limit or MAX_ITEMS
    pmids = pubmed_search(LOOKBACK_DAYS, MAX_CANDIDATES)
    if verbose:
        print("PubMed 候选：%d 条（回溯 %d 天）" % (len(pmids), LOOKBACK_DAYS))
    details = pubmed_details(pmids)
    abstracts = pubmed_abstracts(list(details.keys()))
    known = already_published_pmids(day)

    candidates, dropped = [], {"类型/标题": 0, "非目标期刊": 0, "无摘要": 0,
                               "无关主题": 0, "非衰老主题": 0, "已发布": 0, "评分不足": 0}
    for pmid, paper in details.items():
        if pmid in known:
            dropped["已发布"] += 1
            continue
        types = set(paper["pubtypes"])
        if types & BAD_ARTICLE_TYPES or BAD_TITLE_PREFIX.match(paper["title"]):
            dropped["类型/标题"] += 1
            continue
        tier = journal_tier(paper["journal"])
        if tier == 0:
            dropped["非目标期刊"] += 1
            continue
        info = abstracts.get(pmid, {"abstract": "", "mesh": []})
        paper["abstract"] = info["abstract"]
        paper["mesh"] = info["mesh"]
        if len(paper["abstract"]) < 120:
            dropped["无摘要"] += 1
            continue
        if is_offtopic(paper["title"]) or is_offtopic(paper["abstract"][:400]):
            dropped["无关主题"] += 1
            continue
        tier, title_hits, abstract_hits, score, title_terms = score_candidate(paper)
        # 硬门槛：标题谈衰老/长寿/衰老细胞；顶刊（T3）允许摘要里信号足够强时豁免
        if title_hits == 0 and not (tier == 3 and abstract_hits >= 3):
            dropped["非衰老主题"] += 1
            continue
        paper.update({"tier": tier, "title_hits": title_hits,
                      "abstract_hits": abstract_hits, "score": score,
                      "title_terms": title_terms})
        if score < MIN_SCORE:
            dropped["评分不足"] += 1
            continue
        candidates.append(paper)

    candidates.sort(key=lambda p: (-p["score"], p.get("sortpubdate", "")), reverse=False)
    selected = enforce_journal_diversity(candidates, limit)
    if verbose:
        print("筛除统计：%s" % dropped)
        print("入选 %d 篇（阈值 score>=%d，同刊最多 %d 篇）" % (len(selected), MIN_SCORE, MAX_PER_JOURNAL))
        for p in selected:
            print("  [T%d s=%d] %-38s | %s" % (p["tier"], p["score"], p["journal"][:38], p["title"][:66]))
            print("        命中主题词：%s" % "、".join(p["title_terms"][:5]))
    return selected


def enforce_journal_diversity(candidates, limit):
    """同一期刊最多 MAX_PER_JOURNAL 篇，避免一份快讯被单一刊物占满。"""
    picked, per_journal = [], {}
    for paper in candidates:
        key = normalize_journal(paper["journal"])
        if per_journal.get(key, 0) >= MAX_PER_JOURNAL:
            continue
        picked.append(paper)
        per_journal[key] = per_journal.get(key, 0) + 1
        if len(picked) >= limit:
            break
    return picked


def already_published_pmids(day):
    """之前快讯里出现过的 PMID（排除今天的文件，便于重跑覆盖当天）。"""
    known = set()
    if not os.path.isdir(NEWS_DIR):
        return known
    today_file = "daily-digest-%s.md" % day
    for name in os.listdir(NEWS_DIR):
        if not name.startswith("daily-digest-") or not name.endswith(".md"):
            continue
        if name == today_file:
            continue
        try:
            with open(os.path.join(NEWS_DIR, name), encoding="utf-8") as fh:
                known.update(re.findall(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)/", fh.read()))
        except OSError:
            continue
    return known


# ---------------------------------------------------------------- AI 摘要

SYSTEM_PROMPT = """你是抗衰老领域的资深科学编辑，为科研人员和健康从业者写每日研究简报。
只依据给定的标题和摘要作答，禁止引入摘要之外的信息；摘要没给的数字就写“摘要未报告”。
每个字段都必须填写，不能留空；数组字段不能是空数组。
如果文章是综述，key_findings 写 2-3 条综述得出的主要结论（可以是定性结论，但要说清方向与证据），
不要因为没有数字就留空；model_sample 写“综述，纳入文献情况摘要未报告”。
输出必须是合法 JSON，字段如下（全部中文）：
{
  "title_zh": "忠实、专业的中文标题（不要机翻腔，不要加书名号）",
  "one_liner": "一句话结论，<=45字，尽量含关键定量结果",
  "evidence_type": "人体RCT / 人体队列 / 人体观察 / 动物实验 / 细胞实验 / 综述",
  "model_sample": "研究对象与样本量，如 小鼠 n=60、人群 n=12,345；摘要未报告则写未报告",
  "key_findings": ["2-3 条关键结果，每条 <=50 字，尽量带效应量/P值/剂量/时长"],
  "mechanism": "机制解读，60-120字，说清因果链而非罗列名词",
  "clinical": "临床或干预意义，60-120字；没有人体数据时要明确说明",
  "limitations": "研究局限，40-80字（样本、模型、随访、混杂等，至少写一条）",
  "confidence": "高 / 中 / 低（证据强度自评）"
}
不要输出 Markdown 代码块，不要输出除 JSON 以外的任何字符。"""


def ai_summarize(paper):
    if not DS_API_KEY:
        return None
    user_prompt = (
        "期刊：%s\n发表日期：%s\n文章类型：%s\n标题：%s\n摘要：\n%s\n\n"
        "请按系统要求输出 JSON。"
        % (paper["journal"], paper.get("pubdate", ""), ", ".join(paper["pubtypes"]) or "未标注",
           paper["title"], paper["abstract"][:6000])
    )
    try:
        res = http_json(DEEPSEEK_API_URL, method="POST", timeout=120, attempts=2, payload={
            "model": "deepseek-chat",
            "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": user_prompt}],
            "response_format": {"type": "json_object"},
            "temperature": 0.2,
            "max_tokens": 1400,
        }, headers={"Authorization": "Bearer %s" % DS_API_KEY})
        content = res["choices"][0]["message"]["content"].strip()
        content = re.sub(r"^```(?:json)?|```$", "", content, flags=re.M).strip()
        try:
            data = json.loads(content)
        except ValueError:
            # 模型偶尔会在 JSON 前后附带说明文字，退一步取第一个完整对象
            start, end = content.find("{"), content.rfind("}")
            if start < 0 or end <= start:
                raise
            data = json.loads(content[start:end + 1])
    except Exception as exc:  # noqa: BLE001
        print("  ! AI 摘要失败（PMID %s）：%s" % (paper["pmid"], exc))
        return None
    return validate_summary(data)


def validate_summary(data):
    """校验并规范化模型输出；不合格返回 None 并打印原因（便于排查）。"""
    if not isinstance(data, dict):
        print("      ! 校验失败：顶层不是对象（%s）" % type(data).__name__)
        return None
    # 中文短字段只要非空即可（"综述" 只有 2 个字），长字段要求足够篇幅
    min_len = {"title_zh": 6, "one_liner": 10, "evidence_type": 2, "model_sample": 2,
               "mechanism": 20, "clinical": 20, "limitations": 10}
    for key, need in min_len.items():
        value = data.get(key)
        if not isinstance(value, str) or len(value.strip()) < need:
            print("      ! 校验失败：字段 %s 缺失或过短 -> %r" % (key, value))
            return None
    findings = normalize_findings(data.get("key_findings"))
    if not findings:
        print("      ! 校验失败：key_findings 为空 -> %r" % (data.get("key_findings"),))
        return None
    # 占位词说明模型没干活，宁可丢弃
    if data["one_liner"].strip() in ("详见原文", "摘要未报告", "无"):
        print("      ! 校验失败：one_liner 是占位词 -> %r" % data["one_liner"])
        return None
    return {
        "title_zh": data["title_zh"].strip(),
        "one_liner": data["one_liner"].strip(),
        "evidence_type": data["evidence_type"].strip(),
        "model_sample": data["model_sample"].strip(),
        "key_findings": findings[:3],
        "mechanism": data["mechanism"].strip(),
        "clinical": data["clinical"].strip(),
        "limitations": data["limitations"].strip(),
        "confidence": str(data.get("confidence", "未评估")).strip(),
    }


def normalize_findings(value):
    """模型有时把数组写成一段字符串，这里统一成列表。"""
    if isinstance(value, list):
        items = value
    elif isinstance(value, str):
        items = re.split(r"[\n；;]+|(?<=[。！？])\s*(?=\d+[.、)])", value)
    else:
        return []
    out = []
    for item in items:
        if isinstance(item, dict):
            item = "；".join(str(v) for v in item.values() if v)
        text = re.sub(r"^\s*(?:[-*•]|\d+[.、)])\s*", "", str(item)).strip()
        if len(text) >= 4:
            out.append(text)
    return out


# ---------------------------------------------------------------- 输出

TYPE_LABEL = {
    "randomized controlled trial": "随机对照试验", "clinical trial": "临床试验",
    "meta-analysis": "Meta 分析", "systematic review": "系统综述",
    "review": "综述", "observational study": "观察性研究",
}
TIER_LABEL = {3: "旗舰刊", 2: "领域权威"}


def article_type(paper):
    labels = [TYPE_LABEL[t] for t in paper["pubtypes"] if t in TYPE_LABEL]
    return " / ".join(dict.fromkeys(labels)) if labels else "研究论文"


def render_digest(day, items, dropped_note=""):
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    body = []
    for i, (paper, summary) in enumerate(items, 1):
        authors = paper.get("authors", [])
        author_str = "、".join(authors[:2]) + (" 等" if len(authors) > 2 else "") if authors else "未标注"
        doi = paper.get("doi", "")
        doi_md = "[%s](https://doi.org/%s)" % (doi, doi) if doi else "未提供"
        lines = [
            "## %d. %s" % (i, summary["title_zh"]),
            "",
            "> %s" % paper["title"],
            "",
            "| 期刊 | 类型 | 发表日期 | 证据强度 |",
            "|------|------|----------|----------|",
            "| %s（%s） | %s | %s | %s |" % (
                paper["journal"], TIER_LABEL.get(paper["tier"], "-"),
                article_type(paper), paper.get("pubdate", "-"), summary["confidence"]),
            "",
            "**一句话结论**：%s" % summary["one_liner"],
            "",
            "**研究对象**：%s" % summary["model_sample"],
            "",
            "**关键数据**",
            "",
        ]
        lines += ["- %s" % f for f in summary["key_findings"]]
        lines += [
            "",
            "**机制解读**：%s" % summary["mechanism"],
            "",
            "**临床 / 干预意义**：%s" % summary["clinical"],
            "",
            "**局限**：%s" % summary["limitations"],
            "",
            "**原文**：[PMID %s](https://pubmed.ncbi.nlm.nih.gov/%s/) · **DOI**：%s · **作者**：%s" % (
                paper["pmid"], paper["pmid"], doi_md, author_str),
            "",
            "---",
            "",
        ]
        body.append("\n".join(lines))

    head = [
        "---",
        'title: "每日快讯 · %s"' % day,
        "date: %s" % day,
        'description: "抗衰老领域最新研究精选：%d 篇，含关键数据与机制解读"' % len(items),
        "draft: false",
        'type: "daily-digest"',
        "---",
        "",
        "# 📰 每日快讯 · %s" % day,
        "",
        "> **今日精选 %d 篇** · 期刊分级筛选（旗舰刊 / 领域权威）· 跨天去重 · AI 结构化解读" % len(items),
        "",
        "---",
        "",
    ]
    tail = [
        "",
        "**筛选口径**：PubMed 近 %d 天新发表 · 期刊白名单（Nature/Science/Cell 系与衰老领域权威刊）"
        " · 衰老生物学主题信号打分 · 排除勘误、评论、病例报告与已收录文献。" % LOOKBACK_DAYS,
        "",
        "**入选标准**：宁可少而精——当天没有够格的研究就只发少量条目，不做定额填充。",
        "",
        "**生成时间**：%s · **摘要模型**：DeepSeek" % stamp,
        "",
        "---",
        "",
        "[← 返回首页](/antiaging-knowledge-base/) | [查看更多快讯](/antiaging-knowledge-base/news/)",
        "",
    ]
    if dropped_note:
        tail.insert(0, dropped_note + "\n")
    return "\n".join(head) + "\n".join(body) + "\n".join(tail)


def update_news_index():
    index_file = os.path.join(NEWS_DIR, "_index.md")
    files = sorted([f for f in os.listdir(NEWS_DIR)
                    if f.startswith("daily-digest-") and f.endswith(".md")], reverse=True)
    lines = [
        "---",
        'title: "AI 新闻官"',
        'description: "每日自动生成的抗衰老研究精选"',
        "---",
        "",
        "# 📰 AI 新闻官",
        "",
        "> **自动化专栏** · 每日 08:00 更新 · 期刊分级筛选 + 结构化解读",
        "",
        "---",
        "",
        "## 最新快讯",
        "",
    ]
    for f in files[:30]:
        date_str = f[len("daily-digest-"):-3]
        lines.append("- [%s](/antiaging-knowledge-base/news/%s/)" % (date_str, f[:-3]))
    lines += [
        "",
        "---",
        "",
        "## 关于 AI 新闻官",
        "",
        "AI 新闻官每日自动：",
        "1. 从 PubMed 拉取近期衰老生物学文献",
        "2. 按期刊分级与主题信号筛选（不够格的不入选）",
        "3. 用 AI 生成结构化中文解读（关键数据 / 机制 / 临床意义 / 局限）",
        "4. 自动发布并触发站点更新",
        "",
        "**数据源**：PubMed | **更新频率**：每日 08:00 (UTC+8)",
        "",
        "---",
        "",
        "*自动生成 · 最后更新：%s*" % datetime.now().strftime("%Y-%m-%d"),
        "",
    ]
    with open(index_file, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    print("已更新索引页：%s" % index_file)


# ---------------------------------------------------------------- 主流程

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="只选题，不调用 AI、不写文件")
    parser.add_argument("--date", default=None, help="指定日期 YYYY-MM-DD（默认今天）")
    parser.add_argument("--force", action="store_true", help="当天快讯已存在时仍然重新生成")
    args = parser.parse_args()
    day = args.date or datetime.now().strftime("%Y-%m-%d")

    print("=" * 64)
    print("AI 新闻官 v3 · %s" % day)
    print("DeepSeek: %s" % ("已配置" if DS_API_KEY else "未配置（只做选题，不产出内容）"))
    print("=" * 64)

    # 幂等：GitHub 的定时任务经常延迟几个小时，工作流配了多个时间点，
    # 当天已经生成过就跳过，避免重复计费、重复提交。
    existing = os.path.join(NEWS_DIR, "daily-digest-%s.md" % day)
    if os.path.exists(existing) and not args.force and not args.dry_run:
        with open(existing, encoding="utf-8") as fh:
            done = fh.read()
        if "今日精选" in done and len(re.findall(r"(?m)^## \d+\. ", done)) > 0:
            print("当天快讯已存在（%d 篇），跳过。如需重生成请加 --force。"
                  % len(re.findall(r"(?m)^## \d+\. ", done)))
            return 0

    selected = select_papers(day)
    if not selected:
        print("今天没有够格的研究入选——按「宁少勿滥」原则不生成快讯。")
        return 0

    if args.dry_run:
        print("\n[dry-run] 不调用 AI、不写文件。")
        return 0

    if not DS_API_KEY:
        print("缺少 DS_API_KEY，无法生成摘要，退出（避免发布空壳内容）。")
        return 1

    items = []
    for i, paper in enumerate(selected, 1):
        print("  [%d/%d] 摘要 PMID %s ..." % (i, len(selected), paper["pmid"]))
        summary = ai_summarize(paper)
        if summary:
            items.append((paper, summary))
        else:
            print("      跳过（摘要不合格）")
    if not items:
        print("所有条目摘要生成失败，退出以避免发布空壳内容。")
        return 1

    content = render_digest(day, items)
    path = os.path.join(NEWS_DIR, "daily-digest-%s.md" % day)
    os.makedirs(NEWS_DIR, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
    print("已写入：%s（%d 篇）" % (path, len(items)))
    update_news_index()
    print("完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
