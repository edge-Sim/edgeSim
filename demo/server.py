"""Run python -m demo.server to serve a local EdgeSim instance."""
import argparse
from contextlib import ExitStack
import json
import mimetypes
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from . import console, temporal, readings
from .journal import Journal
from .incident import Incident
from .reset import prepare_directory, reset_demo
from .review import Review
from .simulation import Simulation
from .store import Store
from .terminal import stop_keys
from .verify import tamper, verify

STATIC = Path(__file__).with_name("static")


class Runtime:
    def __init__(self, path, tick, report, stop, store):
        self.path = Path(path).resolve()
        self.tick = tick
        self.store = store
        self.lock = threading.RLock()
        report("Opening PostgreSQL and preparing indexes")
        self.store.init_schema()
        self.store.seed()
        prepare_directory(self.path)
        self.journal = Journal(self.path, self.store, report, stop)
        if stop.is_set():
            self.journal.close()
            raise InterruptedError("Stopped before starting fleet")
        report("Starting fleet and shadow writer")
        self.start()

    def start(self):
        self.comparison = temporal.LiveComparison(self.journal, self.store.stop)
        self.run_id = uuid4().hex
        self.last_verify = None
        self.writer_error = None
        self.sim = Simulation(self.store, tick_seconds=self.tick, sealed_through=self.journal.sealed_outbox_id)
        self.shutdown = threading.Event()
        self.writer = threading.Thread(target=self.drain, name="shadow-writer", daemon=True)
        self.sim.start()
        self.writer.start()

    def drain(self):
        while not self.shutdown.is_set():
            try:
                count = self.journal.drain(self.store)
                self.writer_error = None
            except Exception as exc:
                if self.store.stop.is_set():
                    return
                self.writer_error = str(exc)
                if (self.path / ".edgesim-appending").exists():
                    self.sim.stop()
                    print(f"EdgeSim shadow writer paused: {exc}", file=sys.stderr, flush=True)
                    return
                self.shutdown.wait(1)
                continue
            if not count:
                self.shutdown.wait(.2)

    def stop(self):
        self.shutdown.set()
        self.comparison.close()
        self.sim.stop()
        self.writer.join()
        self.journal.close()

    def status(self):
        with self.lock:
            return {"run_id": self.run_id, **console.live(self.store), **self.sim.status(), "head": self.journal.head,
                    "tail": self.journal.tail(16), "backlog": self.store.backlog(),
                    "verification": self.last_verify, "writer_error": self.writer_error}

    def action(self, op, body):
        if op == "temporal":
            result = self.comparison.compare(body["at"])
            return {**result, "believed": console.historical(result["believed"]),
                    "true": console.historical(result["true"])}
        with self.lock:
            if self.store.stop.is_set():
                raise RuntimeError("EdgeSim is stopping")
            if op == "pause":
                self.sim.stop()
                return self.sim.status()
            if op in {"control", "resume", "tamper"} and self.writer_error:
                raise RuntimeError(self.writer_error)
            if op == "resume":
                self.sim.start()
                return self.sim.status()
            if op == "readings":
                return readings.recent(self.store, body["device_id"])
            if op == "control":
                return self.sim.control(**body)
            if op == "tamper":
                applied = tamper(self.store, body["kind"])
                self.last_verify = {**(self.last_verify or {}), "stale":True}
                return applied
            if op == "verify":
                result = verify(self.store, self.journal)
                self.last_verify = {k: result.get(k) for k in ("verdict","chain_ok","head")}
                diffs = result["divergences"]
                self.last_verify["count"] = None if diffs is None else len(diffs)
                return result
            if op == "history":
                seq = int(body["seq"])
                state = temporal.as_of(self.journal, seq)
                ops = self.journal.ops(as_of=seq)
                return {**console.historical(state), "seq": seq,
                        "transaction_time": ops[-1]["transaction_time"] if ops else None}
            if op == "trace":
                return temporal.trace(self.journal, body["record_id"], body.get("table"))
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
        if path == "/api/temporal/progress" and self.server.runtime is not None:
            self.json(200, self.server.runtime.comparison.progress)
            return
        if path == "/api/incident":
            self.json(200, self.server.incident.status())
            return
        if path == "/api/review":
            self.json(200, self.server.review.status())
            return
        if path == "/api/startup":
            self.json(200, {"stage": self.server.stage, "error": self.server.startup_error,
                            "ready": self.server.runtime is not None,
                            "elapsed": round(time.monotonic() - self.server.started)})
            return
        if path == "/api/state":
            try:
                runtime = self.server.runtime
                if runtime is None:
                    self.json(503, {"error":self.server.startup_error or self.server.stage})
                else:
                    self.json(200, runtime.status())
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
            if self.path == "/api/shutdown":
                self.server.stop_requested.set()
                self.json(202, {"stopping": True})
            elif self.path.startswith("/api/incident/"):
                self.json(200, self.server.incident.action(self.path[14:], body.get("case_id")))
            elif self.path == "/api/review":
                self.json(202, self.server.review.start())
            elif self.path == "/api/review/cancel":
                self.json(200, self.server.review.cancel(body.get("run_id")))
            elif self.server.runtime is None:
                self.json(503, {"error": self.server.startup_error or self.server.stage})
            else:
                self.json(200, self.server.runtime.action(self.path[5:], body))
        except (TypeError, ValueError, KeyError, RuntimeError) as exc:
            self.json(400, {"error": str(exc)})
        except Exception as exc:
            self.log_error("%s", exc)
            self.json(500, {"error": str(exc)})


