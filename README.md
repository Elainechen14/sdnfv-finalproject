# SDNFV Final Project: Reproducing Fig. 7 of the CoDel Paper

This project reproduces Fig. 7 of Nichols & Jacobson (2012), "Controlling Queue Delay": the link rate changes every 50 seconds, and we compare the queuing delay and cumulative throughput of Tail Drop, RED, and CoDel.

Environment: WSL2 + Docker. The container runs Ubuntu 22.04, Mininet 2.3.1b4, Open vSwitch, and os-ken 3.1.1. All user-space versions are pinned under `docker/`. Kernel features (the OVS datapath and the HTB / CoDel / RED / netem qdiscs) come from your own machine, so every machine must run `make check` once.

## Requirements

- Windows 10/11 with WSL2. First run `wsl --update` in **Windows PowerShell**.
- Ubuntu (22.04 or 24.04) inside WSL, with Docker Engine installed.
- Recommended settings in `C:\Users\<username>\.wslconfig`:
  ```
  [wsl2]
  memory=6GB
  processors=4
  ```
  After editing it, run `wsl --shutdown` in PowerShell and reopen Ubuntu.
- macOS users: use a Windows PC, or an Ubuntu 22.04 VM with Docker Engine installed inside the VM.

## Getting Started

Clone the repo **inside WSL**. Do not use Git for Windows or a folder under `/mnt/c`; both cause line-ending and permission problems.

```bash
git clone <repo-url> ~/projects/sdnfv-finalproject
cd ~/projects/sdnfv-finalproject
make check    # checks hardware, Docker and kernel; should end with READY (path A)
make build    # about 3 to 5 minutes the first time
make smoke    # should end with ALL PASS
```

If `make check` reports **path B** (no OVS kernel module), add `DATAPATH=user` to every command, for example `make smoke DATAPATH=user`.

## Common Commands

| Command | Purpose |
|---|---|
| `make check` | Check whether this machine meets the requirements (once per machine) |
| `make build` | Build the image (rebuild only after changing files under `docker/`) |
| `make smoke` | Smoke test: Mininet, Open vSwitch and os-ken work together |
| `make topotest` | Acceptance test for the experiment topology and controller |
| `make bottlenecktest` | Sanity test for the bottleneck: 100 Mbps capacity, Tail Drop delay plateaus, CoDel and RED (about 4 min; `ARGS=--quick` for about 2 min) |
| `make topo` | Open the Mininet CLI on the experiment topology |
| `make shell` | Start a new container and open a shell |
| `make attach` | Open another shell in the same container (e.g. controller in one, Mininet in the other) |
| `make modules` | Load the kernel modules (the targets above do this automatically) |

`/work` inside the container is this repo folder, so code edited in WSL is visible in the container immediately, with no rebuild needed. Experiment outputs are written to `results/raw/<name>-<time>/` (not tracked by git).

## Experiment Topology

```
h1..h4  iperf3 senders                        r1  iperf3 servers, ping target
h5      ping probe
   |                                           |
   s1 ---- rtr-eth0 [ rtr ] rtr-eth1 --------- s2
           reverse path:     forward bottleneck:
           netem 100 ms      HTB + AQM
```

- Left subnet `10.0.1.0/24` (h1..h5 = .1 to .5, rtr = .254); right subnet `10.0.2.0/24` (r1 = .1, rtr = .254).
- The bottleneck is a Linux router, not an OVS port, so it behaves the same with the kernel and the userspace OVS datapath.
- All reverse traffic leaves `rtr` through `rtr-eth0`, where netem adds 100 ms, so every flow has a 100 ms base RTT.
- The os-ken controller (`controller/app.py`) forwards packets by MAC learning and polls port statistics every 200 ms into `port_stats.csv`. The rx rate of the s2 port facing `rtr` is the bottleneck's output rate.
- `experiment/topo.py` writes the topology details (router PID, interface names, switch ports) to `/run/sdnfv/topology.json` inside the container for the controller and later scripts.

## Repository Layout

```
docker/       Dockerfile, entrypoint.sh (starts OVS), requirements.txt (pinned versions)
scripts/      check_host.sh (host requirements check), smoke_test.sh (in-container test)
controller/   app.py (experiment controller), l2_switch.py (minimal switch used by the smoke test)
experiment/   topo.py (topology), bottleneck.py (HTB + AQM on rtr-eth1), traffic.py (iperf3),
              monitor.py (queue and rate measurements), common.py (shared helpers),
              topo_test.py, bottleneck_test.py (acceptance tests)
```
