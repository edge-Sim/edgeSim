"""Press Ctrl+C and Ctrl+Z in a terminal during a blocked startup and a live run."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.request import urlopen

from demo.localdb import local_database
from demo.store import Store


@contextmanager
def terminal(command, env):
    if os.name == "nt":
        # WinPTY's ConPTY backend delivers keyboard input to a real Windows console.
        from winpty import PtyProcess
        child = PtyProcess.spawn(subprocess.list2cmdline(command), env=env)
        try:
            yield child.write, lambda: not child.isalive()
            if child.exitstatus != 0:
                raise AssertionError(f"Windows terminal exited with {child.exitstatus}")
        finally:
            child.close(force=True)
    else:
        import pexpect
        # A job-control shell puts Python in a foreground process group, as on a
        # presenter's terminal. Writing ^Z tests the tty driver, including VSUSP.
        shell = pexpect.spawn("bash", ["--noprofile", "--norc", "-i"], env=env, encoding="utf-8")
        try:
            shell.sendline(shlex.join(command) + "; exit $?")
            yield shell.send, lambda: not shell.isalive()
            shell.close()
            if shell.exitstatus != 0:
                raise AssertionError(f"Terminal exited with {shell.exitstatus}, signal {shell.signalstatus}")
        finally:
            shell.close(force=True)


def wait_for(predicate, timeout, label):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(.05)
    raise AssertionError(f"Timed out waiting for {label}")


def main():
    with TemporaryDirectory(prefix="edge-keys-") as tmp, local_database(Path(tmp) / "db") as dsn:
        store = Store(dsn)
        store.init_schema()
        env = {**os.environ, "DEMO_DATABASE_URL": dsn}
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}/api/startup"
        command = [sys.executable, "-m", "demo", "--journal", str(Path(tmp) / "journal"), "--port", str(port)]
        for phase in ("startup", "live"):
            for name, key in (("Ctrl+C", "\x03"), ("Ctrl+Z", "\x1a")):
                with store.connect() as lock:
                    if phase == "startup":
                        lock.execute("LOCK TABLE devices IN ACCESS EXCLUSIVE MODE")
                    def at_stage():
                        try:
                            with urlopen(url, timeout=1) as resp:
                                state = json.load(resp)
                        except OSError:
                            return False
                        if state["error"]:
                            raise RuntimeError(state["error"])
                        if phase == "live":
                            return state["ready"]
                        # Prove boot is waiting inside real SQL when the key is pressed.
                        lock.execute("SELECT pg_stat_clear_snapshot()")
                        return lock.execute("""SELECT 1 FROM pg_stat_activity
                            WHERE datname=current_database() AND wait_event_type='Lock'""").fetchone()
                    with terminal(command, env) as (press, exited):
                        wait_for(at_stage, 30, phase)
                        started = time.monotonic()
                        press(key)
                        wait_for(exited, 10, f"{name} exit during {phase}")
                print(f"PASS {name} during {phase}: process exited in {time.monotonic() - started:.2f}s", flush=True)


if __name__ == "__main__":
    main()
