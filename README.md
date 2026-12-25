# 科研汇总表清洗引擎（Research Data Cleaning Skill）

面向**已发表科研汇总表与仪器/数据库转录数据**的声明式清洗、单元格级溯源与可复现交付工具（100% Python 3.9+ 标准库，零第三方依赖）。

## 环境要求

- **Python 3.9+**（仅使用标准库，无需 `pip install`）
- 建议以 `python -B` 运行以避免生成 `__pycache__`

## 快速开始（3 步闭环）

```bash
# 1. 只读画像：检测编码/BOM/分隔符/前置注释、小数记号分布、长 ID 与字段样例
python -B scripts/clean_kit.py init --input ./input --workdir ./work

# 2. 按数据字典与清洗工单编辑 ./work/clean-spec.json

# 3. 声明式清洗、行/格级对账与可复现交付
python -B scripts/clean_kit.py build --spec ./work/clean-spec.json --input ./input --out ./output

# 4. 独立重建复核（使用产出中的 reproduce_clean.py）
python -B ./output/reproduce_clean.py ./input ./output_recheck
```

## `clean-spec.json` 核心字段说明

| 字段 | 作用 | 说明 |
| --- | --- | --- |
| `sources` | 输入数据文件列表 | 支持 `path`、`table`、`encoding`、`sep`、`skip`、`decimal`（`.`/`,`)、`join_excess` |
| `key` / `keep` | 主键与透传保留列 | `>=16` 位整数 ID 与前导零编码须作文本保留 |
| `fields` | 指标清洗规则字典 | 支持 `source`、`rule_id`、`basis`、`units`/`target_unit`、`marks`、`digits`、`low`/`high`、`field_type`（`"date"`）、`documented_zero_code`、`preserve_censored_bound` |
| `dedupe` | 重复主键消解策略 | 支持 `by` + `priority` 或顺序无关 `tie_breaker: "most_complete"`；未知优先级/平局默认保留标 `review` |
| `layout` | 输出表形态 | `"wide"`（宽表）或 `"long"`（长表） |
| `output_contract` | 交付契约映射 | 支持 `cleaned_table`、`change_log`、`record_map`、`quality_report`、`reproduce`、`result`（`metadata`/`links`/`inline`） |

## 核心科研红线

1. **严禁插补**：缺失、空白、无效哨兵与截尾限（`< LOD`/`> ULOQ`）只分类标记，绝不填补数值。
2. **真零守卫**：未显式声明 `documented_zero_code: true` 时，实测 `0`/`0.0` 绝不被误判为空值或哨兵。
3. **双分量保真**：区间（`10 – 20`）与不确定度（`12.4 ± 0.8`）做仿射换算时，偏移量不加到 `±` 误差宽度。
4. **局部软告警不误降级**：日期歧义（`AMBIGUOUS_DATE`）、未知单位等保留原文并记入 `warnings`，不擅自删除或误判整表失败。

## 验证与示例

- 运行正负向自测（含路径越界、坏编码、未决去重组与错列拦截验证）：`python -B -m unittest discover -s tests -p "test_*.py" -v`
- 运行可执行对照基准（对比真实朴素脚本与 H 版引擎，含动态构造 UTF-16/GB18030/SQLite 压测）：`python -B benchmarks/run_benchmark.py`
- 离线演示案例：`examples/water_quality_case/`

## 已知边界与 CLI 兼容说明

- **不自动猜测未授权规则**：未知单位、未声明的错列、月日歧义（`AMBIGUOUS_DATE`）和并列去重组一律保留原值并标记 `review`，且任何前置校验失败均不会在输出目录留下半成品文件。
- **CLI 兼容路线**：`init → clean-spec.json → build` 为当前推荐默认工作流；历史 `inspect` / `audit` 子命令及 `scripts/cleaning.py` 底层函数接口长期保留用于向后兼容与定制 Python 投影。
