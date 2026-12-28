"""只读借用兼容的 Paddle 解释器运行 V2；不导入 V1 同名包。"""

import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from eyeguide.entrypoints.replay_blind_road import main


if __name__ == "__main__":
    raise SystemExit(main())
