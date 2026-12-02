"""One isolated acceptance run per console, shared across reviewer tabs."""
import json
from pathlib import Path
from threading import Event, Lock, Thread
from uuid import uuid4

from scripts.acceptance import run_review

BUNDLED = Path(__file__).resolve().parents[1] / "docs" / "review" / "acceptance.json"


class Review:
    def __init__(self):
        self._lock = Lock()
        self._stop = Event()
        self._thread = None
        self._closed = False
        self._state = "idle"
        self._stage = ""
        self._completed = []
        self._measurements = {}
        self._custody = None
        self._stages = []
        self._run_id = None
        self._error = None
        self._report = None
        self._origin = "bundled"

    def status(self):
        with self._lock:
            if self._report is None and BUNDLED.is_file():
                self._report = json.loads(BUNDLED.read_text(encoding="utf-8"))
            return {"state": self._state, "stage": self._stage, "completed": list(self._completed),
                    "measurements": self._measurements.copy(), "custody": self._custody, "stages": list(self._stages),
                    "run_id": self._run_id, "error": self._error,
                    "origin": self._origin, "report": self._report}

    def start(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("EdgeSim is stopping")
            if self._state not in {"running", "cancelling"}:
                self._run_id = uuid4().hex
                self._state = "running"
                self._stage = "Preparing the review"
                self._error = None
                self._completed = []
                self._measurements = {}
                self._custody = None
                self._stages = []
                self._stop = Event()
                self._thread = Thread(target=self._run, name="evaluator-review")
                self._thread.start()
        return self.status()

    def _progress(self, stage, label=None, record=None):
        with self._lock:
            if self._stop.is_set():
                raise InterruptedError("Review cancelled")
            if stage:
                self._stage = stage
            if label == "custody":
                self._custody = record
                if record["stage"] != "Single operation":
                    self._stages.append(record)
            elif label:
                self._measurements[label] = record
                self._completed.append(label)

    def _run(self):
        try:
            report = run_review(self._progress, self._stop)
        except (Exception, SystemExit) as exc:
            with self._lock:
                self._state = "cancelled" if self._stop.is_set() else "error"
                if self._state == "error":
                    self._error = str(exc)
        else:
            with self._lock:
                if self._stop.is_set():
                    self._state = "cancelled"
                else:
                    self._report = report
                    self._origin = "session"
                    self._state = "complete"

    def cancel(self, run_id):
        with self._lock:
            if self._run_id == run_id and self._state == "running":
                self._state = "cancelling"
                self._stop.set()
        return self.status()

    def request_close(self):
        with self._lock:
            self._closed = True
            self._stop.set()
            return self._thread

    def close(self):
        thread = self.request_close()
        if thread:
            thread.join()
