---
name: research-data-cleaning
description: 科研数据清洗与处理 Skill（Research Data Cleaning & Standardization）。适用于已发表汇总表转录数据（published aggregate table transcriptions）的编码与分隔符故障修复、缺失哨兵分类（0/ND/<LOD/-999/NA）、可逆单位换算、分指标 QC 异常标记、主键去重、逐条变更台账（change_log）及算术一致质量报告（quality_report）生成。触发词：科研数据清洗、汇总表转录清洗、缺失值分类、单位标准化、变更台账、质量报告、research data cleaning、aggregate table cleaning、missing sentinel、change_log、quality_report。
---

# 科研数据清洗与处理（Research Data Cleaning）

## 一、核心防错红线（Organizer Concrete Cleaning Revision2）

1. **禁止推断总体统计量（Do not infer population statistics）**：输入为已发表汇总表转录件而非个体微数据，严禁推算、补全或编造总体均值、标准差、置信区间、p 值或缺失组统计量。
2. **禁止插补缺失或无效原始值（Do not impute missing/invalid source values）**：严禁以列均值、中位数、众数或 `0` 填充缺失值、`ND`、`<LOD`/`<LOQ`、`-999`、`NA`/`N/A`、空串或损坏值；严格区分真值 `0` 与未检出/低于检出限/缺失，必须保留 `raw_value` 溯源。
3. **禁止盲猜规则或依赖 `quality-gold.md`**：运行时不假定存在 `quality-gold.md`；编码、哨兵、单位、QC 阈值与工单动作必须从输入文件现场解析。
4. **修复上限 ≤ 2 轮且零清空诚实降级**：`audit` 失败仅针对 `[ERROR]` 局部修补最多 `2` 轮；受客观输入阻塞时按 `FORMAT.md` 诚实置 `"partial"` 或 `"needs_review"` 并在 `limits`/`uncertainty` 说明原因，绝不伪造数据或清空磁盘已有真实产物。

## 二、关键路径与状态紧凑对照表

| 项 | 容器默认约定（支持参数覆盖） | 关键要求 |
| :--- | :--- | :--- |
| Skill 目录 | `/skills/weekly-skill`（无挂载回退当前 Skill 目录） | 含 `SKILL.md`、`FORMAT.md`、`scripts/clean_kit.py` |
| 输入与工作 | `/input/case.json` + `task.md` → `/app/work` | 动态发现表/字典/QC/工单，严禁修改输入 |
| 最终交付 | `/app/output/result.json` 及契约声明产物 | 相对路径优先相对 `result.json` 所在目录解析 |
| `status` 取值 | `"success"` / `"partial"` / `"needs_review"` | 降级态必填非空 `limits` 或 `uncertainty` |

## 三、四步确定性流水线

### Step 1：探底与故障诊断（`inspect`）
- **01 交付要求**：优先运行容器路径命令（本地无 `/skills/weekly-skill` 挂载时回退相对路径 `scripts/clean_kit.py` + 环境已验证 Python 解释器）：
  ```bash
  python3 -B /skills/weekly-skill/scripts/clean_kit.py inspect --input /input/case.json --workdir /app/work
  ```
  按需追加 `--task <task.md>`，解析 `case_id`、`output_contract`（JSON Schema / list / dict / none）、编码（BOM/UTF-16/GB18030/乱码）、前置 `#` 说明行（`preamble_line_count`）、分隔符、错列行（`ragged_row_numbers`）、缺失哨兵、字典、QC 规则、工单与可用工具。
- **02 事实边界**：从输入确认编码和分隔符。SQLite 按工单核对 `selected_table` 和各表行数，勿将归档表计入任务。禁止查找 `quality-gold.md` 或修改输入。
- **03 异常处理**：若退出码为 `1`（`case.json` 缺失或损坏），立即停止清洗并按 `FORMAT.md` 第七节诚实置 `"needs_review"` 落盘报告。

### Step 2：规则锁定与清洗方案对齐
- **01 交付要求**：完整读取同目录 `FORMAT.md`（按需参考 `references/cleaning_rules.md`），锁定：`output_contract` 必填键名与自定义文件名（100% 优先服从）、主键列、编码解码方案、哨兵分类、可逆单位倍率、QC 物理阈值及工单优先级。
- **02 事实边界**：严禁将 JSON Schema 元关键字（`$schema`/`properties`/`required`/`allOf`）写入 `result.json`；字典缺单位或规则冲突时禁止自行脑补。
- **03 异常处理**：遇未裁决的单位歧义、缺失字典或主键冲突，记录待核项并规划降级标记，禁止强行合并不同批次或猜测换算倍率。

### Step 3：无损清洗执行与三联产物生成
- **01 交付要求**：直接使用环境原生 Python 编写并运行确定性清洗处理，在 `/app/output/` 生成：
  1. 清洗主表（UTF-8 无 BOM 标准分隔表或 JSON/JSONL，列齐无错行，保留 `raw_value` 或溯源映射与质量标记列）；
  2. 逐条变更台账（`change_log`：含 `row_ref`/`primary_key`、`column`、`raw_value`、`cleaned_value`、`action`、`rule_id`、`reason`）；
  3. 字段级质量报告（`quality_report`：严格由清洗表与台账直接计数汇总）；推荐附带 `rules_manifest.json`（含 `input_sha256`）并写全 `result.json`。
- **02 事实边界**：主表与台账从同一条变换记录生成。按源行号和字段核对原值、换算终值、标记与计数，去重后勿按输出行号回填。禁止插补和推算总体统计量，`0` 与 `False` 不判空。
- **03 异常处理**：对损坏无法解析行、超限物理异常或未裁决重复主键，保留原始值并记录质量标记与 `change_log` 理由，不静默丢弃或填 `0`。

### Step 4：硬审计、语义复核与诚实落盘（`audit`）
- **01 交付要求**：优先运行容器审计命令（本地无挂载时回退相对路径 `scripts/clean_kit.py`，可附带 `--cleaned` / `--report` / `--changelog`）：
  ```bash
  python3 -B /skills/weekly-skill/scripts/clean_kit.py audit --input <case.json> --output <result.json>
  ```
  退出码为 `0` 后，按 `FORMAT.md` 第八节逐条完成 5 项科学语义复核即可交付。
- **02 事实边界**：只依据 `audit` 报告与磁盘真实文件下结论；严禁清空已有合法磁盘产物，严禁存在 `[ERROR]` 时标 `"success"`。
- **03 异常处理**：若退出码为 `1`，仅针对 `[ERROR]` 做局部修补并重跑 `audit`（上限 **2 轮**）；仍受客观阻塞时保留已产出有效文件，诚实置 `"partial"` 或 `"needs_review"` 并写明 `limits` 与 `uncertainty` 后交付。
