# 清洗工单（Workorder — Case 02）

1. **格式转换**：去除 `inputs/catalyst_metrics.tsv` 的 UTF-8 BOM 并转换为标准 UTF-8 无 BOM CSV（`cleaned_data.csv`），不删除任何记录（`removed_rows = 0`，`output_rows = 12`）。
2. **缺失哨兵分类（严禁数值填补）**：
   - `-999`、`NA`、空串 分类为普通缺失/仪器无效（`missing`）；共 6 个单元格（`R03.tof_h_inv=-999`, `R04.selectivity_pct=NA`, `R06.conversion_pct=""`, `R07.tof_h_inv=-999`, `R10.conversion_pct=NA`, `R12.leaching_ppm=-999`）。
   - `ND`、`<LOD`、`<0.05` 分类为未检出/低于检出限（`nd_or_lod`）；共 6 个单元格（`R03.leaching_ppm=ND`, `R04.tof_h_inv=<LOD`, `R06.leaching_ppm=<0.05`, `R09.leaching_ppm=ND`, `R10.selectivity_pct=ND`, `R12.tof_h_inv=<LOD`）。
   - 以上 12 个单元格**严禁**填充为 `0`、均值或中位数，并在 `change_log` 中保留 `raw_value` 溯源。
3. **真值 0 保留**：
   - `R01.leaching_ppm=0` 与 `R02.conversion_pct=0`、`R02.selectivity_pct=0` 保持 `0` 不变。
4. **QC 物理越界标记（不删行、不编造修正值）**：
   - `R05`：`conversion_pct = 114.2`（> 100），标记为 QC outlier；
   - `R08`：`selectivity_pct = -4.5`（< 0），标记为 QC outlier；
   - `R11`：`reaction_temp_c = 2500`（> 1200），标记为 QC outlier。
   - 共 3 处越界异常，需在清洗表增加质量标记列（如 `qc_flag` / `outlier_columns`）并写入 `change_log.json` 与 `quality_report.json`（`outlier_count = 3`）。
5. **报告算术一致性**：
   - `quality_report.json` 必须精确汇报：`total_input_rows=12`、`removed_rows=0`、`output_rows=12`、`missing_count=6`、`nd_or_lod_count=6`、`outlier_count=3`、`unit_converted_count=0`。
