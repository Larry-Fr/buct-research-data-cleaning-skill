# 科研数据清洗与处理 — 参赛 Skill 说明

## 一、好任务（解决什么真实问题）

- **真实痛点**：在科研汇总与二次分析场景中，输入往往是**已发表汇总表转录件（published aggregate table transcriptions）**而非原始个体微数据，普遍夹杂多源编码混杂（UTF-8 BOM / UTF-16 / GBK）、表头前说明行与不齐列（`ragged_rows`）、单位不统一（如 `mg/L` vs `μg/L`、`℃` vs `K`）、缺失哨兵与检出限混用（`0`、`ND`、`<LOD`、`-999`、`NA`）以及人工核对繁琐的变更台账与质量报告一致性问题。
- **基础 Agent 的常见短板**：在无外部领域外骨骼约束下，普通大模型处理该类任务常犯 5 类典型错误：
  1. **违规总体推断与缺失插补**：误把已发表汇总表当成原始实验数据去反推总体均值/标准差/p 值，或随手用 `0`、列均值、中位数填补 `ND`/`<LOD`/`-999`/空值，掩盖真实科学边界；
  2. **盲猜文件编码与分隔符**：未先探测字节编码与前置 `#` 注释行即强行读取，导致中文表头/单位（`μg/mL`、`℃`）乱码或整表列错位；
  3. **质量报告与清洗表自相矛盾**：手工估算或脱节输出 `quality_report`，导致 `total_input_rows - removed_rows != output_rows` 或分列缺失/异常/转换计数与变更台账对不上；
  4. **输出契约与路径污染**：面对异构 `output_contract`（JSON Schema / 列表 / 嵌套字典）时将 `$schema`、`properties`、`required` 等元关键字写入 `result.json`，或路径基准不一致导致找不到产物；
  5. **遇异常伪造或清空已有产物**：缺少字典规则或遇到损坏输入时强行编造结果标 `"success"`，或因局部告警清空磁盘已生成的有效产出。
- **核心交付目标**：构建一套面向 `Organizer concrete cleaning revision2` 规范的轻量化外骨骼 Skill，使 Agent 在评测预算安全线内稳定产出**编码无损、缺失分类守恒（零插补）、可逆单位精准换算、变更台账可追溯、质量报告 100% 算术一致且异常诚实降级**的科研数据清洗成品。

---

## 二、好作品（方案、流程与适用边界）

- **核心设计思路**：采用 **“零 DSL 轻外骨骼 + 双段式纯标准库微工具 + 分级硬审计 + AI 语义复核”** 架构：
  1. **零私有 DSL 负担**：不强迫模型手写私有清洗 DSL 再解释执行，而是让模型直接调用环境原生 Python 完成确定性清洗，把注意力集中在科学规则与边界判断上；
  2. **前置无盲猜探底（`inspect`）**：100% 基于 Python 3.11 标准库探测编码（BOM/UTF-16/GB18030/乱码）、前置注释行、分隔符、错列行、JSON/JSONL/SQLite 结构、缺失哨兵线索、字典、QC 规则、工单及四态异构 `output_contract`；
  3. **后置分级硬审计（`audit`，Check 1–8）**：严格区分 `[ERROR]`（退出码 `1`，局部定向修复上限 `2` 轮）与 `[WARN]`（退出码 `0`，交由语义复核不打回死循环）。重点守住反插补红线（Check 5：禁止哨兵填为有限数字及伪造 `raw_value`）、同口径算术一致性（Check 6）与零清空诚实降级（Check 7）；
  4. **AI 末尾 5 项科学语义复核**：在脚本审计之外，人工/Agent 二次复核零总体推断、缺失边界守恒、单位倍率方向、近似重复主键批次区分及跨产物数字核对。
- **提交包文件分工**（全部为 UTF-8 纯文本，100% Python 标准库零第三方依赖）：
  - `SKILL.md`：YAML frontmatter 触发定义、4 条核心防错红线、关键路径状态表及 4 步三段式确定性流水线。
  - `FORMAT.md`：异构 `output_contract` 适配与命名优先规则、默认三联结构（`cleaned_data.csv`、`change_log.json`、`quality_report.json`）、`rules_manifest.json` 指纹规范、最小合法样例、完整最小调用示例、适用边界、`status` 判定表及 5 项语义复核清单。
  - `references/cleaning_rules.md`：缺失哨兵分类守恒表、常见可逆单位换算与符号等价（`μ≡µ`、`℃≡°C`）及编码读入速查。
  - `scripts/clean_kit.py` & `scripts/table_probe.py`：核心纯标准库 CLI 微工具与只读探底模块，提供 `inspect` 与 `audit` 双子命令（只读输入与输出审计，绝不修改或清空已有磁盘产物）。
  - `SUBMISSION.md` & `GITHUB_URL.txt`：参赛说明与公开仓库地址。
