"""Route foreground terminal interrupts to the same orderly shutdown as the UI."""
from contextlib import contextmanager, ExitStack
import os
import shutil
import signal
import subprocess
import sys
import threading


def isolated_process():
    """A child finishes its current database operation when the presenter presses Ctrl+C."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _windows_keys(stop, cleanup):
    import msvcrt
    if sys.stdin is None:
        return
    if sys.stdin.isatty():
        # Native Windows handles Ctrl+C/Break as signals. Ctrl+Z is a key.
        def read_console():
            while not stop.wait(.05):
                if msvcrt.kbhit() and msvcrt.getwch() in ("\x03", "\x1a"):
                    stop.set()
        threading.Thread(target=read_console, name="console-keys", daemon=True).start()
        return
    # mintty presents a pipe to Windows Python and a terminal to MSYS stty.
    # Deliver the two control bytes directly, then restore the original tty.
    stty = shutil.which("stty") if os.getenv("MSYSTEM") else None
    if not stty:
        return
    opts = {"stderr": subprocess.DEVNULL, "timeout": 3}
    mode = subprocess.run([stty, "-g"], stdout=subprocess.PIPE, **opts)
    if mode.returncode or not mode.stdout.strip():
        return
    cleanup.callback(subprocess.run, [stty, mode.stdout.decode("ascii").strip()], **opts)
    if subprocess.run([stty, "-icanon", "min", "1", "time", "0", "intr", "undef",
                       "susp", "undef"], **opts).returncode:
        return
    fd = sys.stdin.fileno()
    cleanup.callback(msvcrt.setmode, fd, msvcrt.setmode(fd, os.O_BINARY))

    def read_mintty():
        while not stop.is_set():
            try:
                key = os.read(fd, 1)
            except OSError:
                return
            if not key:
                return
            if key in (b"\x03", b"\x1a"):
                stop.set()
                return
    threading.Thread(target=read_mintty, name="mintty-keys", daemon=True).start()


@contextmanager
def stop_keys(stop):
    # A second interrupt may arrive while Event.set() already holds its lock.
    # Keep Python signal handlers lock-free, including during shutdown.
    interrupted = False

    def signal_stop(*_):
        nonlocal interrupted
        interrupted = True

    def forward_signal():
        while not stop.wait(.05):
            if interrupted:
                stop.set()
                return

    with ExitStack() as cleanup:
        cleanup.callback(stop.set)
        threading.Thread(target=forward_signal, name="stop-signal", daemon=True).start()
        for name in ("SIGINT", "SIGBREAK", "SIGTSTP", "SIGTERM"):
            sig = getattr(signal, name, None)
            if sig is not None:
                cleanup.callback(signal.signal, sig, signal.signal(sig, signal_stop))
        if os.name == "nt":
            _windows_keys(stop, cleanup)
        yield
