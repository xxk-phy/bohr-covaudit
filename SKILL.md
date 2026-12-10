---
name: bohr-covaudit
description: 检索覆盖率与遗漏分析。以参考集为分母、以命中判定为分子算覆盖率，把每一条漏检归因到具体查询式/检索字段/时间窗/来源库，并用补检边际收益决定是否继续补。适用于系统性检索、可行性核查、综述检索质量审计。
---

# 检索覆盖率与遗漏分析（Coverage & Miss Audit）

## 这个 Skill 解决什么

检索结果很多，不等于关键文献都检到了。基础 Agent 在这类任务上有四种典型失效：

1. **以结果定义分母**：拿检索结果反推"应检文献"，覆盖率自然接近满分；
2. **把没找到当不相关**：未命中的文献被从清单里划掉，遗漏无从统计；
3. **归因泛泛**：漏检原因只写"数据库覆盖不足/关键词不好"，落不到具体查询式；
4. **补检空转**：把原查询换几个同义词重跑，命中集合没新增，却宣布遗漏已下降。

本 Skill 把这三件事变成可复算的账：**分母冻结、逐条判命中、漏检必须指认到一次查询**。

## 何时用

- 任务给了参考集（综述纳入清单、指南引文、专家清单、gold set），要求算覆盖率/遗漏率；
- 任务要求"哪些已知文献被漏掉、漏在哪个库哪次查询"；
- 任务要求"补检是否真的降低遗漏"。

不适用：替代数据库接入、全文阅读、系统综述的正式纳排（PRISMA 流程）判定。

## 30 秒上手

```bash
# 定位 Skill 目录（平台通常装在 /skills/weekly-skill）
SKILL_DIR=/skills/weekly-skill
[ -f "$SKILL_DIR/scripts/cov_cli.py" ] || SKILL_DIR=$(dirname "$(dirname "$(find / -name cov_cli.py -path '*/scripts/*' 2>/dev/null | head -1)")")
PY=python3; command -v python3 >/dev/null 2>&1 || PY=python

"$PY" "$SKILL_DIR/scripts/cov_cli.py" all --case /input/case.json --work /app/work --out /app/output
```

脚本按自身位置解析依赖，与工作目录无关；`--work/--out` 用绝对路径。

分步（每步留中间产物）：

```bash
"$PY" "$SKILL_DIR/scripts/cov_cli.py" introspect --case /input/case.json --work /app/work  # 分母/语料/来源状态
"$PY" "$SKILL_DIR/scripts/cov_cli.py" ref     --case /input/case.json --work /app/work      # 参考集冻结 + 版本哈希
"$PY" "$SKILL_DIR/scripts/cov_cli.py" load    --case /input/case.json --work /app/work      # 语料与来源可用性
"$PY" "$SKILL_DIR/scripts/cov_cli.py" match   --case /input/case.json --work /app/work      # 逐条命中判定
"$PY" "$SKILL_DIR/scripts/cov_cli.py" attrib  --case /input/case.json --work /app/work      # 漏检归因
"$PY" "$SKILL_DIR/scripts/cov_cli.py" supp    --case /input/case.json --work /app/work      # 补检与边际收益
"$PY" "$SKILL_DIR/scripts/cov_cli.py" report  --case /input/case.json --work /app/work --out /app/output
"$PY" "$SKILL_DIR/scripts/cov_cli.py" validate --case /input/case.json --work /app/work --out /app/output
```

## 输入

- `/input/case.json`：可能含 `reference_set`（或 `known_set/gold_set/included_studies`）、
  `queries`（含 source/query_string/fields/from_year/to_year）、各库原始响应
  （`crossref`/`pubmed`/… 键，值可以是内联 JSON，也可以是文件路径）、`output_contract`。
- `/input/task.md`：人读说明，用于在缺 `research_question` 时兜底取研究问题。

## 输出（/app/output）

