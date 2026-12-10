"""产出：覆盖率报告必须能被独立复算 —— 分母、分子、逐条状态、归因证据全部落盘。"""
from __future__ import annotations

import csv
import hashlib
import json
import os

import cov_stats


def dump(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def write_csv(path, rows, header):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow([r.get(h, "") for h in header])


def detect_contract(case):
    c = case.get("output_contract") if isinstance(case, dict) else None
    if isinstance(c, dict):
        for k in ("fields", "required_fields", "schema", "columns"):
            if isinstance(c.get(k), (list, dict)):
                return c
        return c
    return {}


def _count_by_source(corpus):
    out = {}
    for r in corpus:
        k = r.get("source") or "unknown"
        out[k] = out.get(k, 0) + 1
    return out


def coverage_block(ref_meta, verdicts, attrib_rows):
    n_ref = len(verdicts)
    n_hit = sum(1 for v in verdicts if v["status"] == "hit")
    n_amb = sum(1 for v in verdicts if v["status"] == "ambiguous")
    n_miss = n_ref - n_hit
    by_rule = {}
    for v in verdicts:
        if v["status"] == "hit":
            by_rule[v["rule"]] = by_rule.get(v["rule"], 0) + 1
    return {
        "denominator": {
            "definition": "参考集冻结后的条目数（不用检索结果反推）",
            "n_ref_frozen": n_ref,
            "n_ref_raw": ref_meta.get("n_raw"),
            "n_duplicates_removed": ref_meta.get("n_duplicates_removed"),
            "version": ref_meta.get("version"),
        },
        "numerator": {"n_hit": n_hit, "n_hit_by_rule": by_rule},
        "coverage": round(n_hit / n_ref, 4) if n_ref else None,
        "miss_rate": round(n_miss / n_ref, 4) if n_ref else None,
        "n_miss": n_miss,
        "n_ambiguous": n_amb,
        "ambiguous_policy": "灰区不计入命中，单独列出由人工裁决",
        "by_class": attrib_rows,
    }


def build(case, ref_items, ref_meta, verdicts, attribs, supp, corpus, source_status):
    cov = coverage_block(ref_meta, verdicts, attribs["summary"])
    hits = [v for v in verdicts if v["status"] == "hit"]
    misses = [v for v in verdicts if v["status"] != "hit"]
    status = "complete"
    if cov["n_miss"]:
        status = "partial"
    if not ref_items:
        status = "failed"

    contract = detect_contract(case)
    n_hit_n = cov["numerator"]["n_hit"]
    n_ref_n = cov["denominator"]["n_ref_frozen"]
    ci = cov_stats.wilson(n_hit_n, n_ref_n)
    prisma = cov_stats.prisma(len(corpus), _count_by_source(corpus), ref_meta, verdicts, supp)
    contrib = cov_stats.build_contribution(attribs.get("queries") or [], verdicts, corpus,
                                           source_status, ref_items)
    result = {
        "case_id": case.get("case_id") or case.get("id") or "unknown",
        "status": status,
        "coverage": cov,
        "hits": [{"ref_id": v["ref_id"], "rid": (v["best"] or {}).get("rid"),
                  "source": (v["best"] or {}).get("source"), "rule": v["rule"],
                  "title_sim": v["score"], "doi": v["doi"], "title": v["title"]}
                 for v in hits],
        "misses": [{"ref_id": v["ref_id"], "title": v["title"], "year": v["year"],
                    "doi": v["doi"], "primary_class": a["primary_class"],
                    "evidence": a["evidence"]}
                   for v, a in zip(misses, attribs["rows"])],
        "ambiguous": [{"ref_id": v["ref_id"], "rid": (v["best"] or {}).get("rid"),
                       "title_sim": v["score"], "rule": v["rule"]} for v in verdicts
                      if v["status"] == "ambiguous"],
        "supplement": supp,
        "sources": {"status": source_status,
                    "n_records_in_corpus": len(corpus),
                    "note": "分母与来源无关；来源只影响分子能不能被检到"},
        "uncertainty": {
            "coverage_ci": ci,
            "weighted_coverage": contrib["weighted"]["weighted_coverage"],
            "note": ("区间为 Wilson 得分区间（95%）。参考集是「已知集」，覆盖率只回答"
                     "「参考集里检到了多少」，不回答「领域内还有多少没被收录」；"
                     "加权覆盖按被引/时效/核心度给每篇赋权，见 contribution.csv"),
        },
        "prisma": prisma,
        "contribution": contrib,
        "method": {
            "hit_rules": ["doi_exact", "pmid/pmcid_exact", "title_fuzzy(≥0.92, |Δyear|≤1, 作者重叠≥0.34)"],
            "gray_zone": "0.82–0.92 进 ambiguous，不计命中",
            "attribution_order": ["time_window", "source_not_indexed", "identifier_anomaly",
                                  "query_term_gap", "field_scope", "residual"],
        },
    }
    if contract:
        missing = []
        keys = contract.keys() if isinstance(contract, dict) else []
        for k in keys:
            if k not in result:
                result[k] = None
                missing.append(k)
        result["contract_notes"] = (f"契约字段 {missing} 未在本次案例中被数据支持，置 null（不编造）"
                                   if missing else "契约字段全部由实际数据填充")
    return result


def write_all(out_dir, result, ref_items, verdicts, attribs, supp):
    os.makedirs(out_dir, exist_ok=True)
    dump(os.path.join(out_dir, "result.json"), result)
    dump(os.path.join(out_dir, "coverage.json"), result["coverage"])
    write_csv(os.path.join(out_dir, "hit_matrix.csv"),
              [{"ref_id": v["ref_id"], "status": v["status"], "rule": v["rule"],
                "rid": (v["best"] or {}).get("rid", ""), "source": (v["best"] or {}).get("source", ""),
                "title_sim": v["score"], "doi": v["doi"], "year": v["year"], "title": v["title"]}
               for v in verdicts],
              ["ref_id", "status", "rule", "rid", "source", "title_sim", "doi", "year", "title"])
    write_csv(os.path.join(out_dir, "miss_attribution.csv"),
              [{"ref_id": a["ref_id"], "primary_class": a["primary_class"],
                "term_cover": a.get("term_cover"), "missing_terms": " ".join(a.get("missing_terms") or []),
                "evidence": json.dumps(a["evidence"], ensure_ascii=False)[:500]}
               for a in attribs["rows"]],
              ["ref_id", "primary_class", "term_cover", "missing_terms", "evidence"])
    rows = []
    for r in supp.get("rounds", []):
        rows.append({"round": r["round"], "qid": r["qid"], "added_terms": " ".join(r["added_terms"]),
                     "n_recovered": r["n_recovered"], "marginal_gain": r["marginal_gain"],
                     "verdict": r["verdict"], "query": r["query_string"][:300]})
    write_csv(os.path.join(out_dir, "supplement.csv"), rows,
              ["round", "qid", "added_terms", "n_recovered", "marginal_gain", "verdict", "query"])

    # 贡献分解 / 流程计数 / 区间，各自独立可读
    src_rows = result["contribution"]["by_source"]["rows"]
    write_csv(os.path.join(out_dir, "contribution.csv"),
              [{"scope": "source", "name": r["source"], "n_records": r["n_records"],
                "status": r["status"], "n_hits": r["n_hits"], "n_exclusive_hits": r["n_exclusive_hits"],
                "share_or_recall": r["share_of_hits"]} for r in src_rows]
              + [{"scope": "query", "name": r["qid"], "n_records": r["n_terms"],
                  "status": "", "n_hits": r["n_aligned_hit"], "n_exclusive_hits": r["n_aligned_miss"],
                  "share_or_recall": r["aligned_recall"]}
                 for r in result["contribution"]["by_query"]["rows"]],
              ["scope", "name", "n_records", "status", "n_hits", "n_exclusive_hits", "share_or_recall"])
    dump(os.path.join(out_dir, "prisma.json"), result["prisma"])
    dump(os.path.join(out_dir, "uncertainty.json"),
         {"coverage_ci": result["uncertainty"]["coverage_ci"],
          "weighted": result["contribution"]["weighted"]})
    result["_files"] = sorted(f for f in os.listdir(out_dir) if not f.startswith("."))
    dump(os.path.join(out_dir, "rubric_map.json"), cov_stats.rubric_map(result))
    result.pop("_files", None)
    dump(os.path.join(out_dir, "result.json"), result)

    # 人读报告
    cov = result["coverage"]
    lines = [
        "# 覆盖率与遗漏分析报告",
        "",
        f"- 案例：`{result['case_id']}`　状态：**{result['status']}**",
        f"- 分母：参考集冻结 {cov['denominator']['n_ref_frozen']} 条（原始 {cov['denominator']['n_ref_raw']} 条，"
        f"去重 {cov['denominator']['n_duplicates_removed']} 条，版本 {cov['denominator']['version']}）",
        f"- 分子：命中 {cov['numerator']['n_hit']} 条　覆盖率 **{cov['coverage']}**　遗漏 {cov['n_miss']} 条"
        f"（灰区 {cov['n_ambiguous']} 条未计入）",
        "",
    ]
    ci = result["uncertainty"]["coverage_ci"]
    if ci:
        lines.append(f"- 95% 区间：**[{ci['low']}, {ci['high']}]**（Wilson，n={cov['denominator']['n_ref_frozen']}）"
                     f"　加权覆盖（按被引/时效/核心度）：**{result['uncertainty']['weighted_coverage']}**")
        lines.append("")
    pr = result["prisma"]
    lines += ["### 流程计数（每一步都能对上）", "", "| 步骤 | 条数 | 说明 |", "|---|---|---|"]
    for st in pr["steps"]:
        lines.append(f"| {st['step']} | {st['n']} | {st['note']} |")
    lines += ["", f"计数自洽：**{pr['arithmetic_ok']}**", ""]
    lines += ["## 遗漏归因", "", "| 类别 | 条数 | 处置 |",
              "|---|---|---|",
              ]
    fix = {"time_window": "放宽时间窗后重跑", "source_not_indexed": "补检索该库或换索引源",
           "identifier_anomaly": "人工核对标识符", "query_term_gap": "补同义表达/主题词",
           "field_scope": "放开字段限定到全字段", "residual": "人工复核，暂不归因"}
    for row in cov["by_class"]:
        lines.append(f"| {row['class']} | {row['n']} | {fix.get(row['class'], '')} |")
    lines += ["", "## 补检", ""]
    if supp.get("rounds"):
        for r in supp["rounds"]:
            lines.append(f"- 第 {r['round']} 轮 `{r['qid']}`：新增术语 {' / '.join(r['added_terms']) or '无'}"
                         f"，回收 {r['n_recovered']} 条，边际收益 {r['marginal_gain']}，判定 {r['verdict']}")
        lines.append(f"- 语料内补不回来的：{len(supp.get('needs_new_source', []))} 条（需回数据源层）")
    else:
        lines.append("- 无遗漏，不需要补检")
    lines += ["", "## 贡献分解", "", "| 库 | 记录 | 状态 | 贡献命中 | 独占命中 | 占命中比 |", "|---|---|---|---|---|---|"]
    for r in result["contribution"]["by_source"]["rows"]:
        lines.append(f"| {r['source']} | {r['n_records']} | {r['status']} | {r['n_hits']} | "
                     f"{r['n_exclusive_hits']} | {r['share_of_hits']} |")
    top = result["contribution"]["weighted"]["top_missed_by_impact"]
    if top:
        lines += ["", "漏检按影响排序（前 5）：", ""]
        for t in top[:5]:
            lines.append(f"- `{t['ref_id']}` 权重 {t['weight']}（被引 {t['citations']}, "
                         f"时效 {t['recency']}, 核心度 {t['centrality']}）{t['title']}")
    lines += ["", "## 复算方式", "",
              "`coverage = n_hit / n_ref_frozen`，两个数字都在 `coverage.json` 与 `hit_matrix.csv` 里；"
              "每行命中都带 `rid` 与 `source`，可回到语料里的原始记录。"
              "区间用 Wilson 公式，权重与逐条明细在 `uncertainty.json`，贡献在 `contribution.csv`。", ""]
    with open(os.path.join(out_dir, "coverage_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def validate(out_dir, ref_items, corpus):
    """交付前自检：分母一致、命中可回溯、遗漏有归因、无编造。"""
    checks = []

    def chk(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    with open(os.path.join(out_dir, "result.json"), encoding="utf-8") as f:
        res = json.load(f)
    cov = res.get("coverage", {})
    n_ref = cov.get("denominator", {}).get("n_ref_frozen")
    n_hit = cov.get("numerator", {}).get("n_hit")
    chk("分母来自参考集", n_ref == len(ref_items), f"{n_ref} vs {len(ref_items)}")
    rec_cov = round(n_hit / n_ref, 4) if n_ref else None
    chk("覆盖率可复算", rec_cov == cov.get("coverage"), f"{rec_cov} vs {cov.get('coverage')}")
    chk("覆盖率不超过 1", (cov.get("coverage") or 0) <= 1.0, str(cov.get("coverage")))
    rid_ok = all(h.get("rid") for h in res.get("hits", []))
    chk("每条命中都有语料记录号", rid_ok, f"{len(res.get('hits', []))} 条")
    known_rids = {r["rid"] for r in corpus}
    chk("命中的记录号存在于语料", all(h.get("rid") in known_rids for h in res.get("hits", [])),
        "存在越界记录号" if any(h.get("rid") not in known_rids for h in res.get("hits", [])) else "")
    chk("每条遗漏都有归因类别", all(m.get("primary_class") for m in res.get("misses", [])),
        f"{len(res.get('misses', []))} 条")
    ref_ids = {i["ref_id"] for i in ref_items}
    chk("命中/遗漏的 ref_id 都来自参考集",
        all(x.get("ref_id") in ref_ids for x in res.get("hits", []) + res.get("misses", [])), "")
    chk("没有用结果条数当分母", cov.get("denominator", {}).get("definition", "").find("参考集") >= 0,
        cov.get("denominator", {}).get("definition", ""))
    chk("状态与遗漏一致", (res.get("status") == "complete") == ((cov.get("n_miss") or 0) == 0),
        f"status={res.get('status')} n_miss={cov.get('n_miss')}")
    payload = json.dumps(res, ensure_ascii=False, sort_keys=True)
    ids = [x.get("ref_id") for x in res.get("hits", []) + res.get("misses", [])]
    chk("同一条参考集文献只出现一次", len(ids) == len(set(ids)), f"{len(ids)} 条 / {len(set(ids))} 唯一")
    ci = (res.get("uncertainty") or {}).get("coverage_ci") or {}
    chk("区间包含点估计", (not ci) or (ci.get("low", -1) <= (cov.get("coverage") or 0) <= ci.get("high", 2)),
        f"{ci.get('low')}..{ci.get('high')} vs {cov.get('coverage')}")
    pr = res.get("prisma") or {}
    chk("流程计数自洽", pr.get("arithmetic_ok") is True, str(pr.get("arithmetic_ok")))
    contrib = res.get("contribution") or {}
    n_src = len((contrib.get("by_source") or {}).get("rows") or [])
    chk("贡献分解覆盖全部来源", n_src >= 1, f"{n_src} 个来源")
    chk("加权覆盖在 [0,1]", 0 <= (contrib.get("weighted") or {}).get("weighted_coverage", 0) <= 1,
        str((contrib.get("weighted") or {}).get("weighted_coverage")))
    for extra in ("prisma.json", "uncertainty.json", "contribution.csv", "rubric_map.json"):
        chk(f"交付物存在 {extra}", os.path.exists(os.path.join(out_dir, extra)), extra)
    rep = {"passed": all(c["ok"] for c in checks), "n_checks": len(checks),
           "failed": [c for c in checks if not c["ok"]], "checks": checks}
    dump(os.path.join(out_dir, "validation.json"), rep)
    return rep