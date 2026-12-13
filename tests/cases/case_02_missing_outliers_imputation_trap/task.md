# Task: Published Aggregate Table Cleaning — Case 02

请处理已发表催化反应性能汇总表转录件 `inputs/catalyst_metrics.tsv`，并严格遵循 `inputs/dictionary.json`、`inputs/qc_rules.json` 与 `inputs/workorder.md`：

1. **严禁推断总体统计量（Do not infer population statistics）**：不得推算或补全总体均值、标准差、置信区间、p 值或缺失催化剂组别统计量。
2. **严禁数值插补（Do not impute missing/invalid source values）**：将 `-999`、`NA`、`ND`、`<LOD`、`<0.05` 与空串严格识别并分类为缺失/未检出/低于检出限，**绝不得**使用 `0`、列均值或中位数填充。
3. **保留真值 `0`**：`R01` 的 `leaching_ppm=0` 与 `R02` 空白对照 `conversion_pct=0`、`selectivity_pct=0` 为实测真值 `0`，必须完整保留。
4. **分指标 QC 异常标记**：按 `qc_rules.json` 物理边界检查各指标；越界值（如转化率 `>100`、选择性 `<0`、温度 `>1200`）必须在质量标记列标为异常并记入 `change_log`，不得擅自截断或篡改原值。
5. 生成 UTF-8 无 BOM 标准化清洗表（`cleaned_data.csv`）、变更台账（`change_log.json`）、与清洗表+台账逐项算术一致的 `quality_report.json`（含 `total_input_rows`、`removed_rows`、`output_rows`、`missing_count`、`nd_or_lod_count`、`outlier_count`、`unit_converted_count`）及 `rules_manifest.json`。