| 文件 | 内容 |
|---|---|
| `result.json` | 主交付：case_id、状态、覆盖率（分母/分子/版本）、命中、遗漏+归因、补检、不确定性 |
| `coverage.json` | 覆盖率块单列，便于复算 |
| `hit_matrix.csv` | 参考集逐条状态（hit/ambiguous/miss）、判定规则、对应语料记录号与来源 |
| `miss_attribution.csv` | 每条遗漏的类别、词覆盖率、缺失术语、证据 JSON |
| `supplement.csv` | 每轮补检的检索式、新增术语、回收数、边际收益、判定 |
| `contribution.csv` | 按库/按查询的贡献：记录数、命中数、独占命中数、占命中比 |
| `prisma.json` | 流程计数：检到→冻结→命中→灰区→未命中→补检回收，步与步能对上 |
| `uncertainty.json` | Wilson 95% 区间 + 影响加权覆盖 + 权重最高的漏检 |
| `rubric_map.json` | 评分维度 → 文件/字段索引 |
| `coverage_report.md` | 人读报告 |
| `validation.json` | 自检结果 |

## 方法要点

1. **分母冻结**：参考集去重（DOI→PMID→题名+年）、写 `version` 哈希、列出撤稿/不可获取条目。分母永远是冻结条目数，**不用结果条数反推**。
2. **命中判定三档**：标识符精确（DOI/PMID/PMCID）→ 标题相似≥0.92 且 |Δyear|≤1 且作者重叠≥0.34 → 灰区 0.82–0.92 记 `ambiguous`，**不计入命中**，单独列出交人工裁决。
3. **漏检归因六级**（按硬排除→可改写原因排序）：`time_window` → `source_not_indexed` → `identifier_anomaly` → `query_term_gap` → `field_scope` → `residual`。每条都带证据（时间窗、缺失库、词覆盖率、缺失术语）。
4. **补检不空转**：把遗漏文献题名里"查询没覆盖到的术语"补进检索式，在给定语料上重跑，算 `marginal_gain = 回收数/遗漏数`；`< 0.1` 即停。语料内救不回来的列入 `needs_new_source`，**明说改写检索式解决不了**。
5. **不装精确**：参考集是已知集，覆盖率只回答"已知集里检到了多少"，不回答"领域内还有多少"；单点数字一律配 Wilson 95% 区间，样本 6 条时就老实显示 [0.19, 0.81]，别拿 0.5 当精确值用。
6. **不公平的遗漏**：按被引（\(\log(1+c)/\log 501\)）、时效（近 5 年满权，之后 25 年线性衰减）、核心度（参考集声明的 key/primary）给每篇赋权，另报一个加权覆盖率；漏掉一篇高被引综述与漏掉一篇边角文献不再是同一件事。
7. **贡献可拆**：按库算独占命中（去掉这个库就少检到），按查询算题面对齐率，说明增量到底来自哪里；查询级返回日志平台不给，所以只宣称"题面对齐"，不宣称因果。

## 硬性约束

- 不补造文献、标识符、年份；缺失写 `unknown`/`absent`，并在遗漏表里说明。
- 不把 `ambiguous` 算成命中来提高覆盖率；不删掉未命中的参考条目。
- 不用检索结果反推分母；不把"没检到"写成"不相关"。
- 参考集里出现撤稿/无法获取全文的条目，单列并在报告中说明处理方式。
- 提交物只放文本文件，不写账号、密钥、Cookie。

## 文件清单

```
SKILL.md                     本文件
src/reproduce.py             ARM 入口：定位案例 → 全流程 → 落盘（失败也留 run.log）
scripts/cov_cli.py           统一入口（introspect/ref/load/match/attrib/supp/report/validate/all）
scripts/cov_core.py          参考集冻结、语料装载、命中判定（三层规则）
scripts/cov_attrib.py        查询日志解析、六级漏检归因、归因汇总
scripts/cov_supp.py          补检规划、边际收益评估、停止条件
scripts/cov_report.py        契约自适应输出、CSV/Markdown 报告、自检
scripts/cov_stats.py         Wilson 区间、PRISMA 流程计数、贡献分解、影响加权
reference/coverage_rules.md  覆盖率口径与判定规则细则
reference/miss_taxonomy.md   漏检分类体系与每类的可操作处置
docs/method.md               方法细节：阈值怎么定的、权重为什么这么取、哪些地方会错
LICENSE                      MIT
examples/case_cov.json       最小示例（6 条参考集 / 4 条语料 / 3 类遗漏，示意用）
characterization.json        实测包络与已知失效条件
requirements.txt             零第三方依赖声明
```

依赖：Python 3.9+，仅标准库。