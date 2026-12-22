# Reproducing Proportional Tail Purge and Purge + Cap

## 1. Environment and prerequisites

The original experiments used Ubuntu 24.04.3 LTS on ARM64, Linux 6.8.0-146-generic, Docker, Mininet, and Open vSwitch (OVS). The reproduction workflow also completed both isolated tests and all twelve experimental runs on Linux 6.8.0-151-generic.

Run all commands on a Linux experiment host or Ubuntu VM. Install and start Docker Engine first. The account must have access to Docker and sudo. Custom queue disciplines must be compiled using the headers and Module.symvers of the running host kernel. Other kernel versions may require source changes.

```bash
git clone --branch purge --single-branch https://github.com/Elainechen14/sdnfv-finalproject.git
cd sdnfv-finalproject

uname -r
sudo apt update
sudo apt install -y build-essential "linux-headers-$(uname -r)" iproute2 kmod python3

make check
make build
make smoke
make topotest
make bottlenecktest
```

If the host check reports Path B, use `DATAPATH=user` for subsequent topology and experiment commands, or export it in the shell with `export DATAPATH=user`.

## 2. Compile and load the custom modules

```bash
bash scripts/build_purge_modules.sh
```

This builds and loads the two experimental qdiscs:

- `codel_purge` from `kernel/codel_purge_prototype/`.
- `codel_purge_cap` from `kernel/codel_purge_cap/`.

Before compiling, the build workflow should clean the generated module files for the running kernel. If the host kernel has been updated and an older script reuses existing build artifacts, run:

```bash
make -C "/lib/modules/$(uname -r)/build" M="$PWD/kernel/codel_purge_prototype" clean
make -C "/lib/modules/$(uname -r)/build" M="$PWD/kernel/codel_purge_cap" clean
bash scripts/build_purge_modules.sh
```

Check that both modules are loaded:

```bash
lsmod | grep sch_codel_purge
```

The build script reloads the experimental modules. Stop any experiments using them before rebuilding.

## 3. Verify the queue mechanisms

Run both isolated tests:

```bash
bash scripts/verify_purge.sh all
```

The expected result is:

```text
PASS: purge isolated queue test
PASS: cap isolated queue test
```

Individual tests can also be executed:

```bash
bash scripts/verify_purge.sh purge
bash scripts/verify_purge.sh cap
```

The Purge test generates a numbered UDP burst, changes the link from 2 Mbps to 1 Mbps, and sends a new batch after the rate-change notification. It checks that the missing old packets form a contiguous tail, that the new batch is received, and that the snapshot, purge, and qdisc drop counts agree.

The Cap test adds continued traffic during the temporary admission limit. It checks that the cap is active, the scheduled old tail is removed, the backlog after removal does not exceed the cap, the cap expires at or after the deadline, and the total drop count matches the sum of purge drops and admission rejections.

The isolated tests use an elevated CoDel target to isolate the experimental mechanisms. The formal experiments configure the original CoDel target and interval.

## 4. Reproduce all twelve experimental runs

After completing the environment checks in Section 1, run the full workflow:

```bash
bash scripts/reproduce_purge.sh
```

The script builds the modules, verifies both mechanisms, runs nine comparison experiments followed by three Cap experiments, archives the raw data, and generates the comparison plots. Each run lasts 60 seconds, so the complete workflow takes approximately 12–15 minutes or longer, depending on the host.

Each invocation creates a new timestamped directory under the repository:

```text
results/purge_cap/purge_cap_YYYYMMDD-HHMMSS/
```

This directory contains the complete batch logs, both raw-data archives, per-test verification logs, and the figures and CSV files in its `figures/` subdirectory. The runner also retains its standard per-run directories under `results/raw/`.

To run the two batches separately:

```bash
bash run_codel_comparison.sh
bash run_cap_three.sh
```

| Setting | Single-run command |
| --- | --- |
| Original CoDel | `make run AQM=codel BUFFER=830 SCALE=0.2 PURGE=0` |
| Purge off | `make run AQM=codel_purge BUFFER=830 SCALE=0.2 PURGE=0` |
| Purge only | `make run AQM=codel_purge BUFFER=830 SCALE=0.2 PURGE=1` |
| Purge + Cap | `make run AQM=codel_purge_cap BUFFER=830 SCALE=0.2 PURGE=0` |

In the last command, the AQM selection activates the Cap-specific ARM and COMMIT notifications. The PURGE variable controls the earlier module's notification path.

The four settings each run three times. Every run uses:

- Six rate stages: 100, 10, 1, 50, 1, and 100 Mbps.
- A rate-stage duration of 10 seconds.
- Four long-lived TCP CUBIC flows.
- A CoDel target of 5 ms and interval of 100 ms.
- A queue limit of 830 packets.
- Queue sampling at approximately 100 ms intervals.
- A Cap minimum of 1,514 bytes and a 500 ms hold after tail removal.

The scripts print the paths of their generated archives. When invoked by the full reproduction script, both archives are placed in the timestamped result directory. When invoked individually, they default to `results/purge_cap/`:

- `codel-comparison.XXXXXX.tar.gz`
- `codel-cap-three.XXXXXX.tar.gz`

Each archive contains the run directory manifest, original queue and rate-change samples, iperf3 receiver data, TCP counters, and relevant kernel logs.

## 5. Generate the figures

The full workflow generates the figures automatically. To generate them separately, substitute the actual archive names in the command below:

```bash
batch="results/purge_cap/purge_cap_YYYYMMDD-HHMMSS"
python3 analysis/plot_full_comparison.py \
    "$batch/codel-comparison.XXXXXX.tar.gz" \
    "$batch/codel-cap-three.XXXXXX.tar.gz" \
    --out "$batch/figures"
```

This command requires only the Python 3 standard library and can run on Linux or macOS.

The output contains:

- Three SVG figures covering the 100-to-10, 10-to-1, and 50-to-1 Mbps rate drops.
- Four panels per figure showing runs 1, 2, and 3, followed by the mean of the three runs.
- CSV files containing the interpolated mean delay curves.
- `delay-over-100ms.csv` with 36 per-event observations.
- `transport.csv` with 12 per-run observations of receiver goodput, TCP retransmissions, and TCP timeouts.

The horizontal axis represents elapsed time after a rate drop. The vertical axis represents estimated queueing delay in milliseconds, calculated as eight times the backlog in bytes divided by the current link rate in bits per second, converted to milliseconds. The mean curves use linear interpolation on a shared 0.1-second grid within the sampled range. Time above 100 ms is estimated from successive queue samples. Receiver goodput is the sum of the four iperf3 receiver rates, and TCP retransmission and timeout counts are obtained from counter differences.

## 6. Interpretation and reproducibility

Original CoDel provides the system baseline. Purge off and Purge only use the same custom module, allowing the effect of proportional tail removal to be examined separately. Purge + Cap adds a temporary admission limit and was collected in a subsequent batch. Run numbers indicate repeated observations, and the Cap runs are not matched experimental blocks with the earlier three settings.

The procedure reproduces the experimental configuration, measurements, and plot format. Numerical results may vary because the queue state, TCP congestion window, and packet arrival timing vary between runs. Exact reproduction of the reported figures requires the original archived run data.
