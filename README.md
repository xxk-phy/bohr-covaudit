# bohr-covaudit · 检索覆盖率与遗漏分析

一个可被 Agent 调用的 Skill：把"检索到什么"变成"已知集里检到了多少、漏了哪些、为什么漏、补检还值不值得做"。

## 30 秒

```bash
SKILL_DIR=/skills/weekly-skill          # 平台安装位置；本地跑就指向本目录
PY=python3; command -v python3 >/dev/null 2>&1 || PY=python

"$PY" "$SKILL_DIR/scripts/cov_cli.py" all --case /input/case.json --work /app/work --out /app/output
```

看 `out/coverage_report.md` 与 `out/validation.json`。`validation.json.passed=false` 时先按 `failed[].detail` 修，不要直接交。

## 它解决什么

- 分母只来自参考集，不用结果反推；
- 每条参考逐条判命中，灰区不硬算；
- 每条漏检指认到具体查询/字段/时间窗/来源；
- 补检必须报"回收了几条"，没有新增就停，不表演。

## 目录

```
SKILL.md                     用途、调用、输入输出、异常处理
src/reproduce.py             ARM 入口（失败也落 run.log）
scripts/cov_cli.py           统一入口，8 个子命令
scripts/cov_core.py          参考集冻结 / 语料装载 / 三层命中判定
scripts/cov_attrib.py        查询日志解析 + 六级漏检归因
scripts/cov_supp.py          补检规划、边际收益、停止条件
scripts/cov_report.py        result.json / CSV / Markdown / 自检
reference/                   覆盖率口径、漏检分类体系
examples/case_cov.json       最小示例（示意数据，非正式案例）
characterization.json        包络与已知失效条件
```

## 依赖

Python 3.9+，仅标准库，无 API Key。

## 适用 / 不适用

适用：给了参考集（综述纳入清单、指南引文、专家清单、gold set）的检索质量审计；要求"算覆盖率、列遗漏、说清补检收益"的任务。

不适用：替代数据库接入、全文阅读、系统综述的正式纳排与偏倚评估。

## 版本

v1.0.0（2026-12）。改动见文件内注释与 `characterization.json` 的失败模式记录。