- **依赖与运行方式**：仅依赖 Python 3.11 标准库（无 `pandas`/`numpy`/`chardet` 强依赖，保证精简容器内 100% 可执行）；默认按 `/skills/weekly-skill/scripts/clean_kit.py` 调用（本地无容器挂载时自动回退至相对路径 `scripts/clean_kit.py`），通过 `--input` / `--workdir` / `--output` 支持容器与本地双路径运行。
- **适用范围与已知限制**：适用于已发表汇总表转录件与科研观测宽表的编码/格式修复、缺失分类、分指标 QC 标记、主键去重、可逆单位换算与质量报告生成；**明确不适用**于统计建模与假设检验、总体参数推断或缺失原始值插补、科研图表美化排版、数据库运维治理、实验方案设计及论文写作投稿。遇缺失字典单位、严重主键冲突或损坏输入时，按 `FORMAT.md` 诚实置 `"partial"` 或 `"needs_review"` 并填写 `limits` 与 `uncertainty`。

---

## 三、好效果（本地同输入对照证据）

> **客观验证边界声明**：以下数据全部为**本地自建 3 案例对照验证集实测，非官方隐藏测试集分数**；本地测试集为自建脱敏模拟案例（`tests/cases/`），最终线上表现以官方 Harbor 3 个隐藏案例评测为准。

### 1. 自动化单元测试、对抗回归与合规体检
- **单元测试与对抗回归（合计 32 / 32 全部通过）**：
  - `test_clean_kit.py`：**12 / 12** 通过（耗时 `2.900s`）；
  - `test_gate2_regression.py`：**12 / 12** 通过（耗时 `4.743s`，含 1200 行大表性能 `< 5.0s`）；
  - `test_challenger_probes.py`：**8 / 8** 通过（耗时 `2.262s`，含 5200 行 UTF-16-LE 压力测试：`inspect 0.182s / audit 0.363s`）。
- **提交包合规体检（`check_submission.py .\submission`）**：达成 **0 FAIL / 0 WARN**（7 / 50 文件、`SKILL.md` 55 行、`clean_kit.py` 381 行、`table_probe.py` 398 行），且 `submission/` 与 `tests/` 目录下 `__pycache__` 数为 **`0`**。

### 2. 本地 3 案例双盲对照结果（`tests/eval_compare.py`，Skill 无关公平评测）

| 评估维度 | 无 Skill 基线组 | 加载 Skill 实验组 | 提升与实测归因 |
| :--- | :---: | :---: | :--- |
| `contract_compliance` | `0.7818` | **`1.0000`** | **`+0.2182`**（Baseline 在 `case_01`/`case_02` 误用非法枚举 `status="completed"`，Skill 组 3 案例全合规） |
| 其余 7 项客观指标（`schema_zero_pollution`、`artifact_existence_rate`、`utf8_table_integrity`、`no_source_imputation_rate`、`report_arithmetic_consistency`、`unit_and_duplicate_accuracy`、`honest_degradation`） | 均 `1.0000` | 均 **`1.0000`** | 两组在编码、零插补、算术一致性与降级方面均保持全对 |
| 独立 `clean_kit.py audit` 契约与溯源审计通过率 | **0 / 3** | **3 / 3（100%）** | Baseline 分别在 `case_01`（伪造拼接 `raw_value`）、`case_02`（`missing_count` 失配）、`case_03`（缺失文件路径记为 `raw_value`）被 `[Check 5/6/7]` 拦截；Skill 组全数 `0` 错误一次通过 |
| 运行预算（70% 安全线：`≤ 44 turns / ≤ 630s`） | 最大 `5` turns（均值 `5.00`） / 最大 `53.88s`（均值 `35.29s`） | 最大 **`8 turns`**（均值 **`6.67`**） / 最大 **`61.38s`**（均值 **`43.53s`**） | 远低于官方预算 70% 安全线 |
