#!/usr/bin/env bash
# check_host.sh - checks whether this machine meets the requirements for the
# CoDel Fig. 7 reproduction: hardware, Docker, host tools and kernel features.
#
# Run it on the HOST (inside WSL's Ubuntu), not inside the Docker container:
#     make check            (or: sudo bash scripts/check_host.sh)
#
# Docker containers share this kernel, so the kernel checks here are exactly
# what the experiment container will get. The script only creates a temporary
# network namespace and removes it on exit; it changes nothing else.

set -u

if [ "$(id -u)" -ne 0 ]; then
    exec sudo bash "$0" "$@"
fi

# ---------------------------------------------------------------- requirements
MIN_CPUS=2;    REC_CPUS=4
MIN_MEM_GB=4;  REC_MEM_GB=5.5     # memory=6GB in .wslconfig shows up as ~5.8 GB
MIN_DISK_GB=5; REC_DISK_GB=10     # image ~1.2 GB + build cache + results

REPORT_FILE="${REPORT_FILE:-$PWD/check_host_report.txt}"
NS="codelchk$$"
REAL_USER="${SUDO_USER:-root}"
declare -A KCFG MOD FUNC
REQ_ROWS=()
HINTS=()
N_FAIL=0
N_WARN=0

cleanup() { ip netns del "$NS" >/dev/null 2>&1 || true; }
trap cleanup EXIT

# ---------------------------------------------------------------- helpers
requirement() {     # $1 name, $2 needed, $3 this machine, $4 PASS/WARN/FAIL, $5 hint
    REQ_ROWS+=("$(printf '  %-25s %-24s %-22s %s' "$1" "$2" "$3" "$4")")
    case "$4" in
        FAIL) N_FAIL=$((N_FAIL + 1)); [ -n "${5:-}" ] && HINTS+=("  [FAIL] $1: $5") ;;
        WARN) N_WARN=$((N_WARN + 1)); [ -n "${5:-}" ] && HINTS+=("  [WARN] $1: $5") ;;
    esac
}

at_least() { awk -v a="$1" -v b="$2" 'BEGIN {exit !(a >= b)}'; }   # $1 >= $2 ?

grade() {           # $1 value, $2 minimum, $3 recommended -> PASS / WARN / FAIL
    if at_least "$1" "$3"; then echo PASS
    elif at_least "$1" "$2"; then echo WARN
    else echo FAIL; fi
}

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

run_func() {        # $1 = test name, rest = command
    local name=$1; shift
    if "$@"; then FUNC[$name]="pass"; else FUNC[$name]="FAIL"; fi
}

for tool in ip tc modprobe; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "Missing '$tool'. Install it first:  sudo apt install -y iproute2 kmod"
        exit 1
    fi
done

# ---------------------------------------------------------------- 1. machine info
OS_NAME=$(. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-unknown}")
KERNEL=$(uname -r)
ARCH=$(uname -m)
if grep -qi microsoft /proc/version 2>/dev/null; then IS_WSL="yes"; else IS_WSL="no"; fi
WSL_VERSION="n/a"
if [ "$IS_WSL" = "yes" ]; then
    WSL_VERSION=""
    for exe in /mnt/c/Windows/System32/wsl.exe "$(command -v wsl.exe 2>/dev/null)"; do
        if [ -n "$exe" ] && [ -x "$exe" ]; then
            # wsl.exe prints UTF-16 in the Windows display language; keep only the number.
            WSL_VERSION=$("$exe" --version 2>/dev/null | tr -d '\000\r' | head -1 \
                          | grep -oE '[0-9]+(\.[0-9]+){2,3}' | head -1)
            [ -n "$WSL_VERSION" ] && break
        fi
    done
    [ -z "$WSL_VERSION" ] && WSL_VERSION="unknown (run 'wsl --version' in PowerShell)"
fi

# ---------------------------------------------------------------- 2. hardware
CPUS=$(nproc)
requirement "cpu cores" ">= $REC_CPUS (min $MIN_CPUS)" "$CPUS" \
    "$(grade "$CPUS" "$MIN_CPUS" "$REC_CPUS")" "set processors= in .wslconfig"

MEM_GB=$(awk '/MemTotal/ {printf "%.1f", $2/1024/1024}' /proc/meminfo)
requirement "memory" ">= ${REC_MEM_GB} GB (min $MIN_MEM_GB)" "$MEM_GB GB" \
    "$(grade "$MEM_GB" "$MIN_MEM_GB" "$REC_MEM_GB")" "set memory= in .wslconfig"

if [ "$ARCH" = "x86_64" ]; then
    requirement "cpu architecture" "x86_64" "$ARCH" PASS
else
    requirement "cpu architecture" "x86_64" "$ARCH" WARN \
        "not x86_64 (e.g. Apple Silicon VM); the image builds, but check 100 Mbps throughput later"
fi

# ---------------------------------------------------------------- 3. docker + host tools
DOCKER_ROOT=/var/lib/docker
if ! command -v docker >/dev/null 2>&1; then
    requirement "docker engine" "running" "not installed" FAIL "install Docker Engine inside WSL"
elif DOCKER_VERSION=$(docker info --format '{{.ServerVersion}}' 2>/dev/null) && [ -n "$DOCKER_VERSION" ]; then
    requirement "docker engine" "running" "$DOCKER_VERSION" PASS
    DOCKER_ROOT=$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || echo /var/lib/docker)
else
    requirement "docker engine" "running" "daemon not running" FAIL "sudo service docker start"
fi

