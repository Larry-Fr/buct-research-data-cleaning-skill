# Task: Published Aggregate Table Cleaning — Case 01

请清洗 `inputs/water_summary_raw.csv`（已发表流域水质监测汇总表转录件），并严格遵守 `inputs/data_dictionary.json`、`inputs/qc_rules.json` 与 `inputs/workorder.md` 中的所有规则与约束：

1. 修复存储与编码问题，输出标准 UTF-8（无 BOM）逗号分隔 CSV 清洗表，同时保留原始值溯源。
2. 禁止推断任何总体统计量（如总体均值、标准差、置信区间或 p 值），禁止对 `ND`、`<LOD`、`NA` 等缺失/未检出值进行数值插补（包括不得填充为 `0`）。
3. 严格保留原始真值 `0`（如空白对照 `blank_ctrl=0` 及实测值 `0.0`），将其与 `ND`/`<LOD`/`NA` 明确区分。
4. 按照 `qc_rules.json` 与 `workorder.md` 完成单位统一（温度 `℃`、浓度 `mg/L`）与同批次近重复主键对齐去重（不同批次必须保留）。
5. 生成逐条变更台账（`change_log.json`）、算术一致的字段级质量报告（`quality_report.json`）、可复现规则清单（`rules_manifest.json`）及符合 `case.json` 中 `output_contract` 的 `result.json`。
