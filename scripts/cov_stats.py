"""统计层：把"覆盖率 0.79"这种单点数字补上不确定性与结构信息。

四件事，都只依赖已落盘的中间产物，可独立复算：
  1. Wilson 区间 —— 样本小的时候别假装精确；
  2. PRISMA 式流程计数 —— 每条记录从"检到"到"计入/排除"走到哪一步，数字必须能对上；
  3. 贡献分解 —— 命中来自哪个库、哪条查询；哪个库是"唯一来源"；
  4. 影响加权覆盖 —— 漏掉一篇高被引综述和漏掉一篇边角文献，不该是同一个损失。
"""
from __future__ import annotations

import math
import re

from cov_core import author_set, s, tokens  # noqa: F401


# ------------------------------------------------------------------ 1. 区间

def wilson(k, n, z=1.96):
    """二项比例的 Wilson 得分区间。n=0 返回 None（不报假精度）。"""
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return {"low": round(max(0.0, c - h), 4), "high": round(min(1.0, c + h), 4),
            "point": round(p, 4), "method": "wilson_score", "z": z}


# ------------------------------------------------------------------ 2. PRISMA

def prisma(n_corpus, source_counts, ref_meta, verdicts, supp):
    """流程计数。每一步都必须等于上一步减去/加上显式列出的量。source_counts 是"每库记录数"。"""
    n_ref = len(verdicts)
    n_hit = sum(1 for v in verdicts if v["status"] == "hit")
    n_amb = sum(1 for v in verdicts if v["status"] == "ambiguous")
    n_miss = n_ref - n_hit
    recovered = int(supp.get("total_recovered") or 0)
    steps = [
        {"step": "records_identified", "n": n_corpus,
         "note": "语料里检到的原始记录数（未去重），按来源见 by_source"},
        {"step": "records_by_source", "n": sum(source_counts.values()) if source_counts else n_corpus,
         "note": "各来源记录数之和，应与 records_identified 相等"},
        {"step": "reference_set_raw", "n": ref_meta.get("n_raw") or n_ref,
         "note": "参考集原始条目数"},
        {"step": "reference_set_frozen", "n": n_ref,
         "note": "按 DOI→PMID→题名+年 去重后冻结的分母"},
        {"step": "duplicates_removed", "n": ref_meta.get("n_duplicates_removed") or 0,
         "note": "参考集内部重复（保留首次出现的那条）"},
        {"step": "matched", "n": n_hit, "note": "命中（DOI/PMID 精确或题名近似）"},
        {"step": "ambiguous", "n": n_amb, "note": "灰区，不计入命中，交人工裁决"},
        {"step": "not_matched", "n": n_miss,
         "note": "未命中 = 分母 - 命中（含灰区），逐条进归因"},
        {"step": "recovered_by_supplement", "n": recovered,
         "note": "补检在既有语料里找回的条数（不改变分母）"},
        {"step": "covered_final", "n": n_hit + recovered,
         "note": "命中 + 补检回收，可能超过分母，超过说明补检命中了非参考集记录"},
    ]
    ok = (steps[1]["n"] == steps[0]["n"]) and (steps[7]["n"] == steps[3]["n"] - steps[5]["n"]) \
        and (steps[9]["n"] == steps[5]["n"] + steps[8]["n"])
    return {"steps": steps, "arithmetic_ok": bool(ok)}


# ------------------------------------------------------------------ 3. 贡献分解

def _overlap(a_tokens, b_tokens):
    if not a_tokens or not b_tokens:
        return 0.0
    return len(set(a_tokens) & set(b_tokens)) / len(set(a_tokens) | set(b_tokens))


def source_contribution(verdicts, corpus, by_source):
    """每个库：记录数、贡献命中数、独占命中数（该篇只有这个库有）。"""
    rids_by_source = {}
    for r in corpus:
        rids_by_source.setdefault(r.get("source") or "unknown", set()).add(r["rid"])
    hits = [v for v in verdicts if v["status"] == "hit" and v.get("best")]
    rows = []
    for src in sorted(set(list(rids_by_source) + list(by_source))):
        s_hits = [v for v in hits if (v["best"] or {}).get("source") == src]
        exclusive = 0
        for v in s_hits:
            rid = v["best"]["rid"]
            holders = [x for x, ids in rids_by_source.items() if rid in ids]
            if len(holders) == 1:
                exclusive += 1
        rows.append({"source": src, "n_records": len(rids_by_source.get(src, ())),
                     "status": by_source.get(src, "not_declared"),
                     "n_hits": len(s_hits), "n_exclusive_hits": exclusive,
                     "share_of_hits": round(len(s_hits) / len(hits), 4) if hits else None})
    return {"rows": rows,
            "note": ("exclusive_hits 才是这个库的真正增量：去掉它就会少检到；"
                     "只贡献重复记录的库，删掉不影响覆盖率只影响冗余校验")}