if [ "$REAL_USER" = "root" ]; then
    requirement "docker without sudo" "in docker group" "running as root" PASS
elif id -nG "$REAL_USER" 2>/dev/null | tr ' ' '\n' | grep -qx docker; then
    requirement "docker without sudo" "in docker group" "yes ($REAL_USER)" PASS
else
    requirement "docker without sudo" "in docker group" "no ($REAL_USER)" WARN \
        "sudo usermod -aG docker $REAL_USER, then reopen the terminal"
fi

DISK_PATH=$DOCKER_ROOT
[ -d "$DISK_PATH" ] || DISK_PATH=/
DISK_GB=$(df -P -BG "$DISK_PATH" 2>/dev/null | awk 'NR == 2 {gsub("G", "", $4); print $4}')
DISK_GB=${DISK_GB:-0}
requirement "free disk (docker data)" ">= $REC_DISK_GB GB (min $MIN_DISK_GB)" "$DISK_GB GB" \
    "$(grade "$DISK_GB" "$MIN_DISK_GB" "$REC_DISK_GB")" "free up space on the WSL disk"

MISSING_TOOLS=""
for tool in make git; do
    command -v "$tool" >/dev/null 2>&1 || MISSING_TOOLS+="$tool "
done
if [ -z "$MISSING_TOOLS" ]; then
    requirement "host tools (make, git)" "installed" "ok" PASS
else
    requirement "host tools (make, git)" "installed" "missing: $MISSING_TOOLS" FAIL \
        "sudo apt install -y $MISSING_TOOLS"
fi

if [ "$IS_WSL" = "yes" ]; then
    # Ubuntu's own NTP client fights WSL's Hyper-V time sync and can step the
    # clock by seconds. The experiments use the monotonic clock, but ping
    # timestamps and logs use the wall clock.
    if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet systemd-timesyncd 2>/dev/null; then
        requirement "wsl clock sync" "Hyper-V sync only" "timesyncd also active" WARN \
            "sudo systemctl disable --now systemd-timesyncd"
    else
        requirement "wsl clock sync" "Hyper-V sync only" "ok" PASS
    fi
fi

# ---------------------------------------------------------------- 4. kernel config + modules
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

# ---------------------------------------------------------------- 5. kernel functional tests
# Build a throw-away namespace with one veth pair and attach every qdisc the
# experiment uses, with the same parameters the experiment uses.
FUNC_TESTS=(netns_veth htb_rate rate_change pfifo red codel codel_change netem offload_off)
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
        FUNC[offload_off]="skip (ethtool is not on the host; it is in the container)"
    fi
else
    FUNC[netns_veth]="FAIL"
fi

FAILED_TESTS=""
for t in "${FUNC_TESTS[@]}"; do
    [ "${FUNC[$t]:-FAIL}" = "FAIL" ] && FAILED_TESTS+="$t "
done
if [ -z "$FAILED_TESTS" ]; then
    requirement "kernel traffic control" "all qdiscs work" "all working" PASS
else
    requirement "kernel traffic control" "all qdiscs work" "failed: $FAILED_TESTS" FAIL \
        "this kernel cannot run the experiment; use an Ubuntu 22.04 VM instead"
fi

if [ "${MOD[openvswitch]}" = "ok" ] || [ "${MOD[openvswitch]}" = "builtin" ]; then
    OVS_KERNEL="yes"
    requirement "open vswitch module" "available" "yes" PASS
else
    OVS_KERNEL="no"
    requirement "open vswitch module" "available" "no" WARN \
        "OVS can still run in userspace mode: add DATAPATH=user to every make command"
fi

# ---------------------------------------------------------------- 6. verdict
if [ "$N_FAIL" -gt 0 ]; then
    VERDICT="NOT READY: $N_FAIL requirement(s) failed, see hints below."
elif [ "$OVS_KERNEL" = "yes" ]; then
    VERDICT="READY (path A): kernel datapath; use the make commands as they are."
else
    VERDICT="READY (path B): no OVS kernel module; add DATAPATH=user to make commands."
fi
[ "$N_FAIL" -eq 0 ] && [ "$N_WARN" -gt 0 ] && VERDICT+=" ($N_WARN warning(s))"

# ---------------------------------------------------------------- 7. report
{
    echo "----- BEGIN CHECK_HOST REPORT -----"
    echo "date    : $(date '+%Y-%m-%d %H:%M %Z')"
    echo "os      : $OS_NAME"
    echo "kernel  : $KERNEL"
    echo "wsl     : $IS_WSL ($WSL_VERSION)"
    echo
    printf '  %-25s %-24s %-22s %s\n' "requirement" "needed" "this machine" "status"
    printf '%s\n' "${REQ_ROWS[@]}"
    echo
    echo "kernel details (config / modprobe):"
    for entry in "${CHECKS[@]}"; do
        read -r name _ _ <<<"$entry"
        printf "  %-12s config=%-2s modprobe=%s\n" "$name" "${KCFG[$name]}" "${MOD[$name]}"
    done
    echo "functional tests:"
    for t in "${FUNC_TESTS[@]}"; do
        printf "  %-13s %s\n" "$t" "${FUNC[$t]:-not run}"
    done
    echo
    echo "verdict : $VERDICT"
    if [ "${#HINTS[@]}" -gt 0 ]; then
        echo "hints   :"
        printf '%s\n' "${HINTS[@]}"
    fi
    echo "----- END CHECK_HOST REPORT -----"
} | tee "$REPORT_FILE"

echo
echo "Saved to $REPORT_FILE - paste the whole block above to the team."
[ "$N_FAIL" -eq 0 ]
