"""Run the standalone checks in fresh processes so their CLI and globals stay local."""
from pathlib import Path
import subprocess
import sys

import pytest


HERE = Path(__file__).resolve().parent
MODULES = HERE.parent / "modules"


@pytest.mark.parametrize("scenario", ["odc_universe", "odc_v5", "tick_recorder", "tick_recorder_e2e"])
def test_scenario(scenario, tmp_path):
    args = [sys.executable, "-X", "utf8", HERE / f"scenario_{scenario}.py"]
    if scenario == "odc_v5":
        args.append(MODULES / "strategy" / "odc.py")
    elif scenario.startswith("tick_recorder"):
        args.append(MODULES / "data_management" / "tick_recorder.py")
        if scenario == "tick_recorder_e2e":
            args.append(tmp_path / "recordings")
    subprocess.run(args, cwd=tmp_path, timeout=90, check=True)
