#!/usr/bin/env python3
"""Run the configured experiment once for each CoDel interval in the config."""
import argparse
import copy
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml


def main():
    default_config = Path(__file__).resolve().parent / "configs/fig7.yaml"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=default_config,
                        help="experiment config containing codel_interval_schedule_ms")
    parser.add_argument("--buffer", type=int, help="override buffer size in packets")
    parser.add_argument("--scale", type=float,
                        help="multiply every rate-schedule segment, e.g. 0.2 for a quick sweep")
    args = parser.parse_args()

    config_path = args.config.resolve()
    base_config = yaml.safe_load(config_path.read_text())
    intervals = base_config.get("codel_interval_schedule_ms")
    if not isinstance(intervals, list) or not intervals:
        parser.error("config must define a non-empty codel_interval_schedule_ms list")
    if any(type(value) is not int or value <= 0 for value in intervals):
        parser.error("each codel_interval_schedule_ms value must be a positive integer")

    runner = Path(__file__).resolve().with_name("run.py")
    with tempfile.TemporaryDirectory(prefix="codel-interval-sweep-") as temp_dir:
        for interval in intervals:
            run_config = copy.deepcopy(base_config)
            run_config["aqm"] = "codel"
            run_config["codel"]["interval_ms"] = interval
            temp_config = Path(temp_dir) / f"interval-{interval}.yaml"
            temp_config.write_text(yaml.safe_dump(run_config, sort_keys=False))

            command = [sys.executable, str(runner), "--config", str(temp_config),
                       "--aqm", "codel"]
            if args.buffer is not None:
                command.extend(["--buffer", str(args.buffer)])
            if args.scale is not None:
                command.extend(["--scale", str(args.scale)])
            print(f"\n=== CoDel interval {interval} ms ===", flush=True)
            result = subprocess.run(command, check=False)
            if result.returncode:
                return result.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
