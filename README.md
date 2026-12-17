# 科研数据清洗与处理 · 实验版 E

适用于已发表汇总表及故障转录数据。使用 Python 3.11 标准库，保留原始值、样本归属、单位换算依据和质量标记。

- [SKILL.md](SKILL.md) 说明 Agent 如何读取字典和工单，选择处理函数并按案例交付。
- [FORMAT.md](FORMAT.md) 提供数据规则、示例和适用边界。
- [scripts/cleaning.py](scripts/cleaning.py) 提供保真读取、十进制换算、去重、台账生成和基本检查。
- [SUBMISSION.md](SUBMISSION.md) 记录本地对照结果。原有 inspect 和 audit 命令保留兼容。

## 示例与回归

在仓库根目录运行 python -B scripts/example.py 查看匿名教学示例。

测试按参赛工作区的目录结构查找脚本。以下代码从仓库根目录运行，在临时目录复现该结构，结束后自动清理。

~~~python
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    shutil.copytree("tests", root / "tests")
    shutil.copytree("scripts", root / "submission" / "scripts")
    subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
        cwd=root, check=True,
    )
~~~
