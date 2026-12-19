# 科研汇总表清洗 F

## 好任务

从论文汇总表转录件交付科研人员可复核的数据，区分未检出、缺失和真零，保留原始文件与业务主键。

## 好作品

在 Skill 根目录使用 Python 3.11 标准库。先运行以下第一条命令，按字典和工单编辑 work/clean-spec.json，再运行第二条命令。输出目录需为空。

~~~text
python -B scripts/clean_kit.py init --input input --workdir work
python -B scripts/clean_kit.py build --spec work/clean-spec.json --input input --out output
~~~

例如原表含 id、x、unit，字典 U1 指定统一到 mg/L，可将草案中的 key、keep 都设为 ["id"]，fields 设为下方对象。

~~~json
{"x":{"rule":"U1","unit_column":"unit","units":{"mg/L":"1","g/L":"1000"},"target_unit":"mg/L","digits":2,"marks":{"ND":"nd"}}}
~~~

默认生成清洗表、逐格台账、来源映射、字段报告和可独立复跑的脚本。使用 python -B output/reproduce_clean.py input rerun 重建到新目录。
按案例裁剪 output_contract。遇到特殊嵌套结构可复用 workflow.execute 的结果。禁止插补或反推总体统计量。

## 好效果

本地历史回归 32 项、缺陷回放 18 项、范围专项 11 项、清洗函数 8 项和新版测试 4 项均通过。
双表模拟工单中 10 条记录按修订优先级保留 6 条。首次手填规则误用了真零标记，按工单改回 ok 后主表通过，复跑主表哈希一致。
无 Skill 对照主表同样通过。单题试用尚不能证明相对优势或预测正式成绩。
