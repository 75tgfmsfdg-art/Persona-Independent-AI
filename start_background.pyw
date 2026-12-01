"""Run the Independent AI server from Windows Task Scheduler."""
import runpy
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
with (root / "logs" / "scheduled-server.log").open("w", encoding="utf-8", buffering=1) as log:
    sys.stdout = sys.stderr = log
    try:
        runpy.run_path(str(root / "run_server.py"), run_name="__main__")
    except Exception:
        import traceback

        traceback.print_exc()
        raise
