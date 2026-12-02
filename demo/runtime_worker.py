"""One supervised process owns the presenter's NEDB handle and SQL connections."""
from multiprocessing import get_context, parent_process
from multiprocessing.connection import wait
from multiprocessing.managers import BaseManager
import os
from queue import Empty
import signal
from threading import Thread
import time


def _initialize(stop, events):
    global _stop, _events
    _stop, _events = stop, events
    for name in ("SIGINT", "SIGBREAK", "SIGTSTP"):
        sig = getattr(signal, name, None)
        if sig is not None:
            signal.signal(sig, signal.SIG_IGN)
    parent = parent_process()

    def watch_parent():
        wait([parent.sentinel])
        os._exit(1)

    Thread(target=watch_parent, name="launcher-lifetime", daemon=True).start()


def _open(path, tick, dsn, fresh=False):
    from .server import Runtime
    from .store import Store
    return Runtime(path, tick, _events.put, _stop, Store(dsn, stop=_stop), fresh=fresh)


class RuntimeManager(BaseManager):
    pass


RuntimeManager.register("open_runtime", callable=_open,
                        exposed=("action", "status", "progress", "finish", "identity"))


class StopFlag:
    """A single parent writes this byte. A wedged child cannot hold a stop lock."""
    def __init__(self, ctx):
        self.value = ctx.RawValue("B", 0)

    def set(self):
        self.value.value = 1

    def is_set(self):
        return bool(self.value.value)

    def wait(self, seconds):
        if not self.is_set():
            time.sleep(seconds)
        return self.is_set()


class Worker:
    def __init__(self):
        ctx = get_context("spawn")
        # The POSIX resource tracker also inherits the foreground process group.
        # It must keep running when a presenter types the terminal suspend key.
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTSTP}) if os.name == "posix" else None
        try:
            self.stop = StopFlag(ctx)
            self.events = ctx.Queue()
            self.manager = RuntimeManager(ctx=ctx, address=None if os.name == "nt" else ("127.0.0.1", 0))
            self.manager.start(initializer=_initialize, initargs=(self.stop, self.events))
        finally:
            if mask is not None:
                signal.pthread_sigmask(signal.SIG_SETMASK, mask)

    def report_stages(self, report):
        while True:
            try:
                stage = self.events.get_nowait()
            except Empty:
                return
            report(stage)

    def close(self, runtime, path, report):
        self.stop.set()
        clean = False
        def finish():
            nonlocal clean
            if runtime is not None:
                try:
                    runtime.finish()
                    clean = True
                except (EOFError, OSError):
                    pass

        closer = Thread(target=finish, name="close-fleet-worker", daemon=True)
        closer.start()
        process = self.manager._process
        deadline = time.monotonic() + 6
        def closing_stage(stage):
            nonlocal deadline
            if stage.startswith("Saving NEDB hydration checkpoint"):
                deadline = time.monotonic() + 190
            report(stage)

        while closer.is_alive() and process.is_alive() and time.monotonic() < deadline:
            self.report_stages(closing_stage)
            closer.join(.1)
        self.report_stages(report)
        if clean:
            self.manager.shutdown()
        else:
            if process.is_alive():
                if runtime is None:
                    report("Startup cancelled before the fleet was ready.")
                else:
                    report("Fleet worker stopped responding. Closing it and preserving the journal for restart recovery.")
                process.terminate()
                process.join(1)
                if process.is_alive():
                    process.kill()
                    process.join()
            self.manager.shutdown.cancel()
            if runtime is not None:
                from .hydration import checkpoint_after_stop
                report("Checking the last sealed NEDB checkpoint")
                helper = get_context("spawn").Process(target=checkpoint_after_stop, args=(path, self.events))
                helper.start()
                until = time.monotonic() + 190
                while helper.is_alive() and time.monotonic() < until:
                    self.report_stages(report)
                    helper.join(.1)
                if helper.is_alive():
                    helper.kill()
                    helper.join()
                self.report_stages(report)
                if helper.exitcode:
                    report("Checkpoint could not be confirmed. Restart recovery will use the sealed journal.")
                helper.close()
        self.events.close()
