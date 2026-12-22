"""Check isolated queue tests using received IDs and kernel event counters."""
import argparse
import ast
import re
from pathlib import Path


def require(condition, message):
    if not condition:
        raise SystemExit("FAIL: " + message)


def ids(log, label):
    match = re.search(r"^" + re.escape(label) + r": (\[.*\])$", log, re.M)
    require(match, f"missing {label}")
    return ast.literal_eval(match.group(1))


def events(log, kind):
    prefix = "codel_purge_cap" if kind == "cap" else "codel_purge"
    result = {}
    for line in log.splitlines():
        match = re.search(prefix + r" (arm|commit|snapshot|execute|release) dev=(\S+) (.*)", line)
        if match:
            result[match.group(1)] = {
                key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", match.group(3))
            }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["purge", "cap"])
    parser.add_argument("log", type=Path)
    args = parser.parse_args()
    log = args.log.read_text()
    records = events(log, args.mode)
    require("execute" in records, "no nonempty tail purge observed")
    execute = records["execute"]
    require(execute["packets"] > 0 and execute["bytes"] > 0, "empty removal")
    drops = re.findall(r"Sent \d+ bytes \d+ pkt \(dropped (\d+)", log)
    require(drops, "missing qdisc drop statistics")
    total_drops = int(drops[-1])
    if args.mode == "purge":
        require("snapshot" in records, "missing snapshot")
        missing = ids(log, "Old IDs missing")
        require(ids(log, "New IDs missing") == [], "new batch has missing packets")
        require(missing == list(range(120 - len(missing), 120)), "missing old IDs are not a contiguous tail")
        require(len(missing) == records["snapshot"]["tail"] == execute["packets"] == total_drops,
                "old IDs, snapshot, execute and total drops disagree")
    else:
        require(all(name in records for name in ("arm", "commit", "release")), "missing Cap event")
        commit, release = records["commit"], records["release"]
        require(commit["active"] == 1, "Cap not active")
        require(execute["packets"] == commit["tail"], "purge packet count differs from commit")
        require(execute["after"] <= execute["cap"], "backlog exceeds Cap immediately after removal")
        require(release["ns"] >= execute["deadline_ns"], "Cap released before deadline")
        require(release["reject_pkts"] > 0, "no admission rejection observed")
        require(total_drops == execute["packets"] + release["reject_pkts"],
                "total drops differ from purge plus admission drops")
    print(f"PASS: {args.mode} isolated queue test")


if __name__ == "__main__":
    main()
