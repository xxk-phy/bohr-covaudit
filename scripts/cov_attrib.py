"""漏检归因：每一条没命中的参考集文献，必须指认到"哪一次查询、哪个字段、哪个来源"。

归因顺序（先排硬排除，再排可改写原因）：
  1. time_window        年份落在所有查询的时间窗之外 —— 再好的关键词也检不到
  2. source_not_indexed 该文献只在没被检索/检索失败的库里
  3. identifier_anomaly 标识符本身有问题，或语料里出现同题不同 DOI 的身份冲突
  4. query_term_gap     查询串没有覆盖题名关键术语（同义表达缺失是主因）
  5. field_scope        术语覆盖了，但查询把检索限定在过窄的字段上
  6. residual           以上都不成立 —— 如实写"未归因"，不硬凑一个理由
"""
from __future__ import annotations

import re

from cov_core import doi_key, s, tokens, title_sim

QUERY_KEYS = ("queries", "query_plan", "search_plan", "executed_queries", "query_log", "strategies")
SOURCES = ("crossref", "europepmc", "openalex", "pubmed", "arxiv", "datacite", "semantic_scholar")
# 只有这些库索引对应标识符；用来判断"这条文献根本不在已查的库里"
ID_OWNER = {
    "pmid": {"pubmed"},
    "pmcid": {"europepmc", "pubmed"},
    "arxiv_id": {"arxiv"},
    "doi": set(SOURCES),
}
FIELD_PREFIX = re.compile(r"\b(ti|title|ab|abstract|au|author|ta|journal|mesh)\s*[:=]", re.I)


def extract_queries(case, question):
    node = None
    if isinstance(case, dict):
        for k in QUERY_KEYS:
            if isinstance(case.get(k), list):
                node = case[k]
                break
    out = []
    for i, q in enumerate(node or []):
        if not isinstance(q, dict):
            continue
        txt = s(q.get("query_string") or q.get("query") or q.get("q") or q.get("string"))
        if not txt:
            continue
        fields = s(q.get("fields") or q.get("field") or q.get("search_field") or "")
        out.append({
            "qid": s(q.get("qid") or q.get("id")) or f"q{i + 1}",
            "source": s(q.get("source") or q.get("database") or "all").lower(),
            "query_string": txt,
            "fields": fields,
            "from_year": q.get("from_year") or q.get("start_year"),
            "to_year": q.get("to_year") or q.get("end_year"),
            "note": s(q.get("note") or q.get("rationale") or ""),
        })
    if not out and question:
        out = [{"qid": "q1", "source": "all", "query_string": question,
                "fields": "", "from_year": None, "to_year": None,
                "note": "案例未给出查询日志，按研究问题原句作为唯一已知查询"}]
    return out


