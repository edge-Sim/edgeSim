"""Exercise the normal HTTP server under a real journal replacement failure."""
from contextlib import contextmanager
import ctypes
from http.client import IncompleteRead
import json
import os
from pathlib import Path
import psutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from demo.localdb import local_database


@contextmanager
def block_manifest(path):
    if os.name != "nt":
        # A directory at the native temporary-file path rejects a real flush.
        temp = path.with_name("MANIFEST.tmp")
        temp.mkdir()
        try:
            yield
        finally:
            temp.rmdir()
        return
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    open_file.restype = wintypes.HANDLE
    handle = open_file(str(path), 0x80000000, 3, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def main():
    with TemporaryDirectory(prefix="edge-stop-") as temp, local_database(Path(temp)/"db") as dsn:
        root = Path(temp)/"journal"
        env = {**os.environ, "DEMO_DATABASE_URL":dsn}
        opener = build_opener(ProxyHandler({}))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        def api(op, body=None):
            data = None if body is None else json.dumps(body).encode()
            request = Request(f"http://127.0.0.1:{port}/api/{op}", data=data,
                              headers={"Content-Type":"application/json"})
            with opener.open(request, timeout=20) as result:
                return json.load(result)
        def wait_for(predicate):
            until = time.monotonic() + 45
            while time.monotonic() < until:
                try:
                    result = api("state")
                    if predicate(result):
                        return result
                except URLError:
                    pass
                time.sleep(.1)
            raise RuntimeError("Timed out waiting for server state")
        for phase in ("blocked", "recovery", "stalled", "reopen"):
            p = subprocess.Popen([sys.executable, "-m", "demo.server", "--journal", str(root),
                                  "--tick", "0.3", "--port", str(port)], env=env)
            try:
                wait_for(lambda s:s["head"] >= 24)
                api("pause", {})
                wait_for(lambda s:s["backlog"] == 0)
                if phase == "blocked":
                    with block_manifest(root/"MANIFEST"):
                        api("control", {"action":"kill","device_id":"O-1"})
                        state = wait_for(lambda s:s["writer_error"] and not s["running"])
                        if not state["backlog"]:
                            raise AssertionError("The unpersisted batch was acknowledged")
                        # Stop via the CLI while the file is still locked.
                        subprocess.run([sys.executable,"-m","demo.stop","--port",str(port)],check=True,timeout=12)
                        assert p.wait(timeout=20) == 0
                else:
                    result = api("verify", {})
                    assert result["chain_ok"] and result["divergences"] == [], result
                    if phase == "recovery":
                        p.kill()
                        p.wait(timeout=15)
                    elif phase == "stalled":
                        # Freeze the actual native worker while the HTTP supervisor remains live.
                        worker = next(child for child in psutil.Process(p.pid).children()
                                      if "spawn_main" in " ".join(child.cmdline()))
                        worker.suspend()
                        try:
                            assert api("shutdown", {})["stopping"]
                            stages = set()
                            until = time.monotonic() + 25
                            while p.poll() is None and time.monotonic() < until:
                                try:
                                    state = api("startup")
                                    stages.update((state["stage"], state["checkpoint"]))
                                except (OSError, IncompleteRead):
                                    # The last poll can overlap the listener exiting.
                                    pass
                                time.sleep(.05)
                            assert p.wait(timeout=2) == 0
                            assert any("preserving the journal" in s for s in stages), stages
                            assert any(s.startswith(("Checkpoint saved", "Checkpoint already current")) for s in stages), stages
                        finally:
                            if worker.is_running():
                                worker.resume()
                    else:
                        assert api("shutdown", {})["stopping"]
                        assert p.wait(timeout=20) == 0
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=15)
    print("PASS: failed manifest stayed pending; stop, recovery, forced exit and verified reopen succeeded.")


if __name__ == "__main__":
    main()
