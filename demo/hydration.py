"""Build the first checkpoint for an existing journal in a cancellable process."""
import os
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
