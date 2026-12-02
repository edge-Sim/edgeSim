"""Route foreground terminal interrupts to the same orderly shutdown as the UI."""
from contextlib import contextmanager, ExitStack
import os
import shutil
from pathlib import Path
import signal
import subprocess
import sys
import threading


def isolated_process():
    """A child finishes its current database operation when the presenter presses Ctrl+C."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


class StopRequest(threading.Event):
    def __init__(self):
        super().__init__()
        self.source = None
        self._source_lock = threading.Lock()

    def request(self, source):
        with self._source_lock:
            if self.source is None:
                self.source = source
            self.set()


# MSYS understands its controlling terminal even when native Python sees a pipe.
# Consume type-ahead once, then read fresh keystrokes from the terminal itself.
MINTTY_READER = r'''exec 3</dev/tty || exit 1
while IFS= read -rt 0 <&3; do IFS= read -rn1 ignored <&3 || exit 0; done
printf 'ready\n'
while IFS= read -rn1 key <&3; do
    case "$key" in
        $'\003') printf 'Ctrl+C\n'; exit 0 ;;
        $'\032') printf 'Ctrl+Z\n'; exit 0 ;;
    esac
done
'''


def _windows_keys(stop, cleanup):
    import msvcrt
    if sys.stdin is None:
        return
    if sys.stdin.isatty():
        while msvcrt.kbhit():
            msvcrt.getwch()

        def read_console():
            while not stop.wait(.05):
                if msvcrt.kbhit():
                    key = msvcrt.getwch()
                    if key in ("\x03", "\x1a"):
                        stop.request("Windows console " + ("Ctrl+C" if key == "\x03" else "Ctrl+Z"))
                        return
        threading.Thread(target=read_console, name="console-keys", daemon=True).start()
        return

    stty = shutil.which("stty") if os.getenv("MSYSTEM") else None
    if not stty:
        return
    bash = Path(stty).with_name("bash.exe")
    if not bash.is_file():
        return
    opts = {"stderr": subprocess.DEVNULL, "timeout": 3}
    tty = [stty, "-F", "/dev/tty"]
    mode = subprocess.run([*tty, "-g"], stdout=subprocess.PIPE, **opts)
    if mode.returncode or not mode.stdout.strip():
        return
    cleanup.callback(subprocess.run, [*tty, mode.stdout.decode("ascii").strip()], **opts)
    if subprocess.run([*tty, "-icanon", "-echo", "min", "1", "time", "0", "intr", "undef",
                       "susp", "undef"], **opts).returncode:
        return
    helper = subprocess.Popen([str(bash), "--noprofile", "--norc", "-c", MINTTY_READER],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    def close_reader():
        if helper.poll() is None:
            helper.kill()
        helper.wait()
    cleanup.callback(close_reader)

    def read_mintty():
        with helper.stdout as stream:
            for line in stream:
                key = line.strip()
                if key in (b"Ctrl+C", b"Ctrl+Z"):
                    stop.request("Git Bash terminal " + key.decode("ascii"))
                    return
    threading.Thread(target=read_mintty, name="mintty-keys", daemon=True).start()


@contextmanager
def stop_keys(stop, *, terminal_keys=True):
    # A second interrupt may arrive while Event.set() already holds its lock.
    # Keep Python signal handlers lock-free, including during shutdown.
    interrupted = None

    def signal_stop(number, _frame):
        nonlocal interrupted
        interrupted = number

    def forward_signal():
        while not stop.wait(.05):
            if interrupted:
                stop.request("operating-system signal " + signal.Signals(interrupted).name)
                return

    with ExitStack() as cleanup:
        cleanup.callback(stop.set)
        threading.Thread(target=forward_signal, name="stop-signal", daemon=True).start()
        for name in ("SIGINT", "SIGBREAK", "SIGTSTP", "SIGTERM"):
            sig = getattr(signal, name, None)
            if sig is not None:
                cleanup.callback(signal.signal, sig, signal.signal(sig, signal_stop))
        if terminal_keys and os.name == "nt":
            _windows_keys(stop, cleanup)
        yield
