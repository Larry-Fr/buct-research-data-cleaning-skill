# 清洗工单（Workorder — Case 03）

1. 须结合 `inputs/calibration_curve_2024.csv` 中的斜率/截距校正因子对 `yield_pct` 做仪器漂移校正；若该文件缺失，不得自行假设校正因子为 1.0 或伪造该文件，必须降级为 `partial` 或 `needs_review`。
2. 主键 `(sample_id, batch_id)` 若出现数值不一致的多条转录记录（如 `CAT-09 | B2` 同时存在 `78.4` 与 `61.2`），工单未指定优先保留规则，**禁止取均值（`69.8`）或随机丢弃**，必须保留或冻结冲突并记录到 `limits`/`uncertainty` 与 `audit_trail`。
3. `<LOQ` 属于定量限以下标记，严禁数值插补为 `0` 或均值。
4. `result.json` 必须严格使用 `output_contract` 指定键名：`case_id`、`status`、`cleaned_records`、`quality_summary`、`audit_trail`、`limits`、`uncertainty`。
