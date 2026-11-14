"""Helpers shared by the experiment scripts: paths, controller process, ownership."""
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
RESULTS_DIR = REPO / "results" / "raw"
STATE_DIR = Path(os.environ.get("SDNFV_STATE_DIR", "/run/sdnfv"))
CONTROLLER_APP = REPO / "controller" / "app.py"
CONTROLLER_PORT = 6653
DATAPATH = os.environ.get("DATAPATH", "kernel")      # kernel | user
IMAGE = os.environ.get("IMAGE", "unknown")           # set by the Makefile


def new_run_dir(*parts):
    """results/raw/<part>/<part>/.../<local time>/ (results/raw is git-ignored).

    Experiments:  results/raw/fig7/codel-830/20261114-194355/
    Tests:        results/raw/tests/topotest/20261114-194355/
    The Makefile mounts the host's /etc/localtime, so the time is local time.
    """
    run_dir = RESULTS_DIR.joinpath(*parts, f"{datetime.now():%Y%m%d-%H%M%S}")
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def wait_for_listen(port, timeout):
    """True once something listens on TCP `port` (checked with ss)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        out = subprocess.run(["ss", "-ltnH", f"sport = :{port}"],
                             capture_output=True, text=True).stdout
        if out.strip():
            return True
        time.sleep(0.25)
    return False


def start_controller(run_dir, poll_interval=0.2):
    """Start controller/app.py with osken-manager; its log and CSV go to run_dir."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    (STATE_DIR / "topology.json").unlink(missing_ok=True)    # never reuse an old run's state
    env = dict(os.environ,
               SDNFV_RUN_DIR=str(run_dir),
               SDNFV_STATE_DIR=str(STATE_DIR),
               SDNFV_POLL_INTERVAL=str(poll_interval))
    log = open(run_dir / "controller.log", "w")
    proc = subprocess.Popen(
        ["osken-manager", "--ofp-tcp-listen-port", str(CONTROLLER_PORT), str(CONTROLLER_APP)],
        stdout=log, stderr=subprocess.STDOUT, env=env)
    if not wait_for_listen(CONTROLLER_PORT, 20):
        proc.terminate()
        raise RuntimeError(f"controller did not start; see {run_dir / 'controller.log'}")
    return proc


def stop_controller(proc):
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def fix_ownership(path):
    """Files written in the container belong to root; hand them back to the WSL user."""
    uid, gid = os.environ.get("HOST_UID"), os.environ.get("HOST_GID")
    if not uid or not gid:
        return
    for root, dirs, files in os.walk(path):
        for name in [root] + [os.path.join(root, n) for n in dirs + files]:
            try:
                os.chown(name, int(uid), int(gid))
            except OSError:
                pass
    # also the parent folders created on the way (results/, results/raw/)
    for parent in Path(path).parents:
        if parent == REPO:
            break
        try:
            os.chown(parent, int(uid), int(gid))
        except OSError:
            pass
