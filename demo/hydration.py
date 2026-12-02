"""Build the first checkpoint for an existing journal in a cancellable process."""
import json
import os
import time
from pathlib import Path
import subprocess
import sys
import threading

from .terminal import isolated_process


def first_checkpoint(path, stop):
    # No application writer starts until this process has released NEDB's lock.
    with subprocess.Popen([sys.executable, "-m", "demo.hydration", str(path)],
                          stdin=subprocess.PIPE, **isolated_process()) as child:
        while child.poll() is None:
            if stop.wait(.1):
                child.terminate()
                child.wait()
                raise InterruptedError("Stopped building the first checkpoint")
        if child.returncode:
            raise RuntimeError(f"NEDB checkpoint builder exited with status {child.returncode}")


def save_checkpoint(core, checkpoint, report):
    seq, head = core.seq(), core.head()
    prefix = b"NEDB-LIVE-1\x00\x00"
    expected = ('{"seq":' + str(seq) + ',"head":' + json.dumps(head) + ',').encode()
    def current():
        try:
            with checkpoint.open("rb") as f:
                header = f.read(len(prefix) + 64 + len(expected))
            return header.startswith(prefix) and header[len(prefix)+64:] == expected
        except (FileNotFoundError, PermissionError):
            return False

    if current():
        report(f"Checkpoint already current at native sequence {seq:,}.")
        return
    report(f"Saving NEDB hydration checkpoint at native sequence {seq:,}")
    if not core.request_hydration_checkpoint():
        report("NEDB did not accept the checkpoint request. The sealed journal remains on disk.")
        return
    deadline = time.monotonic() + 180
    while not current():
        if time.monotonic() >= deadline:
            report("Checkpoint save unconfirmed. The sealed journal can be reopened.")
            return
        time.sleep(.1)
    report(f"Checkpoint saved at native sequence {seq:,}.")


def checkpoint_after_stop(path, events):
    """A stopped writer has released its lock. Reopen only a clean native store."""
    from nedb import _native
    path = Path(path)
    if any((path / name).exists() for name in (".edgesim-appending", ".edgesim-resetting")):
        events.put("Checkpoint deferred. The old journal retains its interrupted-write marker.")
        return
    if os.getenv("NITRO_NEDB_HYDRATION", "true").lower() != "true":
        events.put("Hydration checkpoints are disabled.")
        return
    os.environ["NITRO_NEDB_HYDRATION"] = "true"
    os.environ["NEDB_FLUSH_MS"] = "off"
    core = _native.NedbCore.open(str(path))
    try:
        save_checkpoint(core, path / "checkpoints" / "native-live-v1.bin", events.put)
    finally:
        del core


if __name__ == "__main__":
    from nedb import _native
    def parent_closed():
        # The pipe also closes if the launcher dies. Only derived caches are
        # being built, and NEDB publishes a completed checkpoint by rename.
        if not os.read(sys.stdin.fileno(), 1):
            os._exit(1)
    threading.Thread(target=parent_closed, daemon=True).start()
    core = _native.NedbCore.open(sys.argv[1])
    core.flush()
