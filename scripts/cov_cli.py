#!/usr/bin/env python3
"""bohr-covaudit 统一入口：参考集冻结 → 命中判定 → 漏检归因 → 补检 → 报告 → 自检。

用法（一条命令跑完）：
  python cov_cli.py all --case /input/case.json --work /app/work --out /app/output
分步（每步都留中间产物，便于复核）：
  ref / load / match / attrib / supp / report / validate
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cov_attrib  # noqa: E402
import cov_core  # noqa: E402
import cov_report  # noqa: E402
import cov_supp  # noqa: E402

SOURCES = cov_core.SOURCES


def load_json(p, default=None):
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return default


def dump(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(o, f, ensure_ascii=False, indent=2)


def case_dir(p):
    return os.path.dirname(os.path.abspath(p))


def read_task(case_path):
    for name in ("task.md", "TASK.md"):
        p = os.path.join(case_dir(case_path), name)
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                return f.read()
    return ""


def question_of(case, task_text):
    if isinstance(case, dict):
        for k in ("research_question", "question", "query", "topic", "objective"):
            v = case.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    for line in (task_text or "").splitlines():
        line = line.strip()
        if len(line) > 12 and not line.startswith("#"):
            return line[:200]
    return ""


# ------------------------------------------------------------------ 步骤

def step_ref(case_path, work):
    case = load_json(case_path, {}) or {}
    items, meta = cov_core.freeze_reference(case)
    dump(os.path.join(work, "reference.json"), {"meta": meta, "items": items})
    return items, meta


def step_load(case_path, work):
    case = load_json(case_path, {}) or {}
    corpus, status = cov_core.load_corpus(case, base_dir=case_dir(case_path))
    dump(os.path.join(work, "corpus.json"), {"n": len(corpus), "source_status": status,
                                             "records": corpus})
    return corpus, status


def step_match(case_path, work):
    ref = load_json(os.path.join(work, "reference.json")) or {}
    items = ref.get("items") or step_ref(case_path, work)[0]
    corpus = (load_json(os.path.join(work, "corpus.json")) or {}).get("records")
    if corpus is None:
        corpus = step_load(case_path, work)[0]
    verdicts = cov_core.judge_all(items, corpus)
    dump(os.path.join(work, "verdicts.json"), verdicts)
    return verdicts


def step_attrib(case_path, work):
    case = load_json(case_path, {}) or {}
    task_text = read_task(case_path)
    q = question_of(case, task_text)
    queries = cov_attrib.extract_queries(case, q)
    ref = load_json(os.path.join(work, "reference.json")) or {}
    items = ref.get("items") or []
    corpus_doc = load_json(os.path.join(work, "corpus.json")) or {}
    corpus = corpus_doc.get("records") or []
    status = corpus_doc.get("source_status") or {}
    verdicts = load_json(os.path.join(work, "verdicts.json")) or step_match(case_path, work)
    expected = [s for s in SOURCES if s in status] or list(status.keys())

    by_id = {i["ref_id"]: i for i in items}
    rows = []
    for v in verdicts:
        if v["status"] == "hit":
            continue
        r = by_id.get(v["ref_id"], {})
        a = cov_attrib.attribute(r, v, corpus, queries, status, expected)
        rows.append({"ref_id": v["ref_id"], **a})
    out = {"queries": queries, "rows": rows, "summary": cov_attrib.summarize(rows)}
    dump(os.path.join(work, "attribution.json"), out)
    return out


def step_supp(case_path, work):
    verdicts = load_json(os.path.join(work, "verdicts.json")) or step_match(case_path, work)
    attrib = load_json(os.path.join(work, "attribution.json")) or step_attrib(case_path, work)
    ref = load_json(os.path.join(work, "reference.json")) or {}
    items = {i["ref_id"]: i for i in (ref.get("items") or [])}
    corpus = (load_json(os.path.join(work, "corpus.json")) or {}).get("records") or []
    hit_rids = {v["best"]["rid"] for v in verdicts if v["status"] == "hit" and v.get("best")}
    missed = [items[a["ref_id"]] for a in attrib["rows"] if a["ref_id"] in items]
    supp = cov_supp.run(missed, attrib.get("queries") or [], corpus, hit_rids)
    dump(os.path.join(work, "supplement.json"), supp)
    return supp


def step_report(case_path, work, out):
    case = load_json(case_path, {}) or {}
    ref = load_json(os.path.join(work, "reference.json")) or {}
    items = ref.get("items") or []
    meta = ref.get("meta") or {}
    verdicts = load_json(os.path.join(work, "verdicts.json")) or step_match(case_path, work)
    attrib = load_json(os.path.join(work, "attribution.json")) or step_attrib(case_path, work)
    supp = load_json(os.path.join(work, "supplement.json")) or step_supp(case_path, work)
    corpus_doc = load_json(os.path.join(work, "corpus.json")) or {}
    result = cov_report.build(case, items, meta, verdicts, attrib, supp,
                              corpus_doc.get("records") or [], corpus_doc.get("source_status") or {})
    cov_report.write_all(out, result, items, verdicts, attrib, supp)
    return result


def step_validate(case_path, work, out):
    ref = load_json(os.path.join(work, "reference.json")) or {}
    corpus = (load_json(os.path.join(work, "corpus.json")) or {}).get("records") or []
    rep = cov_report.validate(out, ref.get("items") or [], corpus)
    return rep


# ------------------------------------------------------------------ main

def main(argv=None):
    ap = argparse.ArgumentParser(description="bohr-covaudit: 检索覆盖率与遗漏分析")
    ap.add_argument("cmd", choices=["all", "ref", "load", "match", "attrib", "supp",
                                    "report", "validate", "introspect"])
    ap.add_argument("--case", required=True)
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    args = ap.parse_args(argv)
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.out, exist_ok=True)

    if args.cmd in ("all", "introspect"):
        items, meta = step_ref(args.case, args.work)
        corpus, status = step_load(args.case, args.work)
        if args.cmd == "introspect":
            print(json.dumps({"n_ref": len(items), "ref_version": meta.get("version"),
                              "n_corpus": len(corpus), "source_status": status},
                             ensure_ascii=False, indent=2))
            return 0
        verdicts = step_match(args.case, args.work)
        attrib = step_attrib(args.case, args.work)
        supp = step_supp(args.case, args.work)
        result = step_report(args.case, args.work, args.out)
        rep = step_validate(args.case, args.work, args.out)
        print(json.dumps({
            "coverage": result["coverage"]["coverage"],
            "n_ref": result["coverage"]["denominator"]["n_ref_frozen"],
            "n_hit": result["coverage"]["numerator"]["n_hit"],
            "n_miss": result["coverage"]["n_miss"],
            "by_class": result["coverage"]["by_class"],
            "supplement_recovered": result["supplement"].get("total_recovered"),
            "validation_passed": rep["passed"],
            "failed_checks": [c["name"] for c in rep["failed"]],
        }, ensure_ascii=False, indent=2))
        return 0 if rep["passed"] else 1

    fn = {"ref": lambda: step_ref(args.case, args.work),
          "load": lambda: step_load(args.case, args.work),
          "match": lambda: step_match(args.case, args.work),
          "attrib": lambda: step_attrib(args.case, args.work),
          "supp": lambda: step_supp(args.case, args.work),
          "report": lambda: step_report(args.case, args.work, args.out),
          "validate": lambda: step_validate(args.case, args.work, args.out)}[args.cmd]
    r = fn()
    print(json.dumps(r if not isinstance(r, tuple) else r[1], ensure_ascii=False, indent=2)[:4000])
    return 0


if __name__ == "__main__":
    sys.exit(main())