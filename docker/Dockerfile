# Experiment environment for the CoDel Fig. 7 reproduction.
#
# Everything in user space is pinned here so every team member gets the same
# tools. The kernel (Open vSwitch datapath, HTB / CoDel / RED / netem qdiscs)
# always comes from the host; check it with `make check`.
#
# Build from the repo root:  make build

ARG BASE_IMAGE=ubuntu:22.04
FROM ${BASE_IMAGE}

ARG DEBIAN_FRONTEND=noninteractive
ARG MININET_REF=2.3.1b4

RUN apt-get update && apt-get install -y --no-install-recommends \
        openvswitch-switch \
        iproute2 iputils-ping net-tools ethtool kmod procps psmisc \
        iperf3 tcpdump telnet \
        python3 python3-pip python3-dev python3-setuptools \
        python3-numpy python3-pandas python3-matplotlib python3-yaml \
        git make gcc libc6-dev ca-certificates less \
    && rm -rf /var/lib/apt/lists/*

# Mininet core only: the mnexec helper plus the Python package and `mn`.
RUN git clone --depth 1 --branch "${MININET_REF}" https://github.com/mininet/mininet.git /opt/mininet \
    && cd /opt/mininet \
    && make PYTHON=python3 mnexec \
    && install -m 0755 mnexec /usr/bin/mnexec \
    && python3 -m pip install --no-cache-dir . \
    && mn --version

# os-ken 3.1.1 is the last release that still ships `osken-manager`
# (4.x dropped it). All Python dependencies are pinned in requirements.txt.
COPY docker/requirements.txt /tmp/requirements.txt
RUN python3 -m pip install --no-cache-dir -r /tmp/requirements.txt \
    && osken-manager --version

COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod 0755 /usr/local/bin/entrypoint.sh

WORKDIR /work
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["bash"]
