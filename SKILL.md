---
name: research-data-cleaning
version: phase4-candidate
description: 清洗已发表科研汇总表和转录数据，保留原始证据，按明确规则生成可复跑交付物。
---

# 科研汇总表清洗

处理已发表科研汇总表、仪器或数据库转录件。读取案例工单、数据字典和 QC 原件。交付路径、字段、类型、状态和计数口径服从案例。禁止从汇总表反推总体统计量，禁止插补缺失或无效值，禁止把 0 当空值，原始文件只读。

## 默认流程

在输入目录和独立工作目录中运行。只需两步。特殊封闭契约可在同一处理结果上用普通 Python 做最终投影。

```text
python -B scripts/clean_kit.py init --input /input --workdir /work
填写 /work/clean-spec.json
python -B scripts/clean_kit.py build --spec /work/clean-spec.json --input /input --out /output
```

`init` 生成 `material-index.json` 和可编辑的 `clean-spec.json` 草案。索引保留文件哈希、编码、分隔符、表名、逻辑行号、字段缺键、null、空串、原始 token 样例和非数值 token。只从明确的数据表选择来源，来源不明确时保持空白并让使用者补齐。再次运行不会覆盖已编辑的规则。

## 规则草案

`clean-spec.json` 只填写这些内容。不要添加未定义的配置键。

- `sources` 指定数据文件和可选的 `table`、`encoding`、`sep`、`skip`。
- `key` 与 `keep` 指定复合主键和原样保留字段。
- `fields` 为每个目标指标指定 `source`、`rule`、单位、缺失标记、精度和 QC。
- `dedupe` 可指定主键之外的 `by` 字段和从高到低的 `priority`。缺键、并列或未定义优先级必须保留并标记 review。
- `layout` 使用 `wide` 或 `long`。`output_contract` 只列题目允许的文件和字段。

字段计算遵循固定顺序。先识别显式缺失标记，再按明确单位换算，再按指定 QC 阈值比较，最后按指定舍入。使用 `Decimal`，保留原始字符串和来源。未知单位、区间或规则冲突保留原值并标记 review，不猜测。

## 自动交付

`build` 从同一批事件生成清洗主表、逐格变更台账、逐行 `record-map`、字段质量报告、输入哈希和复现脚本。生成前做一次基础检查，检查文件可读、明确必填项、行数关系和科研红线。封闭契约只输出允许的文件，不额外塞入诊断材料。

报告区分输入行、保留行、淘汰行、未决行、观察单元格、修改单元格、换算次数、缺失率、非数值率和 QC 异常数。变更台账保留 `raw_value`、清洗值、规则、来源文件、表名、逻辑行号、样本键、动作和原因。被淘汰行记录胜者与优先级依据。

## 原有接口

需要特殊投影时可直接从 `scripts/cleaning.py` 使用 `rows`、`cell`、`measure`、`select` 和 `products`。这些兼容接口不替代默认的 `init → clean-spec → build` 路径。不要引入第三方依赖，不要运行概率去重，不要增加多轮审计。
