"""允许已有兼容 AI 解释器只读运行 V2 回放代码，避免导入 V1 同名包。"""

import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from eyeguide.entrypoints.replay_obstacles import main


if __name__ == "__main__":
    raise SystemExit(main())
