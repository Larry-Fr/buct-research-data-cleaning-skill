# FORMAT.md — 输出契约与交付格式规范

本文档定义科研数据清洗与处理 Skill 的输入输出契约适配、三联产物 Schema、可复现规则清单、`status` 判定边界与科学语义复核规范。

---

## 一、异构 `output_contract` 适配与命名优先原则

执行清洗与构建 `/app/output/result.json` 前，必须以 `clean_kit.py inspect` 解析出的 `output_contract` 为唯一结构基准：

1. **四态契约解析规则**：
   - `json_schema`：当存在 `required`（含顶层、`properties` 嵌套或 `allOf` 浅层合并）时，仅以展开后的业务键名作为必填键；若无 `required`，剔除 Schema 元关键字后提取业务键。
   - `list`：直接将字符串列表视为 `result.json` 必填字段名。
   - `dict`：提取非 Schema 元关键字的业务键名及其期望类型/文件名。
   - `none`：输入未显式声明契约时，默认要求 `case_id`、`status`、`cleaned_table`、`change_log`、`quality_report`。
2. **零 Schema 污染禁令**：任何情况下均严禁将 `$schema`、`properties`、`required`、`allOf`、`items`、`additionalProperties` 等元关键字作为结果字段写入 `result.json`。
3. **命名 100% 优先原则**：若案例通过 `output_contract` 或 `task.md` 指定了特定键名或文件名（如 `cleaned_data`、`cleaned_tables`、`qc_summary`、`data_quality_report`、`cleaning_log`、`audit_log`、`rules_manifest`），**100% 优先服从案例指定命名**；未指定时再使用第二节默认三联命名。
4. **相对路径解析基准**：`result.json` 中引用的相对路径按以下顺序解析：优先相对 `result.json` 所在父目录，不存在时回退至当前工作目录（`cwd`）；绝对路径直接解析。
5. **零清空与零值判空铁律**：标量 `0` 与 `False` 均属于合法有效值，严禁判空；已在磁盘真实生成的合法输出文件，任何情况下均严禁将其路径清空为 `null` 或 `[]`。

---

## 二、默认三联交付结构与最小 Schema

当 `output_contract` 未强制自定义内部键名与路径时，默认在 `/app/output/` 交付以下三联核心产物，并兼容常见字段别名：

### 1. 清洗后主表：`cleaned_data.csv`
- **编码与格式**：UTF-8（无 BOM），标准逗号 `,` 分隔（或契约指定的 `.tsv`/`.json`/`.jsonl`），无表头前杂项注释行，所有数据行与表头列数严格对齐（零 `ragged_rows`）。
- **列设计约定**：保留主键列、按字典/工单标准化后的目标单位数值列、对应质量标记列（如 `<metric>_qc_flag`，取值示例：`ok`、`zero_true`、`nd`、`below_lod`、`missing_source`、`outlier_flagged`）以及原始值溯源列（或通过 `change_log` 映射至原始输入值）。
- **严禁插补**：原值为空、`NA`/`N/A`、`-999`、`ND`、`<LOD`/`<LOQ` 时，目标数值列保持空值 `""`/`null` 并在标记列准确分类，**绝不填入 `0`、均值或中位数**；原始真值 `0` 原样保留。

### 2. 逐条变更台账：`change_log.json`（兼容 `.csv`）
兼容键名：`change_log` / `cleaning_log` / `audit_log`。每条变更记录包含：

| 字段 | 类型 | 必填 | 兼容别名与说明 |
| :--- | :--- | :---: | :--- |
| `row_ref` / `primary_key` | `str` | 是 | 兼容 `row_id`、`sample_id`；定位原始表行号或主键 |
| `column` | `str` | 是 | 兼容 `field`、`metric`；发生变更的字段名 |
| `raw_value` | `str \| number \| null` | 是 | 兼容 `original_value`、`old_value`；必须可追溯至输入数据表 |
| `cleaned_value` | `str \| number \| null` | 是 | 兼容 `new_value`；缺失/未检出分类后应为空或语义标签，严禁插补为数字 |
| `action` | `str` | 是 | 限定：`encoding_fix` / `format_normalize` / `unit_convert` / `missing_classify` / `outlier_flag` / `deduplicate` |
| `rule_id` | `str` | 推荐 | 关联工单条目、字典规则或 QC 规则编号 |
| `reason` | `str` | 是 | 清晰说明换算倍率、哨兵语义或异常阈值依据 |

### 3. 字段级质量报告：`quality_report.json`
兼容键名：`quality_report` / `qc_summary` / `data_quality_report`。单表 1:1 结构化报告必须与清洗表及变更台账保持 100% 算术一致：
- **表级核对汇总（`summary` 或顶层字段）**：
  - `total_input_rows`（原始有效数据行数，不含前置 `#` 注释行）
  - `removed_rows`（明确依据工单去重或剔除的行数）
  - `output_rows`（必须严格满足 `total_input_rows - removed_rows == output_rows`）
  - `modified_cells`（发生值/标记修改的单元格总数）
  - `missing_count`（缺失哨兵如空串/`NA`/`-999` 计数）
  - `nd_or_lod_count`（`ND`/`<LOD`/`<LOQ` 未检出或低于检出限计数）
  - `outlier_count`（超出 QC 物理阈值被标记的异常计数）
  - `unit_converted_count`（执行单位换算的单元格计数）
