# SPDX-License-Identifier: GPL-3.0-only
"""Check ABI and session discovery before opening a project."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tests")]
from audatown import Audatown
from isolated import editor

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--plugins", type=Path, required=True)
    parser.add_argument("--require-04", action="store_true", help="Require all host services used by AudioControl 0.4.")
    opt = parser.parse_args()
    with editor(opt.app, opt.folder, opt.plugins, access="read", empty=True) as session:
        client = Audatown(session)
        caps = client.capabilities()
        assert caps["projectId"] is None and caps["version"] == 1
        assert set(caps["allowed"]) == {"session.get", "bridge.info", "bridge.capabilities"}
        assert len(caps["methods"]) == 22 and caps["abi"] == "0.1"
        if opt.require_04:
            for name in ("core", "clock", "control", "timeline", "audio"):
                assert caps["services"].get(name) == 1, (name, caps["services"])
        cli = [opt.app / "AudioControlAPI.exe", "--session", session, "capabilities"]
        result = json.loads(subprocess.check_output(cli, timeout=15))
        assert result["data"] == caps
        print("No-project capabilities agree between CLI and Python.", caps["services"])
