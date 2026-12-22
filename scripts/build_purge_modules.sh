#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

[[ $(uname -s) == Linux ]] || { echo "Run on the Linux experiment host." >&2; exit 1; }
kernel_build="/lib/modules/$(uname -r)/build"
[[ -r "$kernel_build/Makefile" && -r "$kernel_build/Module.symvers" ]] || {
    echo "Install build-essential and linux-headers-$(uname -r) first." >&2
    exit 1
}
sudo -v
make modules
for directory in kernel/codel_purge_prototype kernel/codel_purge_cap; do
    make -C "$kernel_build" M="$PWD/$directory" clean
    make -C "$kernel_build" M="$PWD/$directory" modules
done

# Reload only our experimental modules so the tests use the newly built files.
# rmmod fails if a module is still in use. Stop in that case.
for module in sch_codel_purge sch_codel_purge_cap; do
    if grep -q "^$module " /proc/modules; then
        sudo rmmod "$module"
    fi
done
sudo insmod "$PWD/kernel/codel_purge_prototype/sch_codel_purge.ko"
sudo insmod "$PWD/kernel/codel_purge_cap/sch_codel_purge_cap.ko"
grep -E '^sch_codel_purge(_cap)? ' /proc/modules
