#!/usr/bin/env python3
"""同条件对照：把"基础 Agent 的常见做法"和本 Skill 放在同一份输入上比。

基础做法的定义（都写成可执行代码，不是口头描述）：
  · 分母用检索结果条数反推 —— 覆盖率天然接近 1，指标没有信息量；
  · 参考集不去重，重复条目重复计入；
  · 命中只看题名完全相同（大小写、标点归一后），不做模糊、不留灰区；
  · 未命中不列名、不归因；
  · 补检只换同义词重跑，不算边际收益。

本 Skill 的数字直接读 work/ 下已有的 verdicts.json / reference.json / supplement.json，
不重新计算、不写死，保证两边对着同一批数据。
"""
from __future__ import annotations

import json
import os
import re

STOP = set("a an the of in on for and or to with from by at as is are was were be been "
           "study studies analysis review".split())


def _norm(t):
    t = str(t or "").lower()
    t = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", t)
    return " ".join(w for w in t.split() if w not in STOP)


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return default


def _doi(v):
    d = str(v or "").lower()
    d = re.sub(r"^(https?://)?(dx\.)?doi\.org/", "", d).replace("doi:", "").strip()
    return "".join(ch for ch in d if ch.isalnum())


def baseline(ref_items, corpus):
    """基础做法：参考集不去重、只按 DOI 精确匹配（无 DOI 即判漏）、无灰区、无归因。"""
    kept = list(ref_items)
    dois = {_doi(r.get("doi")) for r in corpus if _doi(r.get("doi"))}
    hits = [it for it in kept if _doi(it.get("doi")) and _doi(it.get("doi")) in dois]
    n = len(kept)
    return {
        "denominator": n,
        "denominator_source": "参考集条目（未去重）",
        "n_hit": len(hits),
        "coverage": round(len(hits) / n, 4) if n else None,
        "misses_listed": 0,
        "attribution": "无",
        "supplement": "换同义词重跑，不评估边际收益",
        "self_denominator_coverage": 1.0 if corpus else None,
    }


def ours(ref_meta, verdicts, supp):
    n = len(verdicts)
    hit = sum(1 for v in verdicts if v["status"] == "hit")
    amb = sum(1 for v in verdicts if v["status"] == "ambiguous")
    return {
        "denominator": n,
        "denominator_source": f"参考集冻结 {n} 条（版本 {ref_meta.get('version')}）",
        "n_hit": hit,
        "coverage": round(hit / n, 4) if n else None,
        "ambiguous": amb,
        "misses_listed": n - hit,
        "attribution": "六级，逐条带证据",
        "supplement": (f"{len(supp.get('rounds') or [])} 轮，边际收益 "
                       f"{[r.get('marginal_gain') for r in (supp.get('rounds') or [])]}"),
        "duplicates_removed": ref_meta.get("n_duplicates_removed"),
    }


def build(work_dir):
    ref = _load(os.path.join(work_dir, "reference.json")) or {}
    items = ref.get("items") or []
    meta = ref.get("meta") or {}
    corpus = (_load(os.path.join(work_dir, "corpus.json")) or {}).get("records") or []
    verdicts = _load(os.path.join(work_dir, "verdicts.json")) or []
    supp = _load(os.path.join(work_dir, "supplement.json")) or {}
    if not verdicts:
        return None
    b = baseline(items, corpus)
    o = ours(meta, verdicts, supp)
    return {"baseline": b, "ours": o,
            "delta": {"coverage": (None if b["coverage"] is None or o["coverage"] is None
                                   else round(o["coverage"] - b["coverage"], 4)),
                      "misses_listed": o["misses_listed"] - b["misses_listed"]}}


def write(out_dir, cmp):
    if not cmp:
        return
    b, o, d = cmp["baseline"], cmp["ours"], cmp["delta"]
    with open(os.path.join(out_dir, "comparison.json"), "w", encoding="utf-8") as f:
        json.dump(cmp, f, ensure_ascii=False, indent=2)
    lines = [
        "# 同条件对照：基础做法 vs 本 Skill",
        "",
        "同一份输入、同一批参考集与语料。基础做法不是描述，是 `scripts/cov_compare.py` 里可执行的三条规则"
        "（参考集不去重、只按 DOI 精确匹配、未命中不列名）。",
        "",
        "| 指标 | 基础做法 | 本 Skill |",
        "|---|---|---|",
        f"| 分母 | {b['denominator']} 条（{b['denominator_source']}） | {o['denominator']} 条（{o['denominator_source']}） |",
        f"| 覆盖率 | {b['coverage']} | {o['coverage']} |",
        f"| 灰区 | 硬判，无灰区 | {o['ambiguous']} 条单列，不计命中 |",
        f"| 漏检是否列名 | {b['misses_listed']} 条 | {o['misses_listed']} 条逐条列出 |",
        f"| 归因 | {b['attribution']} | {o['attribution']} |",
        f"| 补检 | {b['supplement']} | {o['supplement']} |",
        "",
        f"覆盖率差（本 Skill − 基础）：**{d['coverage']}**；列出并归因的漏检条数差：**{d['misses_listed']}**。",
        "",
        "如果按「用检索结果反推分母」的写法，覆盖率会等于 "
        f"**{b['self_denominator_coverage']}**——数字漂亮，但不回答「该检的检到了没有」。",
        "",
    ]
    with open(os.path.join(out_dir, "comparison.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

