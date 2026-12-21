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
| `make run` | Run one experiment (see Running Experiments) |
| `make fig7` | Run all six Fig. 7 experiments: pfifo / red / codel x 830 / 10 packets (about 35 min) |
| `make sweep-codel-interval` | Run each interval in the CoDel sweep config (about 75 min with the current 15 values) |
| `make plot` | Draw `results/fig7/fig7.png` and its tables from the latest Fig. 7 runs |
| `make plot-codel-interval` | Plot completed CoDel interval sweep runs |
| `make topo` | Open the Mininet CLI on the experiment topology |
| `make shell` | Start a new container and open a shell |
| `make attach` | Open another shell in the same container (e.g. controller in one, Mininet in the other) |
| `make modules` | Load the kernel modules (the targets above do this automatically) |

`/work` inside the container is this repo folder, so code edited in WSL is visible in the container immediately, with no rebuild needed. Outputs are written to `results/raw/` (not tracked by git), one folder per run named after its start time in your local time zone:

```
results/raw/
  fig7/                  scenario (the config's name)
    codel-830/           AQM and buffer size
      20261114-194355/   one run
  fig7-quick/ ...        runs with SCALE (kept apart, so make plot never mixes them in)
  tests/                 topotest, bottlenecktest and topo runs
```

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
- `experiment/topo.py` writes the topology details (router PID, interface names, switch ports) to `/run/sdnfv/topology.json` inside the container for the controller and the other scripts.

## Running Experiments

```bash
make run AQM=codel BUFFER=830            # one 300 s Fig. 7 run
make run AQM=pfifo SCALE=0.2             # quick trial: every segment 5x shorter
make fig7                                # all six Fig. 7 runs, one after another
```

For separate CoDel interval comparison runs, edit `codel_interval_schedule_ms` in `experiment/configs/fig7.yaml`, then run:

```bash
make sweep-codel-interval
# For a quicker trial: make sweep-codel-interval SCALE=0.2
```

Each listed interval runs the existing link-rate `schedule` as a separate experiment. Results are saved independently, with the interval recorded in each run's `config.json`. To plot completed runs, use `make plot-codel-interval`; it writes summary, per-segment, network-outcome, RTT, and RTT-throughput tradeoff charts under `results/<name>/`. The charts cover throughput, queueing delay by rate segment, qdisc drops, TCP retransmissions, timeouts, ping loss, and end-to-end RTT percentiles. Run-level and per-segment values are also written to `codel_interval_sweep.csv` and `codel_interval_sweep_segments.csv`. Use `PLOT_NAME=fig7-quick` for runs created with `SCALE`, or `BUFFER=10` if the sweep used a non-default buffer.

| Option | Meaning | Default |
|---|---|---|
| `CONFIG` | Scenario file in `experiment/configs/` | `fig7.yaml` (rate changes every 50 s) |
| `AQM` | `pfifo` (Tail Drop), `red`, or `codel` | from the config |
| `BUFFER` | Buffer size in packets | from the config (830) |
| `SCALE` | Multiply every segment length (e.g. `0.2` for a quick trial) | `1` |

Each run writes `results/raw/<name>/<aqm>-<buffer>/<time>/` and prints a per-segment summary at the end:

| File | Content |
|---|---|
| `queue.csv` | Bottleneck queue every 100 ms: bytes sent, backlog, drops, queueing delay (backlog / rate), CoDel and RED counters |
| `port_stats.csv` | Port statistics from the controller every 200 ms, with the switch's own clock (`uptime`); the bottleneck output rate seen by SDN |
| `ping.txt` | Ping probe h5 -> r1 every 100 ms (`-D` timestamps) |
| `events.csv` | Real times of the rate changes and the rate tc reports afterwards |
| `iperf_h1.json` ... `iperf_h4.json` | Per-flow iperf3 results, one interval per second |
| `summary.csv` | Per segment: median and 95th-percentile delay, throughput measured at the router and by the controller, utilization, transferred MB |
| `config.json`, `meta.json` | Settings used; git commit, kernel, image, start and end time |
| `clock.csv` | Monotonic vs wall clock every 0.5 s (all times in a run are monotonic; see below) |
| `tcp_counters.json`, `qdisc_final.json`, `controller.log` | Retransmits and timeouts, final qdisc counters, controller log |

`make plot` uses the newest finished run (one with `summary.csv`) of every AQM and buffer size in `results/raw/fig7/` and writes `results/fig7/`: `fig7.png` (link rate; queueing delay 0-10 s and 0-1 s like the paper's Fig. 7A/7B; cumulative data like Fig. 7C), `segments.csv` (every run's per-segment numbers) and `totals.csv` (total data per run and the run folder it came from). Unlike `results/raw/`, `results/fig7/` is tracked by git.

All timestamps in a run (`queue.csv`, `port_stats.csv`, `events.csv`) use the monotonic clock, shared by the runner, the monitor and the controller. The wall clock is not used because WSL2 can step it by seconds during a run; `make check` warns if Ubuntu's `systemd-timesyncd` is fighting WSL's own time sync.

## Repository Layout

```
docker/       Dockerfile, entrypoint.sh (starts OVS), requirements.txt (pinned versions)
analysis/     plot_fig7.py (Fig. 7 figure and tables)
scripts/      check_host.sh (host requirements check), smoke_test.sh (in-container test)
controller/   app.py (experiment controller: forwarding and port statistics),
              l2_switch.py (minimal switch used by the smoke test)
experiment/   run.py (one experiment), configs/fig7.yaml (scenario), topo.py (topology),
              bottleneck.py (HTB + AQM on rtr-eth1), traffic.py (iperf3),
              monitor.py (queue and rate measurements), common.py (shared helpers),
              topo_test.py, bottleneck_test.py (acceptance tests)
```
