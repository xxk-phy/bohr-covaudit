"""参考集冻结与命中判定：覆盖率的分子分母都必须来自可核对的对象。

设计原则
  · 分母只来自参考集（参考集里冻结的每一条），绝不用"检索结果条数"反推分母；
  · 参考集冻结后写 version 哈希，后续所有数字都对着这个版本；
  · 命中判定三档：identifier 精确 / 标题×年×作者近似 / 灰区(ambiguous)，灰区不计入命中，
    单独列出让人裁，避免"用结果定义分母"。
"""
from __future__ import annotations

import hashlib
import os
import re
from difflib import SequenceMatcher

REF_KEYS = ("reference_set", "known_set", "gold_set", "reference_items",
            "included_studies", "included", "references", "refset")
CORPUS_HINT = ("source_responses", "responses", "fixtures", "records", "documents",
               "search_results", "results_by_source", "corpus", "retrieved", "hits")
SOURCES = ("crossref", "europepmc", "openalex", "pubmed", "arxiv", "datacite", "semantic_scholar")

DOI_RE = re.compile(r"^10\.\d{4,9}/[-._;()/:a-z0-9]+$", re.I)
STOP = set("""a an the of in on for and or to with from by at as is are was were be been
study studies analysis review systematic meta effect effects role using via under over
between among into during through about against without within across""".split())


# ------------------------------------------------------------------ 基础清洗

def s(v):
    return "" if v is None else str(v).strip()


def norm_doi(v):
    d = s(v).lower()
    d = re.sub(r"^(https?://)?(dx\.)?doi\.org/", "", d)
    d = d.replace("doi:", "").strip()
    return d


def doi_key(v):
    return "".join(ch for ch in norm_doi(v) if ch.isalnum())


def parse_year(v):
    if v is None:
        return None
    if isinstance(v, int):
        return v if 1000 < v < 3000 else None
    if isinstance(v, dict):
        for k in ("year", "date-parts", "value"):
            if k in v:
                y = parse_year(v[k])
                if y:
                    return y
        return None
    if isinstance(v, list):
        for x in v:
            y = parse_year(x)
            if y:
                return y
        return None
    m = re.search(r"(19|20)\d{2}", s(v))
    return int(m.group(0)) if m else None


def tokens(t):
    t = s(t).lower()
    t = re.sub(r"[^a-z0-9\u4e00-\u9fff ]+", " ", t)
    return [w for w in t.split() if len(w) > 2 and w not in STOP]


def title_sim(a, b):
    ta, tb = s(a).lower().strip(), s(b).lower().strip()
    if not ta or not tb:
        return 0.0
    seq = SequenceMatcher(None, ta, tb).ratio()
    sa, sb = set(tokens(ta)), set(tokens(tb))
    jac = len(sa & sb) / len(sa | sb) if (sa | sb) else 0.0
    sim = 0.55 * seq + 0.45 * jac
    if min(len(sa), len(sb)) <= 4:
        sim *= 0.97
    return round(sim, 4)


def author_set(a):
    out = set()
    if isinstance(a, str):
        for part in re.split(r"[;,]", a):
            p = s(part).lower()
            if p:
                out.add(re.sub(r"[^a-z\u4e00-\u9fff]", "", p))
    elif isinstance(a, (list, tuple)):
        for x in a:
            if isinstance(x, dict):
                nm = x.get("family") or x.get("name") or x.get("display_name") or x.get("literal") or ""
                fam = s(x.get("family")) or s(nm)
                out.add(re.sub(r"[^a-z\u4e00-\u9fff]", "", fam.lower()))
            else:
                out.add(re.sub(r"[^a-z\u4e00-\u9fff]", "", s(x).lower()))
    return {x for x in out if x}


# ------------------------------------------------------------------ 参考集冻结

def _find_first(node, keys, depth=0):
    if depth > 4 or not isinstance(node, (dict, list)):
        return None
    if isinstance(node, dict):
        for k, v in node.items():
            if str(k).lower() in keys:
                return v
        for v in node.values():
            r = _find_first(v, keys, depth + 1)
            if r is not None:
                return r
    else:
        for v in node:
            r = _find_first(v, keys, depth + 1)
            if r is not None:
                return r
    return None