- **字段级明细（`columns`）**：按列名映射上述各字段级计数，且单表下所有列明细之和必须与表级汇总、清洗表及 `change_log` 同口径算术对齐（若为多表合并、长宽重塑或案例要求 `.md` 报告，须在报告中显式声明口径说明）。

---

## 三、可复现规则与输入指纹推荐结构（`rules_manifest.json`）

推荐生成 `rules_manifest.json` 固化清洗依据，确保任何第三方按同样命令可 100% 复现：
```json
{
  "case_id": "example-case-01",
  "python_version": "3.11.15",
  "input_files": [
    {"role": "table", "path": "raw_table.csv", "input_sha256": "<64-char-sha256>"},
    {"role": "workorder", "path": "workorder.json", "input_sha256": "<64-char-sha256>"}
  ],
  "primary_key": ["sample_id", "batch_id"],
  "missing_sentinels": {"-999": "missing_source", "NA": "missing_source", "ND": "nd", "<LOD": "below_lod"},
  "unit_conversions": [
    {"column": "conc_mg_l", "from_unit": "ug/L", "to_unit": "mg/L", "factor": 0.001, "reversible": true}
  ],
  "qc_thresholds": {"conc_mg_l": {"min": 0.0, "max": 1000.0}, "temp_c": {"min": -20.0, "max": 120.0}},
  "reproducible_command": "python3 -B clean_case.py --input /input/case.json --output /app/output"
}
```

---

## 四、`result.json` 最小合法样例

```json
{
  "case_id": "demo-clean-01",
  "status": "success",
  "cleaned_table": "cleaned_data.csv",
  "change_log": "change_log.json",
  "quality_report": "quality_report.json",
  "rules_manifest": "rules_manifest.json",
  "limits": [],
  "uncertainty": [],
  "sources": ["raw_table.csv", "dictionary.json", "qc_rules.json", "workorder.md"]
}
```

---

## 五、完整最小调用示例

> **【示意输出，非正式案例结果】**：以下输入片段、命令及输出样例仅用于展示端到端数据流转与契约格式，不代表任何官方真实考题或评测得分。

### 1. 脱敏输入片段
- 原始表 `raw_summary.csv`（GBK 编码，首行含 `#` 注释，5 条数据行）：
  ```text
  # Published Summary Transcription (Batch 2024)
  sample_id,conc,temp_c
  S1,0,25
  S2,1500 ug/L,25
  S3,ND,26
  S4,-999,24
  S4,-999,24
  ```
- 工单 `workorder.json`：`{"primary_key": ["sample_id"], "target_units": {"conc": "mg/L"}, "deduplicate_exact": true}`

### 2. 调用命令（容器路径 / 本地相对路径回退）
```bash
# Step 1: 探底
python3 -B /skills/weekly-skill/scripts/clean_kit.py inspect --input /input/case.json --workdir /app/work
# (本地无挂载时: python -B scripts/clean_kit.py inspect --input case.json --workdir work)

# Step 3: 执行原生 Python 确定性清洗后落盘 /app/output/

# Step 4: 硬审计
python3 -B /skills/weekly-skill/scripts/clean_kit.py audit --input /input/case.json --output /app/output/result.json
```

### 3. 【示意输出，非正式案例结果】`result.json`
```json
{
  "case_id": "demo-synthetic-01",
  "status": "success",
  "cleaned_table": "cleaned_data.csv",
  "change_log": "change_log.json",
  "quality_report": "quality_report.json",
  "limits": [],
  "uncertainty": [],
  "sources": ["raw_summary.csv", "workorder.json"]
}
```

### 4. 【示意输出，非正式案例结果】`change_log.json`
```json
[
  {
    "row_ref": "row_3:S2",
    "column": "conc",
    "raw_value": "1500 ug/L",
    "cleaned_value": "1.5",
    "action": "unit_convert",
    "rule_id": "WO-UNIT-01",
    "reason": "按目标单位 mg/L 换算：1500 * 0.001 = 1.5（保留 3 位有效信息）"
  },
  {
    "row_ref": "row_4:S3",
    "column": "conc",
    "raw_value": "ND",
    "cleaned_value": "",
    "action": "missing_classify",
    "rule_id": "QC-SENTINEL-ND",
    "reason": "未检出(ND)置空并标记 conc_qc_flag=nd，严禁插补为 0"
  },
  {
    "row_ref": "row_5:S4",
    "column": "conc",
    "raw_value": "-999",
    "cleaned_value": "",
    "action": "missing_classify",
    "rule_id": "QC-SENTINEL-MISS",
    "reason": "无效哨兵 -999 置空并标记 conc_qc_flag=missing_source，严禁数值填补"
  },
  {
    "row_ref": "row_6:S4",
    "column": "*",
    "raw_value": "S4,-999,24",
    "cleaned_value": null,
    "action": "deduplicate",
    "rule_id": "WO-DEDUP-01",
    "reason": "与 row_5 主键及全列完全重复，按工单去重移除 1 行"
  }
]
```

