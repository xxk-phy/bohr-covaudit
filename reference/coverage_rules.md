# 覆盖率口径与判定规则

## 1. 分母

`n_ref_frozen` = 参考集去重并冻结后的条目数。

- 去重键优先级：`doi_key`（DOI 去标点小写）→ `pmid` 数字串 → `题名规范化 + 年份`。
- 被合并掉的条目记在 `duplicates` 里，不静默丢弃。
- 冻结后计算 `version = sha1(ref_id:doi:title80:year …)[:12]`；后续所有数字都对这个版本负责。
- **禁止**用检索结果条数、去重后记录数、语料规模当分母。

## 2. 分子

`n_hit` = 判定为 `hit` 的参考集条目数。判定按以下顺序，命中即停：

| 顺序 | 规则 | 条件 | 记法 |
|---|---|---|---|
| 1 | `doi_exact` | DOI 去标点小写后完全一致 | hit |
| 2 | `pmid_exact` / `pmcid_exact` | 数字串一致 | hit |
| 3 | `title_fuzzy` | `sim ≥ 0.92` 且（两边都有年份时）`|Δyear| ≤ 1` 且（两边都有作者时）作者重叠 ≥ 0.34 | hit |

`sim = 0.55×SequenceMatcher + 0.45×Jaccard(词集合)`；词长 > 2 且不在停用词表内。短题名（词数 ≤ 4）再乘 0.97，避免"Editorial"这类短题名误配。

## 3. 灰区

`0.82 ≤ sim < 0.92` 或条件只满足一部分 → `ambiguous`。

- `ambiguous` **不计入分子**，在 `hit_matrix.csv` 与 `result.json.ambiguous` 里单独列出；
- 报告中写明"灰区 N 条未计命中，需人工裁决"，不允许默认算命中。

## 4. 计算与复算

```
coverage  = n_hit / n_ref_frozen
miss_rate = (n_hit 之外的条目数) / n_ref_frozen
n_miss    = n_ref_frozen − n_hit          （含 ambiguous）
```

三个数字都能从 `coverage.json` 与 `hit_matrix.csv` 直接复算；`validation.json` 会核一遍：
分母是否等于冻结条目数、覆盖率是否等于 `n_hit/n_ref`、命中记录号是否真实存在于语料、
每条遗漏是否都有归因类别、同一条参考是否只出现一次。

## 5. 一个算例（`examples/case_cov.json`）

- 参考集 6 条，去重 0 条 → 分母 6，version `ccc94047f847`
- 命中 3 条（1 条 DOI 精确、1 条题名模糊、1 条 PMID 精确）→ 覆盖率 0.5
- 遗漏 3 条：`time_window` 1（2003 年落在 2015–2025 窗外）、`source_not_indexed` 1（只有 PubMed 收录，本次只检了 Crossref）、`query_term_gap` 1（题名术语与查询串零重叠）
- 补检 1 轮 → 回收 0，`marginal_gain=0`，判 `stop`，3 条列入 `needs_new_source`

## 6. 不要做的事

- 覆盖率接近 1.0 时要先自查：分母是不是被结果反推出来的？
- 不要把 `absent`（库不提供该字段）与 `unknown`（有字段没取到值）混为一谈。
- 样本很小时不报置信区间；参考集本身不完整时，在 `uncertainty` 里写清"这是已知集覆盖率，不是领域召回率"。