def main(managed_database=False):
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--tick", type=float, default=2)
    parser.add_argument("--journal", default=os.getenv("EDGESIM_JOURNAL", ".edgesim/journal"))
    args = parser.parse_args()
    stop = threading.Event()
    with stop_keys(stop), ExitStack() as resources, ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.allowed_hosts = {f"{h}:{server.server_port}" for h in ("localhost", "127.0.0.1")}
        server.stop_requested = stop
        server.started = time.monotonic()
        server.stage = "Starting EdgeSim"
        server.startup_error = None
        server.runtime = None
        server.store = None
        server.review = Review()
        resources.callback(server.review.close)
        server.incident = Incident(stop)
        resources.callback(server.incident.close)

        def report(message):
            server.stage = message
            print(f"[startup +{time.monotonic()-server.started:.1f}s] {message}", file=sys.stderr, flush=True)

        def boot():
            try:
                if managed_database and not (os.getenv("DEMO_DATABASE_URL") or os.getenv("DATABASE_URL")):
                    from .localdb import local_database
                    report("Starting local PostgreSQL")
                    os.environ["DEMO_DATABASE_URL"] = resources.enter_context(local_database(".edgesim"))
                if stop.is_set():
                    return
                server.store = Store(stop=stop)
                server.runtime = Runtime(args.journal, args.tick, report, stop, server.store)
                report("Console ready")
            except (Exception, SystemExit) as exc:
                if stop.is_set():
                    return
                server.startup_error = f"{type(exc).__name__}: {exc}"
                report("Startup stopped: " + server.startup_error)

        bootstrap = threading.Thread(target=boot, name="store-startup")
        bootstrap.start()
        print(f"EdgeSim http://127.0.0.1:{server.server_port}", file=sys.stderr, flush=True)
        try:
            server.timeout = .2
            next_update = time.monotonic() + 5
            while not server.stop_requested.is_set():
                server.handle_request()
                if server.runtime is None and not server.startup_error and time.monotonic() >= next_update:
                    print(f"[startup +{time.monotonic()-server.started:.0f}s] {server.stage}", file=sys.stderr, flush=True)
                    next_update = time.monotonic() + 5
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            server.review.request_close()
            print("EdgeSim is stopping. Finishing the current database operation.", file=sys.stderr, flush=True)
            if server.store is not None:
                server.store.cancel_waits()
            while bootstrap.is_alive():
                bootstrap.join(3)
                if bootstrap.is_alive():
                    if server.store is not None:
                        server.store.cancel_waits()
                    print(f"Closing · {server.stage}", file=sys.stderr, flush=True)
            if server.runtime is not None:
                runtime = server.runtime
                runtime.shutdown.set()
                runtime.sim.stopping.set()
                while not runtime.lock.acquire(timeout=2):
                    print("Closing · waiting for the active console request", file=sys.stderr, flush=True)
                    runtime.store.cancel_waits()
                try:
                    runtime.stop()
                finally:
                    runtime.lock.release()
    print("EdgeSim stopped.", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
