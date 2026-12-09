"""补充检索：只在"能真的带来新增命中"时才继续，并给出停止条件。

关键约束：**补检空转不算收益**。平台给的案例通常只有一次检索的语料，补检在语料内
不可能变出新文献，所以这里做两件事：
  · 计算"语料内可回收"的遗漏（排名/阈值造成的漏检）——这部分是补检真能救回来的；
  · 把"语料内救不回来"的遗漏明确标成 needs_new_source，不假装补检解决了。
"""
from __future__ import annotations

from cov_core import s, title_sim, tokens


def _q_terms(queries):
    out = set()
    for q in queries:
        out |= set(tokens(q.get("query_string", "")))
    return out


def plan_round(missed_refs, queries, corpus, already_hit_rids, round_no=1, top_k=6):
    """生成一轮补充检索式：把遗漏文献题名里"查询没覆盖到"的高频术语补进去。"""
    covered = _q_terms(queries)
    freq = {}
    for r in missed_refs:
        for t in tokens(r.get("title", "")):
            if t not in covered:
                freq[t] = freq.get(t, 0) + 1
    add = [t for t, _ in sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[:top_k]]
    base = queries[0]["query_string"] if queries else ""
    new_query = (base + " " + " ".join(add)).strip() if add else base
    return {
        "round": round_no,
        "qid": f"supp-r{round_no}",
        "query_string": new_query,
        "added_terms": add,
        "sources": "same_as_case",
        "note": "在案例给定语料上重跑；语料外的新文献必须回到数据源层，不能靠改写检索式伪造",
    }


def evaluate_round(supp, missed_refs, corpus, already_hit_rids, min_sim=0.60, min_term=0.60):
    """在给定语料里评估这一轮补检能回收多少遗漏。"""
    terms = set(tokens(supp["query_string"]))
    recovered, still = [], []
    for r in missed_refs:
        tt = tokens(r.get("title", ""))
        term_ratio = (len([t for t in tt if t in terms]) / len(tt)) if tt else 0.0
        best, bsim = None, 0.0
        for rec in corpus:
            if rec["rid"] in already_hit_rids:
                continue
            sim = title_sim(r.get("title"), rec.get("title"))
            if sim > bsim:
                best, bsim = rec, sim
        if best is not None and bsim >= min_sim and term_ratio >= min_term:
            recovered.append({"ref_id": r["ref_id"], "rid": best["rid"],
                              "source": best["source"], "title_sim": bsim,
                              "term_ratio": round(term_ratio, 3)})
        else:
            still.append(r["ref_id"])
    n = len(missed_refs) or 1
    supp["recovered"] = recovered
    supp["n_recovered"] = len(recovered)
    supp["marginal_gain"] = round(len(recovered) / n, 3)
    supp["still_missed"] = still
    supp["verdict"] = ("stop" if len(recovered) == 0 or len(recovered) / n < 0.1 else "continue")
    return supp


def run(missed_refs, queries, corpus, already_hit_rids, max_rounds=2):
    rounds, remaining = [], list(missed_refs)
    if not remaining:
        return {"rounds": [], "n_rounds": 0, "total_recovered": 0,
                "note": "无遗漏，不需要补检"}
    total = 0
    for i in range(1, max_rounds + 1):
        q = plan_round(remaining, queries, corpus, already_hit_rids, round_no=i)
        q = evaluate_round(q, remaining, corpus, already_hit_rids)
        already_hit_rids = already_hit_rids | {x["rid"] for x in q["recovered"]}
        rounds.append(q)
        total += q["n_recovered"]
        if q["verdict"] == "stop":
            break
        got = {x["ref_id"] for x in q["recovered"]}
        remaining = [r for r in remaining if r["ref_id"] not in got]
    return {
        "rounds": rounds,
        "n_rounds": len(rounds),
        "total_recovered": total,
        "needs_new_source": sorted({r["ref_id"] for r in remaining}),
        "note": ("补检只能回收语料内因阈值/排名漏掉的文献；needs_new_source 里的是语料本身没有的，"
                 "必须回数据源补库或补时间窗，改写检索式解决不了"),
    }