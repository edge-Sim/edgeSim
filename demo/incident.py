"""A single interactive F-3 incident on disposable, real stores."""
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from uuid import uuid4

from .fleet import bounds
from .journal import Journal
from .localdb import local_database
from .simulation import Simulation
from .store import Store, utc_now
from .verify import tamper, verify


class Incident:
    def __init__(self, stop):
        self._stop = stop
        self._lock = RLock()
        self._resources = ExitStack()
        self._state = {"phase":"idle", "case_id":None}
        self._store = self._journal = None

    def status(self):
        with self._lock:
            return self._state.copy()

    def close(self):
        with self._lock:
            self._resources.close()
            self._store = self._journal = None

    def _capture(self):
        with ExitStack() as resources:
            root = Path(resources.enter_context(TemporaryDirectory(prefix="edgesim-incident-")))
            dsn = resources.enter_context(local_database(root/"db", temporary_port=True))
            store = Store(dsn, stop=self._stop)
            store.init_schema()
            store.seed()
            journal = Journal(root/"journal", store)
            resources.callback(journal.close)
            sim = Simulation(store, sealed_through=journal.sealed_outbox_id)
            t = utc_now() - timedelta(seconds=3)
            sim.control("impossible", now=t)
            sim.tick(t + timedelta(seconds=1))
            sim.tick(t + timedelta(seconds=2))
            original = verify(store, journal)
            if original["verdict"] != "match":
                raise RuntimeError("The initial comparison failed. An intact baseline is required.")
            alert = next(a for a in store.rows("alerts") if a["device_id"] == "F-3")
            raised = next(o for o in journal.ops() if o["record_id"] == alert["id"] and o["event_kind"] == "alert_raised")
            row = store.row("readings", raised["evidence"]["reading_id"])
            _, low, high = bounds("vibration", row["metric"])
            state = {"phase":"captured", "case_id":uuid4().hex, "reading_id":row["id"],
                     "device":row["device_id"], "unit":row["unit"], "range":[low,high],
                     "pg_value":row["value"], "valid_time":row["valid_time"], "head_before":original["head"]}
            self._store, self._journal = store, journal
            self._resources = resources.pop_all()
            self._state = state

    def action(self, action, case_id):
        with self._lock:
            if self._stop.is_set():
                raise RuntimeError("EdgeSim is stopping")
            phase = self._state["phase"]
            if action == "capture" and phase == "idle":
                self._capture()
            elif action == "capture":
                return self.status()
            elif not case_id or case_id != self._state["case_id"]:
                raise ValueError("This case has changed. Reopen the live reveal.")
            elif action == "end":
                self.close()
                self._state = {"phase":"idle", "case_id":None}
            elif action == "edit" and phase == "captured":
                target = tamper(self._store, "reading")["changed"]["reading"]
                if target != self._state["reading_id"]:
                    raise RuntimeError("The SQL edit did not reach the captured reading")
                row = self._store.row("readings", target)
                self._state = {**self._state, "phase":"edited", "pg_value":row["value"],
                               "head_after_edit":self._journal.head, "backlog":self._store.backlog()}
            elif action == "reveal" and phase == "edited":
                result = verify(self._store, self._journal)
                self._state = {**self._state, "phase":"revealed", "verification":result}
                self.close()
            elif (action, phase) not in {("edit","edited"), ("edit","revealed"), ("reveal","revealed")}:
                raise ValueError("Complete the previous incident step first")
            return self.status()