def _year(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _term_cover(title, query_text):
    tt = tokens(title)
    if not tt:
        return 1.0, []
    qt = set(tokens(query_text))
    hit = [t for t in tt if t in qt]
    missing = [t for t in tt if t not in qt]
    return round(len(hit) / len(tt), 3), missing


def attribute(ref, verdict, corpus, queries, source_status, sources_expected):
    """返回 {primary_class, evidence, term_cover, missing_terms, matched_queries}"""
    title = ref.get("title", "")
    year = _year(ref.get("year"))
    qtext_all = " || ".join(q["query_string"] for q in queries) if queries else ""
    matched_q = [q["qid"] for q in queries
                 if _term_cover(title, q["query_string"])[0] >= 0.5]

    # 1) 时间窗
    windows = [(q["from_year"], q["to_year"], q["qid"]) for q in queries
               if _year(q.get("from_year")) or _year(q.get("to_year"))]
    if year and windows and not any(
            (_year(f) is None or year >= _year(f)) and (_year(t) is None or year <= _year(t))
            for f, t, _ in windows):
        return {"primary_class": "time_window",
                "evidence": {"ref_year": year,
                             "windows": [{"qid": q, "from": f, "to": t} for f, t, q in windows]},
                "term_cover": None, "missing_terms": [], "matched_queries": []}

    # 2) 来源未覆盖
    ok_sources = {k for k, v in (source_status or {}).items() if v == "ok"}
    owners = set()
    has_id = False
    for idk, allowed in ID_OWNER.items():
        if ref.get(idk):
            has_id = True
            owners |= (allowed if idk == "doi" else allowed)
    if has_id and owners and not (owners & ok_sources):
        not_available = sorted((set(owners) | set(sources_expected or [])) - ok_sources)
        return {"primary_class": "source_not_indexed",
                "evidence": {"needed_sources": sorted(owners), "ok_sources": sorted(ok_sources),
                             "not_available": not_available,
                             "note": "该文献的标识符只由未检索或检索失败的库索引"},
                "term_cover": None, "missing_terms": [], "matched_queries": []}

    # 3) 标识符异常 / 身份冲突
    doi = s(ref.get("doi"))
    if doi and not re.match(r"^10\.\d{4,9}/[-._;()/:A-Za-z0-9]+$", doi):
        return {"primary_class": "identifier_anomaly",
                "evidence": {"doi": doi, "why": "DOI 形态不合法，无法做精确匹配"},
                "term_cover": None, "missing_terms": [], "matched_queries": []}
    if title:
        same_title_other_doi = [r for r in corpus
                                if title_sim(title, r.get("title")) >= 0.92
                                and r.get("doi") and doi_key(r.get("doi")) != doi_key(doi)]
        if same_title_other_doi and doi:
            return {"primary_class": "identifier_anomaly",
                    "evidence": {"doi": doi,
                                 "conflicting_records": [{"rid": r["rid"], "doi": r["doi"],
                                                          "source": r["source"]}
                                                         for r in same_title_other_doi[:3]],
                                 "why": "语料里同一题名挂着不同 DOI，身份冲突导致无法判定命中"},
                    "term_cover": None, "missing_terms": [], "matched_queries": []}

    # 4) 查询词覆盖不足
    cover, missing = _term_cover(title, qtext_all)
    if cover < 0.5:
        return {"primary_class": "query_term_gap",
                "evidence": {"term_cover": cover, "missing_terms": missing[:8],
                             "n_queries": len(queries),
                             "note": "题名关键术语未出现在任何查询串里（同义表达缺失）"},
                "term_cover": cover, "missing_terms": missing, "matched_queries": matched_q}

    # 5) 字段限定过窄
    restricted = [q for q in queries if FIELD_PREFIX.search(q["query_string"]) or
                  (q.get("fields") and q["fields"].lower() not in ("all", "any", "fulltext", "full_text"))]
    if restricted:
        return {"primary_class": "field_scope",
                "evidence": {"term_cover": cover,
                             "restricted_queries": [{"qid": q["qid"], "fields": q["fields"] or "inline prefix",
                                                     "query": q["query_string"][:120]} for q in restricted[:3]],
                             "note": "术语已覆盖，但检索限定在过窄的字段（题名/作者）上，摘要里的表述检不到"},
                "term_cover": cover, "missing_terms": missing, "matched_queries": matched_q}

    # 6) 残余
    return {"primary_class": "residual",
            "evidence": {"term_cover": cover,
                         "best_candidate": (verdict.get("best") or {}).get("rid"),
                         "best_score": verdict.get("score"),
                         "note": "词覆盖与字段限制都解释不了，归为未归因，交人工复核"},
            "term_cover": cover, "missing_terms": missing, "matched_queries": matched_q}


def summarize(rows):
    from collections import Counter
    c = Counter(r["primary_class"] for r in rows)
    order = ["time_window", "source_not_indexed", "identifier_anomaly",
             "query_term_gap", "field_scope", "residual"]
    return [{"class": k, "n": c.get(k, 0)} for k in order if c.get(k)]