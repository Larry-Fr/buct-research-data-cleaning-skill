# 科研汇总表清洗 H 版 · 参赛说明

## 好任务
按论文转录工单恢复可证实的测量值和样本身份。保留原文、真零、未检出、截尾限边界、缺失原因与异常值，避免静默插补或从汇总统计反推个体。

## 好作品
使用 Python 3.11 纯标准库（零第三方依赖），提供 `init → clean-spec.json → build → reproduce_clean.py` 可复现闭环。相比前期版本，H 版新增：
1. **科学表达与真零守卫**：原生解析排版科学计数法（`1.20×10⁻³`）、截尾限（`< LOD` / `> ULOQ`）、区间与 `±` 不确定度双分量仿射换算（偏移量不污染误差宽度）、无歧义日期标准化与歧义隔离（`AMBIGUOUS_DATE`），以及默认真零守卫（`documented_zero_code`）。
2. **跨源小数、多格式与顺序无关去重**：支持分源 `decimal` 覆盖、UTF-16/GB18030/SQLite 多表与授权 `join_excess` 拼回、长 ID / 前导零保护，以及 `tie_breaker: "most_complete"` 确定性裁决。
3. **可执行对照基准与负向异常验证**：根目录提供 `README.md`、`benchmarks/run_benchmark.py`（真实可执行朴素基线 vs H 版引擎，含动态 SQLite/UTF-16/GB18030 压测）、`examples/water_quality_case/` 与覆盖失败路径无半成品保证的 `tests/test_suite.py`。

## 好效果
- 本地可执行基准 `benchmarks/run_benchmark.py`（4 组离线对照案例，非官方隐藏案例）：H 版 `4 / 4` 通过（`10 / 10` 目标单元格 `0` 错误且 `reproduce_clean.py` 逐字节 SHA-256 一致）；真实运行的朴素脚本出现 `9` 处错误单元格与 `2` 次非 UTF-8/SQLite 解析崩溃。
- 正负向单元测试（`8 / 8`）与历史回归（`32 / 32`）全部通过；`check_submission.py` 达到 `0 FAIL / 0 WARN`（全部脚本 `<= 400` 行）。
- 历史平台提交记录：`attempt 159992`（71.33）→ `171116`（73.33）→ `171266`（74.33，G 版）；H 版待授权后提交评测。