def normalize_ref_item(raw, idx):
    if not isinstance(raw, dict):
        raw = {"title": s(raw)}
    doi = s(raw.get("doi") or raw.get("DOI"))
    pmid = s(raw.get("pmid") or raw.get("PMID"))
    pmcid = s(raw.get("pmcid") or raw.get("PMCID"))
    arxiv = s(raw.get("arxiv_id") or raw.get("arxiv"))
    title = raw.get("title")
    if isinstance(title, list):
        title = s(title[0]) if title else ""
    title = s(title) or s(raw.get("display_name")) or s(raw.get("name"))
    year = parse_year(raw.get("year") or raw.get("issued") or raw.get("publication_year")
                      or raw.get("pub_year"))
    authors = raw.get("authors") or raw.get("author") or raw.get("authorships") or []
    if isinstance(authors, list) and authors and isinstance(authors[0], dict) and "author" in authors[0]:
        authors = [a.get("author") or a for a in authors]
    return {
        "ref_id": s(raw.get("ref_id") or raw.get("id")) or f"R{idx + 1:03d}",
        "doi": doi, "pmid": pmid, "pmcid": pmcid, "arxiv_id": arxiv,
        "title": title, "year": year, "authors": authors,
        "reason_included": s(raw.get("reason_included") or raw.get("reason") or ""),
        "status_declared": s(raw.get("status") or raw.get("note") or ""),
        "raw": raw,
    }


def freeze_reference(case):
    """返回 (items, meta)。items 去重后按 ref_id 排序，meta 带版本哈希。"""
    raw = _find_first(case, REF_KEYS)
    if raw is None:
        raw = []
    if isinstance(raw, dict):
        for k in ("items", "records", "entries", "list"):
            if isinstance(raw.get(k), list):
                raw = raw[k]
                break
        else:
            raw = [raw]
    items, seen = [], {}
    for i, r in enumerate(raw if isinstance(raw, list) else []):
        it = normalize_ref_item(r, i)
        key = ""
        if it["doi"]:
            key = "doi:" + doi_key(it["doi"])
        elif it["pmid"]:
            key = "pmid:" + re.sub(r"\D", "", it["pmid"])
        elif it["title"]:
            key = "ttl:" + " ".join(tokens(it["title"]))[:120] + "|" + s(it["year"])
        if key and key in seen:
            seen[key]["duplicates"].append(it["ref_id"])
            continue
        it["duplicates"] = []
        seen[key] = it
        items.append(it)
    items.sort(key=lambda x: x["ref_id"])
    payload = "|".join(f"{i['ref_id']}:{doi_key(i['doi'])}:{i['title'][:80]}:{i['year']}" for i in items)
    meta = {
        "n_raw": len(raw) if isinstance(raw, list) else 0,
        "n_frozen": len(items),
        "n_duplicates_removed": sum(len(i["duplicates"]) for i in items),
        "version": hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12] if items else "empty",
        "declared_unavailable": [i["ref_id"] for i in items if "撤稿" in i["status_declared"]
                                 or "retract" in i["status_declared"].lower()
                                 or "unavailable" in i["status_declared"].lower()],
    }
    return items, meta


# ------------------------------------------------------------------ 语料

def _maybe_load(path, base_dir=None):
    if not isinstance(path, str) or not path.strip():
        return None
    cands = [path]
    if not os.path.isabs(path):
        if base_dir:
            cands.append(os.path.join(base_dir, path))
        cands.append(os.path.join(os.getcwd(), path))
        cands.append(os.path.join("/input", path))
    for c in cands:
        if os.path.isfile(c):
            try:
                import json
                with open(c, "r", encoding="utf-8", errors="replace") as f:
                    return json.load(f)
            except Exception:  # noqa: BLE001
                return None
    return None