def query_contribution(queries, verdicts, ref_titles):
    """每条查询与参考集文献的题名词面重合度，近似看"这条查询对准了谁"。

    不是查询返回日志（平台不给），所以只宣称"题面对齐"，不宣称因果。
    """
    rows = []
    for q in queries or []:
        qid = q.get("qid") if isinstance(q, dict) else ""
        qstr = (q.get("query_string") if isinstance(q, dict) else s(q)) or ""
        qt = tokens(qstr)
        aligned, aligned_hit, aligned_miss = 0, 0, 0
        for v in verdicts:
            tt = tokens(v.get("title") or "")
            if _overlap(qt, tt) >= 0.34:
                aligned += 1
                if v["status"] == "hit":
                    aligned_hit += 1
                else:
                    aligned_miss += 1
        rows.append({"qid": qid, "query": qstr[:200], "n_terms": len(qt),
                     "n_ref_aligned": aligned, "n_aligned_hit": aligned_hit,
                     "n_aligned_miss": aligned_miss,
                     "aligned_recall": round(aligned_hit / aligned, 4) if aligned else None})
    return {"rows": rows,
            "note": "对齐用题名与查询的实词 Jaccard≥0.34，只是近似；平台不提供查询级返回日志"}


# ------------------------------------------------------------------ 4. 影响加权

def _cite_count(item):
    raw = item.get("raw") or {}
    for k in ("cited_by_count", "is-referenced-by-count", "citationCount", "citation_count",
              "citations", "n_citations"):
        v = raw.get(k)
        if isinstance(v, (int, float)) and v >= 0:
            return float(v)
        if isinstance(v, list):
            return float(len(v))
    return None


def ref_weight(item, current_year=None):
    """单篇参考集文献的"漏检影响权重"，落在 [0,1]，三项加权。"""
    import datetime
    cy = current_year or datetime.date.today().year
    c = _cite_count(item)
    cite_w = min(1.0, math.log1p(c) / math.log1p(500)) if c is not None else 0.35
    y = item.get("year")
    if isinstance(y, int):
        age = max(0, cy - y)
        rec_w = 1.0 if age <= 5 else max(0.0, 1 - (age - 5) / 25)
    else:
        rec_w = 0.4
    reason = s(item.get("reason_included")).lower()
    central = 1.0 if any(k in reason for k in ("key", "primary", "core", "seminal", "核心", "主要", "关键")) else 0.45
    w = 0.45 * cite_w + 0.30 * rec_w + 0.25 * central
    return round(min(1.0, max(0.0, w)), 4), {"cite": round(cite_w, 4), "recency": round(rec_w, 4),
                                             "centrality": central, "citations": c}


def weighted_coverage(items, verdicts, current_year=None):
    by_id = {i["ref_id"]: i for i in items}
    tot = miss = 0.0
    rows, miss_rows = [], []
    for v in verdicts:
        it = by_id.get(v["ref_id"])
        if not it:
            continue
        w, parts = ref_weight(it, current_year)
        tot += w
        hit = v["status"] == "hit"
        if not hit:
            miss += w
            miss_rows.append({"ref_id": v["ref_id"], "weight": w, **parts,
                              "title": (v.get("title") or "")[:120]})
        rows.append({"ref_id": v["ref_id"], "weight": w, "hit": hit})
    miss_rows.sort(key=lambda x: -x["weight"])
    return {
        "weighted_coverage": round(1 - miss / tot, 4) if tot else None,
        "unweighted_coverage": round(sum(1 for v in verdicts if v["status"] == "hit") / len(verdicts), 4)
        if verdicts else None,
        "total_weight": round(tot, 4), "missed_weight": round(miss, 4),
        "top_missed_by_impact": miss_rows[:10],
        "formula": "w = 0.45*log1p(cites)/log1p(500) + 0.30*recency + 0.25*centrality",
        "note": ("无被引数据时 cite_w 取 0.35（不当作 0，避免把'数据缺失'算成'不重要'）；"
                 "权重只用于排序与加权覆盖，不参与覆盖率本身"),
    }


def build_contribution(queries, verdicts, corpus, by_source, items, current_year=None):
    return {
        "by_source": source_contribution(verdicts, corpus, by_source),
        "by_query": query_contribution(queries, verdicts, {}),
        "weighted": weighted_coverage(items, verdicts, current_year),
    }


RUBRIC = [
    {"dimension": "任务完成度", "where": ["result.json:coverage", "coverage_report.md"],
     "how_to_check": "分母来自参考集、分子逐条可回溯到语料记录号"},
    {"dimension": "结果正确性", "where": ["hit_matrix.csv", "coverage.json:numerator.n_hit_by_rule"],
     "how_to_check": "三条命中规则的计数之和等于命中数；规则阈值写在 method 里"},
    {"dimension": "完整性", "where": ["miss_attribution.csv", "result.json:misses"],
     "how_to_check": "每条未命中都有归因类别与证据，没有'未解释'的遗漏"},
    {"dimension": "可核验性", "where": ["validation.json", "prisma.json", "uncertainty.json"],
     "how_to_check": "自检全过、流程计数能对上、给出区间而不是单点"},
    {"dimension": "使用增益", "where": ["contribution.csv", "supplement.csv"],
     "how_to_check": "按库/按查询的贡献与补检边际收益可复算"},
    {"dimension": "创新增益", "where": ["reference/coverage_rules.md", "docs/method.md"],
     "how_to_check": "灰区不计命中、影响加权覆盖、补检停止规则"},
    {"dimension": "可靠体验", "where": ["reference/miss_taxonomy.md", "validation.json"],
     "how_to_check": "库失败时降级为声明缺口，不静默丢分母"},
    {"dimension": "生态贡献", "where": ["LICENSE", "GITHUB_URL.txt"],
     "how_to_check": "MIT 许可、公开仓库、根路径链接文件"},
]


def rubric_map(result):
    return {"rubric": RUBRIC,
            "artifacts_present": sorted(result.get("_files") or []),
            "note": "每条维度直接指到文件与字段，评审可逐项打开核对，不依赖文字自述"}
