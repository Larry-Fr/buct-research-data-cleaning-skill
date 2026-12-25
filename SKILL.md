---
name: research-data-cleaning
version: phase5-candidate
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

`init` 生成 `material-index.json` 和可编辑的 `clean-spec.json` 草案。索引保留文件哈希、编码、分隔符、表名、逻辑行号、字段缺键、null、空串、原始 token 样例。检查草案中的来源是否为工单指定的数据表，排除字典和附件。再次运行不会覆盖已编辑的规则。

## 规则草案

`clean-spec.json` 只填写这些内容。不要添加未定义的配置键。

- `sources` 指定数据文件和可选的 `table`、`encoding`、`sep`、`skip`、`decimal`。
- `key` 与 `keep` 指定复合主键和原样保留字段（`>=16` 位整数 ID 或前导零编码须作文本保留）。
- `fields` 为每个目标指标指定 `source`、`rule_id`、可选 `basis`、单位、缺失标记、精度、QC 与可选 `field_type`（`"date"`）。
- `dedupe` 可指定 `by`/`priority` 或 `tie_breaker: "most_complete"`（顺序无关内容裁决）。缺键、并列或未定义优先级必须保留并标记 `review`。
- `layout` 使用 `wide` 或 `long`。`output_contract` 只列题目允许的文件和字段。

字段计算遵循固定顺序。先识别显式缺失标记与截尾限（`< LOD`/`> ULOQ` 保留边界不插补），再按明确单位做 `Decimal` 换算（支持排版科学计数法 `1.20×10⁻³`、区间与 `±` 不确定度双分量仿射换算，偏移量不加到误差宽度），再按指定 QC 阈值比较，最后按指定舍入。默认真零守卫禁止把 `0` 误当缺失哨兵；无歧义日期转 `YYYY-MM-DD`，月日歧义保留原文并标 `AMBIGUOUS_DATE`。局部歧义记入 `warnings` 不误降级整表 `status`。

### 直接套用的字段写法

下面只展示一个字段。换成工单的实际指标和依据，禁止凭示例推断规则。旧键 rule 仍可用。

```json
{"mass":{"source":"reading","rule_id":"U7","basis":"字典表 2 第 7 行","unit_column":"u","units":{"kg":"1000","g":"1"},"target_unit":"g","marks":{"ND":"nd","":"blank"},"missing_flags":["nd","blank","absent","null"],"zero":"zero","digits":2,"rounding":"ROUND_HALF_UP","stage":"target","high":"80"}}
```

- 缺键、null、空文本默认分为 absent、null、blank。marks 按原文匹配，missing_flags 明确指定缺失分子。stage 取 raw、target 或 rounded。工单允许时才设 fullwidth 为 true，仅处理全角数字、点、逗号、符号和指数 E/e。decimal 仅指定一种小数点。
- 已确认分隔符切开一个字段时，在该 sources 条目设 `"join_excess":{"4":"reading"}`。只在第 4 条数据恰好多一格时用原分隔符拼回，其他错列停止。不同来源有不同小数点时分源处理并保留拼回的原文。
- `"dedupe":{"by":"revision","priority":["final","draft"],"rule":"D1"}` 只按列出的顺序。未决组不淘汰。证据文件在顶层 evidence 中列相对路径。

## 自动交付

`build` 从同一批事件生成清洗主表、逐格变更台账、逐行 `record-map`、字段质量报告、输入哈希和复现脚本。生成前做一次基础检查，检查文件可读、明确必填项、行数关系和科研红线。额外核对主表、台账、映射和报告之间的确定性计数关系。封闭契约只输出允许的文件，不额外塞入诊断材料。

报告区分输入行、保留行、淘汰行、未决行、观察单元格、修改单元格、换算次数、缺失率、非数值率和 QC 异常数。变更台账保留 `raw_value`、清洗值、规则、来源文件、表名、逻辑行号、样本键、动作和原因。被淘汰行记录胜者与优先级依据。

表格项用文件名或 {"path":"table.csv","columns":{"新列名":"内部列名"}}，原名可直接用列名数组。inputs 可单独输出哈希 JSON。自定义交付可用 `from workflow import execute`，传入规则字典和输入根目录，返回 cleaned_table、change_log、record_map、quality_report 四个对象。直接投影这些对象。复跑时使用相同规则和原料，脚本不得依赖原机绝对路径。

## 原有接口

需要特殊投影时可直接从 `scripts/cleaning.py` 使用 `rows`、`cell`、`measure`、`select` 和 `products`。这些兼容接口不替代默认的 `init → clean-spec → build` 路径。不要引入第三方依赖，不要运行概率去重，不要增加多轮审计。
