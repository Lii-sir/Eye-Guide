"""使用独立V2解释器和显式本地资产执行回放，不附加其他应用环境。"""

import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from eyeguide.entrypoints.replay_blind_road import main


if __name__ == "__main__":
    raise SystemExit(main())
