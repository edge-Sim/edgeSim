"""Launcher-owned receipts for replacement of the live demo stores."""
from threading import Lock, Thread


class FreshRun:
    def __init__(self, available, reason, replace):
        self.available = available
        self.reason = reason
        self.replace = replace
        self.lock = Lock()
        self.thread = None
        self.state = "idle"
        self.run_id = None
        self.steps = []
        self.error = None

    def status(self):
        with self.lock:
            return dict(available=self.available, reason=self.reason, state=self.state,
                        run_id=self.run_id, steps=[s.copy() for s in self.steps], error=self.error)

    def start(self, body, live_id):
        if not self.available:
            raise ValueError(self.reason)
        if body.get("confirm") != "REPLACE" or not body.get("run_id"):
            raise ValueError("Confirm replacement of the current live demo stores")
        with self.lock:
            if self.run_id != body["run_id"] or self.state == "failed":
                if self.state == "running" or live_id != body["run_id"]:
                    raise ValueError("The live run changed. Refresh before replacing its stores.")
                self.state = "running"
                self.run_id = live_id
                self.steps = []
                self.error = None
                self.thread = Thread(target=self.run, name="replace-live-stores")
                self.thread.start()
        return self.status()

    def step(self, label):
        with self.lock:
            if self.steps:
                self.steps[-1]["state"] = "complete"
            self.steps.append(dict(label=label, state="running", detail=""))

    def detail(self, message):
        with self.lock:
            if self.state == "running" and self.steps:
                self.steps[-1]["detail"] = message

    def resume(self, run_id, operation):
        """Publish recovery progress from the startup thread before the fleet goes live."""
        with self.lock:
            self.state = "running"
            self.run_id = run_id
        self.run(operation)
        if self.error:
            raise RuntimeError(self.error)

    def run(self, operation=None):
        try:
            (operation or self.replace)(self.step, self.detail)
        except (Exception, SystemExit) as exc:
            with self.lock:
                self.error = str(exc) or type(exc).__name__
                self.state = "failed"
                if self.steps:
                    self.steps[-1].update(state="failed", detail=self.error)
        else:
            with self.lock:
                self.steps[-1]["state"] = "complete"
                self.state = "complete"

    def join(self):
        with self.lock:
            thread = self.thread
        if thread is not None:
            thread.join()
