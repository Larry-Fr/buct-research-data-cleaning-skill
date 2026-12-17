---
name: research-data-cleaning
description: 清洗已发表科研汇总表、仪器或数据库转录件，处理存储和编码故障、逐指标单位与 QC、缺失标记、复合主键、变更台账与可复跑质量报告。Use for research table cleaning and reconciliation.
---

# 科研表清洗

读 case.json、task.md 和实际字典、工单、QC 原件。交付路径、字段、数据类型、状态和计数口径服从案例。不要从论文汇总表反推总体统计量，缺失或无效值不得插补，原文件只读。禁止把 0 当空。

## 写一份能复跑的 Python 程序

默认在 /app/work 处理 /input，产物落 /app/output。用原生 Python 直接适配任务，以下是可直接复用的计算核心。按需选择函数，无需额外配置文件。路径按实际挂载调整。

```python
import sys
from pathlib import Path
sys.path.insert(0,str(next(p for p in (Path('/skills/weekly-skill/scripts'),Path('skill/scripts')) if (p/'cleaning.py').is_file())))
from cleaning import rows, cell, measure, select, products, check, ABSENT
# 示例。替换列名、主键、字典映射和工单依据
events=[]
for r in rows('input/source.csv', sep=';'):
    u=r['unit']
    events.append(cell(r,(r['batch'],r['sample']),'x',rule='U1',unit=u,target_unit='mg/L',
                       scale={'mg/L':'1','µg/L':'0.001'}.get(u),digits=2,
                       marks={'ND':'nd','<LOD':'lod','<LOQ':'loq','-999':'missing'},high='10'))
clean,log,counts=products(events)
```

- rows(path, sep=, encoding=, skip=, table=) 返回字典行，r.ref 为 文件名[:逻辑行号]，SQLite 须指定表。JSON 数字原文含指数与尾零，缺键用 r.get(name, ABSENT)，null 是 None。错列仅在证据明确时用 repair=lambda fields,n: ... 修复。若编码或表范围不明才用 scripts/clean_kit.py inspect --input /input/case.json --workdir /app/work 辅助定位，探测摘要不能代替原件。
- measure(raw, scale=, offset=, digits=, low=, high=, marks=, decimal='.', stage='target') 返回字典，value 是终值字符串，flag 为 ok、low、high 或指定标记，raw 是原文，target 是未舍入 Decimal（仅有效值），converted 为换算布尔。先分类，乘倍率加偏移，默认换算后舍入前判严格越界，其他时点用 raw 或 rounded，默认 HALF_UP。零标记用 zero=。换算关系未知传 scale=None。按题定制标记、区间与边界。
- key 只规范化工单允许的部分，保留批次、分组、方法和限定词。select(records,key,rank) 返回保留行、(淘汰行,胜者)列表、未决组，rank 最大唯一者胜，同优先级保留全组。未决组须加来源区分。先去重再计算，跨表关联用键，不用输出行号。
- 从同一 events 生成数值、台账、字段计数。products 是可选宽表视图。自定义契约直接取事件 ref/key/field/raw/value/flag/rule/reason 等映射，写清淘汰依据与去向。按题区分修改格、动作数、空值分母。合同允许时交付实际脚本和输入指纹。不要添加题外文件。

## 交付

落盘后一次核对，可直接在程序末尾调用 errors=check(result,required=必填键,files=实际文件列表,counts=[(期望数,实得数)],events=events)，仅修明确错误一次。无需额外运行旧版 audit 或通读参考文档。完成规定标记不自行降级。材料缺失、规则未决和执行失败分别说明，保留已完成成果，按约定报告受限范围。需完整示例时见 FORMAT.md。