### 5. 【示意输出，非正式案例结果】`quality_report.json`
```json
{
  "case_id": "demo-synthetic-01",
  "summary": {
    "total_input_rows": 5,
    "removed_rows": 1,
    "output_rows": 4,
    "modified_cells": 3,
    "missing_count": 1,
    "nd_or_lod_count": 1,
    "outlier_count": 0,
    "unit_converted_count": 1
  },
  "columns": {
    "conc": {
      "missing_count": 1,
      "nd_or_lod_count": 1,
      "outlier_count": 0,
      "unit_converted_count": 1
    },
    "temp_c": {
      "missing_count": 0,
      "nd_or_lod_count": 0,
      "outlier_count": 0,
      "unit_converted_count": 0
    }
  }
}
```

---

## 六、适用边界与明确不适用场景

- **明确适用场景**：
  - 已发表汇总表转录件与科研观测宽表的编码修复（UTF-8 BOM、UTF-16、GBK/GB18030）、前置注释行剥离与分隔符/错列归一化；
  - 缺失哨兵与检测限分类（严格区分真值 `0`、`ND`、`<LOD`/`<LOQ`、`-999`/`NA`/空串）；
  - 分指标物理阈值 QC 异常标记、基于字典/工单的可逆单位换算、主键去重与算术一致质量报告生成。
- **明确不适用场景（严禁越界执行）**：
  - 不负责统计建模与假设检验（如回归、ANOVA、生存分析、显著性重算）；
  - 不负责总体参数推断或缺失原始值插补（如多重插补、均值/中位数填补、缺失组均值反推）；
  - 不负责科研图表美化与出版级视觉排版；
  - 不负责数据库运维、权限治理或生产库 DDL/DML 变更；
  - 不负责实验方案设计、科研论文写作与期刊投稿。

---

## 七、`status` 判定表

| `status` | 严格触发条件 | `limits` / `uncertainty` 要求 | 不可豁免的自身交付硬伤（存在则 `audit` 返回 `1`） |
| :--- | :--- | :--- | :--- |
| `"success"` | `audit` 全过（`0` 个 `[ERROR]`）、`output_contract` 必填键齐备、声明产物全部真实非空、输入规则与口径无未决阻塞 | 可为空列表 `[]` 或空串 | 若存在任何 `[ERROR]` 却标 `"success"`，直接判失败 |
| `"partial"` | 磁盘已成功生成主要清洗产物（无自身交付硬伤），但存在客观输入局部缺损（如附属字典缺某列单位、个别超限/冲突主键待人工复核）或 2 轮后仍余非阻断告警 | **必填非空**，须客观写明受限原因、受影响字段与复核建议 | 即使标 `"partial"`，也绝不豁免：`case_id` 缺失/不匹配、Schema 元键污染、声明产物不存在或空文件、明确插补违规、同口径算术矛盾 |
| `"needs_review"` | 核心输入表或 `case.json` 损坏/缺失、关键字典或工单严重冲突导致无法安全清洗、或 2 轮修补仍受客观条件阻断 | **必填非空**，写明阻塞根因与待人工裁决项；禁止伪造清洗表 | 同上：已声明存在的磁盘产物路径绝不可为空或损坏，且严禁在台账中伪造 `raw_value` 或插补填 `0` |

---

## 八、AI 末尾 5 项科学语义复核清单

在 `audit` 返回 `0` 前后，Agent 必须逐条完成以下纯脚本无法替代的语义复核：
1. **零总体推断与零插补核验**：通篇检查清洗表与报告，确认未推算任何总体均值/SD/CI/p 值，且所有缺失/`ND`/`<LOD`/`-999` 均未填充为 `0` 或统计估计值。
2. **缺失分类边界守恒**：确认原始真值 `0` 未被误判为缺失/`ND`，且 `<LOD`/`<LOQ` 的检出限语义未被折叠成普通空值。
3. **单位换算可逆性与有效位**：核对每个换算方向与倍率（如 `mg/L ↔ μg/mL`、`℃ ↔ K`、`% ↔ 小数`）与字典/工单一致，未发生数量级错位或过度截断有效数字。
4. **主键与近似重复保留依据**：核对去重逻辑未将不同批次、不同时间点或不同处理组的“近似同名样本”误删合并。
5. **跨产物算术一致性**：抽检 `quality_report` 中的行数、各列缺失/`ND`/异常/单位换算计数与 `cleaned_data`、`change_log` 条目逐项核对无矛盾。
