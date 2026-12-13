# 科研数据清洗与处理（Bohrium Playground `challenge-a0e888fa`）

面向波尔挑战赛北化分站 **“科研数据清洗与处理”** 赛题的轻量化外骨骼 Skill，采用 **100% Python 3.11 标准库** 双段式探底与分级硬审计架构。

## 仓库结构
- `SKILL.md`：Skill 触发规范、防错红线与四步确定性流水线
- `FORMAT.md`：异构 `output_contract` 适配规则、三联交付 Schema、最小调用示例与末尾语义复核清单
- `SUBMISSION.md`：赛题说明（好任务 / 好作品 / 好效果）
- `GITHUB_URL.txt`：公开仓库地址
- `references/cleaning_rules.md`：缺失哨兵边界、可逆单位换算与编码读取速查
- `scripts/clean_kit.py` & `scripts/table_probe.py`：100% Python 标准库 `inspect` + `audit` 微工具
- `tests/`：纯标准库单元测试（12 项）、边界回归测试（12 项）、对抗与压力测试（8 项）及本地 3 案例双盲客观评测脚本 `eval_compare.py`

## 本地运行与验证
```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -p "test_*.py" -v
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/clean_kit.py --help
```
