"""测试包：显式把仓库根加入 sys.path，支持 `python3 -I -m unittest` 隔离运行。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
