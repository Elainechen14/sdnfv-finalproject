#!/usr/bin/env bash
# Phase-1 smoke test. Runs INSIDE the container; from WSL use:  make smoke
#
#   1. Mininet + Open vSwitch work (standalone bridge, no controller)
#   2. os-ken controls the switches over OpenFlow 1.3
#   3. the experiment tools are installed
#
# DATAPATH=user runs OVS in userspace (only for hosts without the OVS module).
set -u
cd "$(dirname "$0")/.." || exit 1

DATAPATH="${DATAPATH:-kernel}"
DP_OPT=""
[ "$DATAPATH" = "user" ] && DP_OPT=",datapath=user"
LOG_DIR=/tmp/smoke
mkdir -p "$LOG_DIR"
RESULTS=()
FAILED=0

record() {   # $1 = name, $2 = PASS/FAIL
    RESULTS+=("$(printf '  %-40s %s' "$1" "$2")")
    [ "$2" = "PASS" ] || FAILED=1
}

pingall_ok() {   # $1 = log file; Mininet does not set an exit code on loss
    grep -q "Results: 0% dropped" "$1"
}

wait_for_listen() {   # $1 = TCP port, $2 = timeout in seconds
    local tries=$(( $2 * 4 ))
    while [ "$tries" -gt 0 ]; do
        ss -ltnH "sport = :$1" 2>/dev/null | grep -q . && return 0
        sleep 0.25
        tries=$((tries - 1))
    done
    return 1
}

echo "=== 1/3 Mininet + Open vSwitch (no controller), datapath=$DATAPATH"
mn --controller none --switch "ovsbr$DP_OPT" --test pingall 2>&1 | tee "$LOG_DIR/mininet.log"
if pingall_ok "$LOG_DIR/mininet.log"; then record "mininet + ovs bridge" PASS
else record "mininet + ovs bridge" FAIL; fi
mn -c >/dev/null 2>&1

echo
echo "=== 2/3 os-ken controller over OpenFlow 1.3 (linear,3 topology)"
osken-manager --ofp-tcp-listen-port 6653 controller/l2_switch.py >"$LOG_DIR/osken.log" 2>&1 &
CTRL_PID=$!
# os-ken needs a few seconds to start; wait until it listens instead of guessing.
if ! wait_for_listen 6653 20; then
    echo "os-ken did not start listening on port 6653 within 20 s"
fi
mn --controller remote,ip=127.0.0.1,port=6653 \
   --switch "ovs,protocols=OpenFlow13$DP_OPT" --topo linear,3 --test pingall 2>&1 \
   | tee "$LOG_DIR/osken_mininet.log"
if pingall_ok "$LOG_DIR/osken_mininet.log" && grep -q "connected" "$LOG_DIR/osken.log"; then
    record "os-ken + OpenFlow 1.3" PASS
else
    record "os-ken + OpenFlow 1.3" FAIL
    echo "--- controller log ($LOG_DIR/osken.log):"; tail -20 "$LOG_DIR/osken.log"
fi
kill "$CTRL_PID" 2>/dev/null; wait "$CTRL_PID" 2>/dev/null
mn -c >/dev/null 2>&1

echo
echo "=== 3/3 tools"
for tool in iperf3 tc ethtool tcpdump osken-manager; do
    if command -v "$tool" >/dev/null 2>&1; then record "tool: $tool" PASS
    else record "tool: $tool" FAIL; fi
done
if python3 -c "import pandas, matplotlib, yaml" 2>/dev/null; then
    record "python: pandas matplotlib yaml" PASS
else
    record "python: pandas matplotlib yaml" FAIL
fi

echo
echo "----- SMOKE TEST SUMMARY (datapath=$DATAPATH) -----"
printf '%s\n' "${RESULTS[@]}"
if [ "$FAILED" -eq 0 ]; then echo "  => ALL PASS"; else echo "  => SOME CHECKS FAILED"; fi
echo "---------------------------------------------------"
exit "$FAILED"
