#!/usr/bin/env bash
# check_host.sh - checks whether this machine's Linux kernel (WSL2 or native)
# can run the CoDel Fig. 7 reproduction.
#
# Run it on the HOST (inside WSL's Ubuntu), not inside the Docker container:
#     sudo bash scripts/check_host.sh
#
# Docker containers share this kernel, so everything checked here is exactly
# what the experiment container will get. The script only creates a temporary
# network namespace and removes it on exit; it changes nothing else.

set -u

if [ "$(id -u)" -ne 0 ]; then
    exec sudo bash "$0" "$@"
fi

REPORT_FILE="${REPORT_FILE:-$PWD/check_host_report.txt}"
NS="codelchk$$"
declare -A KCFG MOD FUNC
FAILS=0

cleanup() { ip netns del "$NS" >/dev/null 2>&1 || true; }
trap cleanup EXIT

# ---------------------------------------------------------------- helpers
kernel_config() {   # $1 = CONFIG_NAME -> y / m / n / ?
    local line=""
    if [ -r /proc/config.gz ]; then
        line=$(zcat /proc/config.gz 2>/dev/null | grep -E "^$1=" || true)
    elif [ -r "/boot/config-$(uname -r)" ]; then
        line=$(grep -E "^$1=" "/boot/config-$(uname -r)" || true)
    else
        echo "?"; return
    fi
    if [ -n "$line" ]; then echo "${line#*=}"; else echo "n"; fi
}

try_modprobe() {    # $1 = module name, $2 = config value -> ok / builtin / fail
    # Built-in code has no /sys/module/<name>/initstate; loadable modules do.
    if [ "$2" = "y" ]; then
        echo "builtin"
    elif [ -d "/sys/module/$1" ] && [ ! -f "/sys/module/$1/initstate" ]; then
        echo "builtin"
    elif modprobe -q "$1" 2>/dev/null; then
        echo "ok"
    else
        echo "fail"
    fi
}

nstc() { ip netns exec "$NS" tc "$@" >/dev/null 2>&1; }

run_func() {        # $1 = test name, rest = command; records pass/FAIL
    local name=$1; shift
    if "$@"; then FUNC[$name]="pass"; else FUNC[$name]="FAIL"; FAILS=$((FAILS + 1)); fi
}

# ---------------------------------------------------------------- 1. environment
OS_NAME=$(. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-unknown}")
KERNEL=$(uname -r)
ARCH=$(uname -m)
if grep -qi microsoft /proc/version 2>/dev/null; then IS_WSL="yes"; else IS_WSL="no"; fi
WSL_VERSION="n/a"
if [ "$IS_WSL" = "yes" ]; then
    for exe in /mnt/c/Windows/System32/wsl.exe "$(command -v wsl.exe 2>/dev/null)"; do
        if [ -n "$exe" ] && [ -x "$exe" ]; then
            WSL_VERSION=$("$exe" --version 2>/dev/null | tr -d '\000\r' | head -1)
            [ -n "$WSL_VERSION" ] && break
        fi
    done
    [ -z "$WSL_VERSION" ] && WSL_VERSION="unknown (run 'wsl --version' in PowerShell)"
fi
CPUS=$(nproc)
MEM_GB=$(awk '/MemTotal/ {printf "%.1f", $2/1024/1024}' /proc/meminfo)
TC_VERSION=$(tc -V 2>/dev/null | head -1 || echo "missing")
if command -v docker >/dev/null 2>&1; then
    DOCKER=$(docker info --format '{{.ServerVersion}}' 2>/dev/null || true)
    [ -z "$DOCKER" ] && DOCKER="installed, but the daemon is not running (try: sudo service docker start)"
else
    DOCKER="not installed"
fi

for tool in ip tc modprobe; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "Missing '$tool'. Install it first:  sudo apt install -y iproute2 kmod"
        exit 1
    fi
done

# ---------------------------------------------------------------- 2. kernel config + modules
#   name         CONFIG option            module to modprobe
CHECKS=(
    "openvswitch  CONFIG_OPENVSWITCH      openvswitch"
    "veth         CONFIG_VETH             veth"
    "htb          CONFIG_NET_SCH_HTB      sch_htb"
    "codel        CONFIG_NET_SCH_CODEL    sch_codel"
    "red          CONFIG_NET_SCH_RED      sch_red"
    "netem        CONFIG_NET_SCH_NETEM    sch_netem"
)
for entry in "${CHECKS[@]}"; do
    read -r name cfg mod <<<"$entry"
    KCFG[$name]=$(kernel_config "$cfg")
    MOD[$name]=$(try_modprobe "$mod" "${KCFG[$name]}")
done

