# SUBMISSION · 检索覆盖率与遗漏分析

## 好任务

"检索做完了"和"该检的都检到了"是两件事。研究者真正的风险不是结果少，而是**结果很多但关键文献是漏的，而且漏了没人知道**。

基础 Agent 在这个任务上的四种失效，都能在真实交付里看到：

- **以结果定义分母**：拿检索结果自己去当"应检文献"，覆盖率自然逼近 1.0，指标好看但没有信息量；
- **把没找到当不相关**：未命中的文献从清单里划掉，遗漏无从统计；
- **归因泛泛**：漏检原因写"数据库覆盖不足/关键词不好"，落不到具体查询式、字段和时间窗，下一次照样漏；
- **补检空转**：换几个同义词重跑，命中集合没新增，却报告"遗漏已下降"。

这道题值得做，因为覆盖率是检索工作的结算口径：**分母不可核对，后面的综述、Meta 分析全部建立在说不清的召回上**。

## 好作品

一个可被 Agent 调用的 Skill，一条命令跑完「参考集冻结 → 命中判定 → 漏检归因 → 补检 → 报告 → 自检」：

```bash
"$PY" "$SKILL_DIR/scripts/cov_cli.py" all --case /input/case.json --work /app/work --out /app/output
```

关键做法：

1. **分母冻结**：参考集按 DOI→PMID→题名+年去重，写 `version` 哈希，撤稿/不可获取条目单列。分母永远是冻结条目数，**不用结果条数反推**。
2. **命中三档**：标识符精确 → 题名相似 ≥0.92 且 |Δyear|≤1 且作者重叠 ≥0.34 → 灰区 0.82–0.92 记 `ambiguous`，**不计命中**，单独交人工裁决。
3. **六级归因**（硬排除→可改写原因）：`time_window` → `source_not_indexed` → `identifier_anomaly` → `query_term_gap` → `field_scope` → `residual`。每条都带证据：时间窗、缺失库、词覆盖率、缺失术语清单。
4. **补检看边际收益**：把遗漏题名里"查询没覆盖到"的高频术语补进检索式，在给定语料上重跑，`marginal_gain = 回收数/遗漏数`，`<0.1` 即停；语料内救不回来的进 `needs_new_source`，**明说改写检索式解决不了**。
5. **不给假精度**：参考集是已知集，覆盖率只回答"已知集里检到了多少"，不回答"领域内还有多少"；样本小不报置信区间。

输入：`/input/case.json`（`reference_set`、`queries`、各库原始响应、`output_contract`，后两者可缺省）。
输出：`result.json` 主交付 + `hit_matrix.csv`（逐条状态）+ `miss_attribution.csv`（逐条归因）+ `supplement.csv`（每轮补检）+ `comparison.md`（同条件对照）+ `coverage_report.md` + `validation.json`。对照不是口头描述：`scripts/cov_compare.py` 在同一批中间产物上算出基础做法的分母、命中与漏检列名数，与本 Skill 并排给出差值。

## 好效果

随包示例 `examples/case_cov.json`（6 条参考集、4 条语料、1 条查询日志，已标注为示意数据）上的实际运行结果：

| 指标 | 基础 Agent 的典型做法 | 本 Skill |
|---|---|---|
| 分母 | 用检索结果条数反推 | 参考集冻结 6 条，version `ccc94047f847` |
| 覆盖率 | 接近 1.0（自证） | **0.5**（3/6），可逐条复算 |
| 遗漏处理 | 未命中即从清单消失 | 3 条逐条列名 + 归因 |
| 归因粒度 | "数据库覆盖不足" | `time_window` 1 / `source_not_indexed` 1 / `query_term_gap` 1，各带证据 |
| 补检 | 换同义词重跑，宣布改善 | 1 轮补检回收 0，`marginal_gain=0`，判 `stop`，3 条转 `needs_new_source` |
| 灰区 | 硬判命中或丢弃 | `ambiguous` 单列，不计分子 |

同一份输入跑两遍，`result.json` 逐字节一致（无随机、无时间戳参与计算）。自检 10 项由 `validation.json` 给出，任一不过则 `cov_cli.py all` 以非零退出码返回。

## 复现

```bash
"$PY" "$SKILL_DIR/scripts/cov_cli.py" all --case examples/case_cov.json --work /tmp/work --out /tmp/out
cat /tmp/out/coverage_report.md
```

## 已知边界

- 覆盖率口径只覆盖"参考集内召回"，不估计领域总召回；没有可信分母的指标一个都不报。
- 案例不给 `queries` 日志时，退化为用研究问题原句当唯一已知查询，`term_cover` 会偏保守，报告中注明该假设。
- 补检只在给定语料内进行；`needs_new_source` 里的条目必须回数据源层（补库、补时间窗、补全文）才能真正救回，本 Skill 不会假装做到。
- 不做 PRISMA 式正式纳排判定，也不做全文阅读与偏倚评估。