def _records_from(node, source, out, depth=0):
    if depth > 6 or node is None:
        return
    if isinstance(node, dict):
        # 参考集子树不是"检索语料"，扫进去会把参考集自己变成自己的命中
        if any(str(k).lower() in REF_KEYS for k in node.keys()):
            return
        keys = {str(k).lower() for k in node.keys()}
        if keys & {"title", "doi", "pmid", "pmcid", "display_name"} and (
                keys & {"title", "display_name"} or keys & {"doi", "pmid", "pmcid"}):
            out.append(to_record(node, source))
            return
        for k, v in node.items():
            _records_from(v, source, out, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _records_from(v, source, out, depth + 1)


def to_record(raw, source):
    doi = s(raw.get("doi") or raw.get("DOI"))
    pmid = s(raw.get("pmid") or raw.get("PMID"))
    pmcid = s(raw.get("pmcid"))
    title = raw.get("title") or raw.get("display_name") or raw.get("name")
    if isinstance(title, list):
        title = s(title[0]) if title else ""
    year = parse_year(raw.get("year") or raw.get("issued") or raw.get("publication_year")
                      or raw.get("published") or raw.get("created"))
    authors = raw.get("authors") or raw.get("author") or raw.get("authorships") or []
    if isinstance(authors, list) and authors and isinstance(authors[0], dict) and "author" in authors[0]:
        authors = [a.get("author") or a for a in authors]
    abstract = s(raw.get("abstract") or raw.get("summary") or raw.get("abstractText"))
    return {"source": source, "doi": doi, "pmid": pmid, "pmcid": pmcid,
            "title": s(title), "year": year, "authors": authors,
            "abstract": abstract[:2000], "raw": raw}


def load_corpus(case, base_dir=None):
    """返回 (records, source_status)。records 带 rid 与 source；source_status 记录每个库的可用性。"""
    records, status = [], {}
    node = None
    for k in CORPUS_HINT:
        if isinstance(case, dict) and k in case:
            node = case[k]
            break
    if node is None:
        node = case

    def walk(n, depth=0, cur_source=None):
        if depth > 4 or n is None:
            return
        if isinstance(n, dict):
            for k, v in n.items():
                lk = str(k).lower()
                if lk in SOURCES:
                    if isinstance(v, str):
                        loaded = _maybe_load(v, base_dir)
                        if loaded is not None:
                            tmp = []
                            _records_from(loaded, lk, tmp)
                            if tmp:
                                records.extend(tmp)
                                status[lk] = "ok"
                            else:
                                status.setdefault(lk, "empty")
                        else:
                            status.setdefault(lk, "unavailable")
                    elif isinstance(v, (dict, list)):
                        tmp = []
                        _records_from(v, lk, tmp)
                        if tmp:
                            records.extend(tmp)
                            status[lk] = "ok"
                        else:
                            status.setdefault(lk, "empty")
                elif lk in CORPUS_HINT:
                    walk(v, depth + 1, cur_source)
                elif lk in REF_KEYS:
                    continue
                elif isinstance(v, (dict, list)) and depth < 3:
                    walk(v, depth + 1, cur_source)
        elif isinstance(n, list):
            for v in n:
                walk(v, depth + 1, cur_source)
        else:
            return

    # 先按来源键走一遍（能拿到 source 名），再对兜底路径做松散扫描
    srcs = [s_ for s_ in SOURCES if isinstance(case, dict) and s_ in case]
    for s_ in srcs:
        walk({s_: case[s_]}, 0)
    if not records:
        for k in CORPUS_HINT:
            if isinstance(case, dict) and k in case:
                walk({k: case[k]}, 0)
    if not records:
        _records_from(case, "case_input", records)

    for i, r in enumerate(records):
        r["rid"] = f"rec-{i + 1:04d}"
    return records, status


# ------------------------------------------------------------------ 命中判定

AUTO_T = 0.92
ARB_T = 0.82


def match_one(ref, corpus):
    """返回 {status: hit|ambiguous|miss, best, score, rule, candidates}"""
    if ref.get("doi"):
        k = doi_key(ref["doi"])
        hits = [r for r in corpus if r.get("doi") and doi_key(r["doi"]) == k]
        if hits:
            return {"status": "hit", "best": hits[0], "score": 1.0,
                    "rule": "doi_exact", "candidates": [h["rid"] for h in hits]}
    for idk in ("pmid", "pmcid"):
        if ref.get(idk):
            v = re.sub(r"\D", "", s(ref[idk]))
            if v:
                hits = [r for r in corpus if r.get(idk) and re.sub(r"\D", "", s(r[idk])) == v]
                if hits:
                    return {"status": "hit", "best": hits[0], "score": 1.0,
                            "rule": f"{idk}_exact", "candidates": [h["rid"] for h in hits]}
    ra = author_set(ref.get("authors"))
    best, bscore = None, 0.0
    for r in corpus:
        sim = title_sim(ref.get("title"), r.get("title"))
        if sim <= 0:
            continue
        dy = None
        if ref.get("year") and r.get("year"):
            dy = abs(int(ref["year"]) - int(r["year"]))
        ca = author_set(r.get("authors"))
        overlap = len(ra & ca) / len(ra) if ra and ca else 0.0
        if sim > bscore:
            best, bscore = r, sim
        ok = sim >= AUTO_T and (dy is None or dy <= 1) and (not ra or not ca or overlap >= 0.34)
        if ok:
            return {"status": "hit", "best": r, "score": sim,
                    "rule": "title_fuzzy", "candidates": [r["rid"]]}
    if best is not None and bscore >= ARB_T:
        return {"status": "ambiguous", "best": best, "score": bscore,
                "rule": "title_gray_zone", "candidates": [best["rid"]]}
    return {"status": "miss", "best": best, "score": bscore, "rule": "no_match",
            "candidates": []}


def judge_all(refs, corpus):
    out = []
    for r in refs:
        m = match_one(r, corpus)
        out.append({"ref_id": r["ref_id"], "title": r["title"], "year": r["year"],
                    "doi": r["doi"], **m})
    return out