#!/usr/bin/env bash
# Starts Open vSwitch inside the container, then runs the given command.
#
# The daemons are started by hand instead of `service openvswitch-switch start`
# because that script refuses to start when it cannot load the kernel module,
# and the module lives on the host (make modules loads it there).
set -e

OVS_RUN=/var/run/openvswitch
OVS_DB=/etc/openvswitch/conf.db
mkdir -p "$OVS_RUN" /var/log/openvswitch

if [ ! -f "$OVS_DB" ]; then
    ovsdb-tool create "$OVS_DB" /usr/share/openvswitch/vswitch.ovsschema
fi

# -vconsole:warn keeps the INFO chatter in /var/log/openvswitch/ only.
ovsdb-server "$OVS_DB" \
    --remote="punix:$OVS_RUN/db.sock" \
    --remote=db:Open_vSwitch,Open_vSwitch,manager_options \
    -vconsole:warn --pidfile --detach --log-file
ovs-vsctl --no-wait init
ovs-vswitchd -vconsole:warn --pidfile --detach --log-file

if [ -d /sys/module/openvswitch ]; then
    echo "[entrypoint] Open vSwitch running (kernel datapath available)"
else
    echo "[entrypoint] Open vSwitch running (no kernel module: only datapath=user works)"
fi

# Remove leftovers from a previous Mininet run that crashed.
mn -c >/dev/null 2>&1 || true

exec "$@"