# ---------------------------------------------------------------- 3. functional tests
# Build a throw-away namespace with one veth pair and attach every qdisc the
# experiment uses, with the same parameters the experiment uses.
if ip netns add "$NS" 2>/dev/null \
   && ip -n "$NS" link add va type veth peer name vb 2>/dev/null \
   && ip -n "$NS" link set va up && ip -n "$NS" link set vb up; then
    FUNC[netns_veth]="pass"

    run_func htb_rate   bash -c "ip netns exec $NS tc qdisc add dev va root handle 1: htb default 1 >/dev/null 2>&1 &&
                                 ip netns exec $NS tc class add dev va parent 1: classid 1:1 htb rate 100mbit ceil 100mbit >/dev/null 2>&1"
    run_func rate_change nstc class change dev va parent 1: classid 1:1 htb rate 1mbit ceil 1mbit

    run_func pfifo      nstc qdisc add dev va parent 1:1 handle 10: pfifo limit 830
    nstc qdisc del dev va parent 1:1 handle 10:
    run_func red        nstc qdisc add dev va parent 1:1 handle 10: red limit 1245000 min 62500 max 187500 \
                             avpkt 1500 burst 70 bandwidth 100mbit probability 0.02 adaptive
    nstc qdisc del dev va parent 1:1 handle 10:
    run_func codel      nstc qdisc add dev va parent 1:1 handle 10: codel limit 830 target 5ms interval 100ms
    # Needed later by the improvement experiments (shorter interval / trimmed limit)
    run_func codel_change nstc qdisc change dev va parent 1:1 handle 10: codel limit 20 target 5ms interval 25ms

    run_func netem      nstc qdisc add dev vb root netem delay 100ms limit 100000

    if command -v ethtool >/dev/null 2>&1; then
        run_func offload_off bash -c "ip netns exec $NS ethtool -K va tso off gso off gro off >/dev/null 2>&1"
    else
        FUNC[offload_off]="skip (ethtool not on host; it will be in the container)"
    fi
else
    FUNC[netns_veth]="FAIL"
    FAILS=$((FAILS + 1))
fi

# ---------------------------------------------------------------- 4. verdict
if [ "${MOD[openvswitch]}" = "ok" ] || [ "${MOD[openvswitch]}" = "builtin" ] || [ "${KCFG[openvswitch]}" = "y" ]; then
    OVS_KERNEL="yes"
else
    OVS_KERNEL="no"
fi

if [ "$FAILS" -gt 0 ]; then
    VERDICT="NOT READY: the kernel is missing traffic-control features the experiment needs.
         Use an Ubuntu 22.04 VM (Hyper-V / VirtualBox / UTM) instead, or ask the team."
elif [ "$OVS_KERNEL" = "yes" ]; then
    VERDICT="READY (path A): all qdiscs work and the Open vSwitch kernel module is available."
else
    VERDICT="READY (path B): all qdiscs work; no Open vSwitch kernel module,
         so OVS will run in userspace mode (datapath=user)."
fi

WARN=""
[ "$CPUS" -lt 4 ] && WARN+="  - Only $CPUS CPUs visible (4+ recommended; set processors= in .wslconfig)\n"
awk "BEGIN {exit !($MEM_GB < 7)}" && WARN+="  - Only ${MEM_GB} GB RAM visible (8 GB recommended; set memory= in .wslconfig)\n"
case "$DOCKER" in
    "not installed"|installed*) WARN+="  - Docker: $DOCKER\n" ;;
esac
[ "$ARCH" != "x86_64" ] && WARN+="  - CPU architecture is $ARCH (not x86_64); performance must be checked\n"

# ---------------------------------------------------------------- 5. report
{
    echo "----- BEGIN CHECK_HOST REPORT -----"
    echo "date        : $(date '+%Y-%m-%d %H:%M %Z')"
    echo "os          : $OS_NAME ($ARCH)"
    echo "kernel      : $KERNEL"
    echo "wsl         : $IS_WSL / $WSL_VERSION"
    echo "cpus / mem  : $CPUS / ${MEM_GB} GB"
    echo "tc          : $TC_VERSION"
    echo "docker      : $DOCKER"
    echo
    echo "kernel features (config / modprobe):"
    for entry in "${CHECKS[@]}"; do
        read -r name _ _ <<<"$entry"
        printf "  %-12s config=%-2s modprobe=%s\n" "$name" "${KCFG[$name]}" "${MOD[$name]}"
    done
    echo
    echo "functional tests:"
    for t in netns_veth htb_rate rate_change pfifo red codel codel_change netem offload_off; do
        [ -n "${FUNC[$t]:-}" ] && printf "  %-13s %s\n" "$t" "${FUNC[$t]}"
    done
    echo
    echo "verdict     : $VERDICT"
    if [ -n "$WARN" ]; then
        echo "warnings    :"
        printf "%b" "$WARN"
    fi
    echo "----- END CHECK_HOST REPORT -----"
} | tee "$REPORT_FILE"

echo
echo "Saved to $REPORT_FILE - paste the whole block above to the team."
[ "$FAILS" -eq 0 ]