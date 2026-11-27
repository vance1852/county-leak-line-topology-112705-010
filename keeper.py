#!/usr/bin/env python3
"""保管员工作台入口。

显式把仓库根目录加入 sys.path，使本入口可在 `python3 -I keeper.py ...`
隔离模式下运行（隔离模式不会自动加入当前目录）。
所有外部资料路径都通过命令行参数传入。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from storage.cli import main  # noqa: E402

if __name__ == "__main__":
    main()
