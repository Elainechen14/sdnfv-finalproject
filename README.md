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
| `make shell` | Start a new container and open a shell |
| `make attach` | Open another shell in the same container (e.g. controller in one, Mininet in the other) |
| `make modules` | Load the kernel modules (`smoke` and `shell` do this automatically) |

`/work` inside the container is this repo folder, so code edited in WSL is visible in the container immediately, with no rebuild needed.

## Repository Layout

```
docker/       Dockerfile, entrypoint.sh (starts OVS), requirements.txt (pinned versions)
scripts/      check_host.sh (host requirements check), smoke_test.sh (in-container test)
controller/   os-ken controller (currently a minimal L2 learning switch)
```