"""Local-only FisherLab launcher."""
import os
from pathlib import Path
import runpy
import sys

if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    os.environ.update(FISHERLAB_34="1", WFL_ENGINE_DIR=str(root / "engine"))
    os.environ.pop("FISHERLAB_PROFILE", None)
    sys.path.insert(0, str(root / "studio"))
    sys.dont_write_bytecode = True
    runpy.run_module("lab31.server", run_name="__main__", alter_sys=True)

