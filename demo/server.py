"""Run python -m demo.server to serve a local EdgeSim instance."""
import argparse
import json
import mimetypes
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from . import console, temporal, readings
from .journal import Journal
from .reset import prepare_directory, reset_demo
from .simulation import Simulation
from .store import Store
from .verify import tamper, verify

STATIC = Path(__file__).with_name("static")


class Runtime:
    def __init__(self, path, tick):
        self.path = Path(path).resolve()
        self.tick = tick
        self.store = Store()
        self.lock = threading.RLock()
        self.store.init_schema()
        self.store.seed()
        prepare_directory(self.path)
        self.journal = Journal(self.path)
        self.start()

    def start(self):
        self.run_id = uuid4().hex
        self.last_verify = None
        self.writer_error = None
        self.sim = Simulation(self.store, tick_seconds=self.tick)
        self.shutdown = threading.Event()
        self.writer = threading.Thread(target=self.drain, name="shadow-writer", daemon=True)
        self.writer.start()
        self.sim.start()

    def drain(self):
        while not self.shutdown.is_set():
            try:
                count = self.journal.drain(self.store)
                self.writer_error = None
            except Exception as exc:
                self.writer_error = str(exc)
                self.shutdown.wait(1)
                continue
            if not count:
                self.shutdown.wait(.2)

    def stop(self):
        self.sim.stop()
        self.shutdown.set()
        self.writer.join()
        self.journal.close()

    def status(self):
        with self.lock:
            return {"run_id": self.run_id, **console.live(self.store), **self.sim.status(), "head": self.journal.head,
                    "tail": self.journal.tail(16), "backlog": self.store.backlog(),
                    "verification": self.last_verify, "writer_error": self.writer_error}

    def action(self, op, body):
        with self.lock:
            if op == "pause":
                self.sim.stop()
                return self.sim.status()
            if op == "resume":
                self.sim.start()
                return self.sim.status()
            if op == "readings":
                return readings.recent(self.store, body["device_id"])
            if op == "control":
                return self.sim.control(**body)
            if op == "tamper":
                return tamper(self.store, body["kind"])
            if op == "verify":
                result = verify(self.store, self.journal)
                self.last_verify = {k: result.get(k) for k in ("chain_ok","head")}
                self.last_verify["count"] = len(result.get("divergences") or [])
                return result
            if op == "history":
                seq = int(body["seq"])
                state = temporal.as_of(self.journal, seq)
                ops = self.journal.ops(as_of=seq)
                return {**console.historical(state), "seq": seq,
                        "transaction_time": ops[-1]["transaction_time"] if ops else None}
            if op == "trace":
                return temporal.trace(self.journal, body["record_id"], body.get("table"))
            if op == "temporal":
                result = temporal.believed_vs_true(self.journal, body["at"])
                return {**result, "believed": console.historical(result["believed"]),
                        "true": console.historical(result["true"])}
            if op == "reset" and body.get("confirm") == "RESET":
                self.stop()
                self.journal = reset_demo(self.store, self.path)
                self.start()
                return {"reset": True}
            raise ValueError("Unknown request")


class Handler(BaseHTTPRequestHandler):
    def send_data(self, status, data, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def json(self, status, obj):
        self.send_data(status, json.dumps(obj, allow_nan=False).encode(), "application/json")

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/state":
            try:
                self.json(200, self.server.runtime.status())
            except Exception as exc:
                self.json(503, {"error": str(exc)})
            return
        assets = {"/": "index.html", **{"/" + f.name: f.name for f in STATIC.iterdir() if f.suffix in {".js", ".css"}}}
        if path not in assets:
            self.send_error(404)
            return
        file = STATIC / assets[path]
        self.send_data(200, file.read_bytes(), mimetypes.guess_type(file.name)[0]+"; charset=utf-8")

    def do_POST(self):
        # Local-only, same-origin JSON controls (including the fixed demo tamper actions).
        host = self.headers.get("Host")
        if host not in self.server.allowed_hosts or self.headers.get("Origin") not in (None, f"http://{host}"):
            self.send_error(403)
            return
        if not self.path.startswith("/api/") or self.headers.get_content_type() != "application/json":
            self.send_error(415)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 8192:
                raise ValueError("Expected a small JSON request")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            self.json(200, self.server.runtime.action(self.path[5:], body))
        except (TypeError, ValueError, KeyError, RuntimeError) as exc:
            self.json(400, {"error": str(exc)})
        except Exception as exc:
            self.log_error("%s", exc)
            self.json(500, {"error": str(exc)})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--tick", type=float, default=2)
    parser.add_argument("--journal", default=os.getenv("EDGESIM_JOURNAL", ".edgesim/journal"))
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.allowed_hosts = {f"{h}:{server.server_port}" for h in ("localhost", "127.0.0.1")}
        server.runtime = Runtime(args.journal, args.tick)
        print(f"EdgeSim http://127.0.0.1:{server.server_port}", file=sys.stderr, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.runtime.stop()


if __name__ == "__main__":
    main()
