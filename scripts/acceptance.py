"""Measure the spec's A1–A12 on a disposable PostgreSQL cluster and native NEDB."""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from demo.journal import Journal
from demo.localdb import local_database
from demo.reset import reset_demo
from demo.simulation import Simulation
from demo.store import Store, TABLES, canonical_json
from demo.temporal import as_of, believed_vs_true, trace
from demo.verify import tamper, verify

ROOT = Path(__file__).resolve().parents[1]
KINDS = {"reading", "pipeline_run", "heartbeat", "alert_raised"}


def digest(value):
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def enable_observer(store):
    # Independent transaction-level observer, installed only in the disposable review DB.
    with store.connect() as c:
        c.execute("CREATE TABLE review_mutations (table_name text, record_id text, op_kind text)")
        c.execute("""CREATE FUNCTION review_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
                     BEGIN INSERT INTO review_mutations VALUES (TG_TABLE_NAME,COALESCE(NEW.id,OLD.id),lower(TG_OP));
                     RETURN NULL; END $$""")
        from psycopg import sql
        for table in TABLES:
            c.execute(sql.SQL("CREATE TRIGGER review AFTER INSERT OR UPDATE OR DELETE ON {} "
                              "FOR EACH ROW EXECUTE FUNCTION review_mutation()").format(sql.Identifier(table)))


def completeness(store, journal):
    with store.connect() as c:
        actual = c.execute("SELECT * FROM review_mutations").fetchall()
        outbox = c.execute("SELECT id,table_name,record_id,op_kind,shadowed_seq FROM shadow_outbox").fetchall()
    history = journal.ops()
    def key(row):
        return tuple(row[k] for k in ("table_name","record_id","op_kind"))
    pg = Counter(map(key, actual))
    queued = Counter(map(key, outbox))
    sealed = Counter(map(key, history))
    per_table = {t: [sum(x["table_name"] == t for x in rows) for rows in (actual,outbox,history)] for t in TABLES}
    pointers = {(o["id"],o["shadowed_seq"],key(o)) for o in outbox}
    match = pointers == {(o["id"],o["seq"],key(o)) for o in history}
    ok = pg == queued == sealed and match and len(pointers) == len(history) == len(outbox) and journal.verify()
    return ok, {"columns":["business mutations","outbox","NEDB"], "counts":per_table,"exact_identity_mapping":match}


def remote_ops(journal):
    return [o for o in journal.ops() if o["event_kind"] in KINDS and
            (o["after_state"].get("device_id") or o["after_state"].get("actor") or o["record_id"]).startswith("R-")]


def sample(sim, journal, stage):
    n = sim.network.stats()["Remote"]
    count = len(remote_ops(journal))
    return {"stage":stage,"generated":n["generated"],"sealed":count,"source_queued":n["queued"],
            "committed_awaiting_seal":n["delivered"]-count,"literal_check":n["generated"] == count+n["queued"]}


def process_verdict(store, path, tmp):
    from urllib.request import Request, urlopen
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        port = s.getsockname()[1]
    with (tmp / "app-process.log").open("ab") as log:
        p = subprocess.Popen([sys.executable,"-m","demo.server","--port",str(port),"--tick","60",
                              "--journal",str(path)],cwd=ROOT,env={**os.environ,"DEMO_DATABASE_URL":store.dsn},
                             stdout=log,stderr=log)
        base = f"http://127.0.0.1:{port}/api/"
        try:
            for _ in range(100):
                if p.poll() is not None:
                    raise RuntimeError("review server exited during restart")
                try:
                    with urlopen(base+"state",timeout=2):
                        break
                except OSError:
                    time.sleep(.05)
            def post(op):
                req = Request(base+op,data=b"{}",headers={"Content-Type":"application/json"})
                with urlopen(req,timeout=30) as response:
                    return json.load(response)
            post("pause")
            return {"pid":p.pid,**post("verify")}
        finally:
            p.terminate()
            p.wait(timeout=20)


def collect(store, path, tmp):
    results = {}
    rounds = []
    def record(label, ok, evidence):
        results[label] = {"verdict":"PASS" if ok else "FAIL","evidence":evidence}
    store.init_schema()
    enable_observer(store)
    journal = None
    try:
        for index, solo in enumerate(("reading","delete","ack")):
            with store.connect() as c:
                c.execute("TRUNCATE review_mutations")
            journal = reset_demo(store,path)
            seed = {t:len(store.rows(t)) for t in TABLES}
            seeded = journal.head == 24 and journal.verify() and seed == dict(devices=24,readings=0,alerts=0,operator_actions=0)
            sim = Simulation(store, tick_seconds=.05)
            base = datetime.now(timezone.utc) - timedelta(seconds=15)
            def at(n):
                return base + timedelta(seconds=n)
            sim.control("impossible",now=at(0))
            sim.tick(at(1))
            sim.tick(at(2))
            a = next(x for x in store.rows("alerts") if x["device_id"] == "F-3")
            reading = next(x for x in store.rows("readings") if x["value"] == 480)
            sim.control("ack",alert_id=a["id"],now=at(3))
            sim.control("kill",device_id="O-1",now=at(3))
            sim.control("restore",device_id="O-1",now=at(3))
            verify(store,journal)
            middle_seq, middle = journal.head, store.snapshot()
            sim.control("partition",now=at(4))
            sim.control("remote_threshold",now=at(5))
            sim.tick(at(6))
            verify(store,journal)
            cutoff = datetime.now(timezone.utc)
            samples = [sample(sim,journal,"partitioned")]
            before = journal.head
            def identity(kind,device,stamp):
                return kind,device,datetime.fromisoformat(stamp).astimezone(timezone.utc).isoformat()
            expected = Counter()
            for device,q in sim.network._queues.items():
                if device.startswith("R-"):
                    for item in q:
                        event = item.event
                        key = device if event["kind"] == "heartbeat" else event["id"]
                        expected[identity(event["kind"],key,event["valid_time"])] += 1
            time.sleep(.005)
            sim.control("heal")
            samples.append(sample(sim,journal,"heal returned, before drainer"))
            journal.drain(store,limit=12)
            samples.append(sample(sim,journal,"partially drained"))
            clean = verify(store,journal)
            samples.append(sample(sim,journal,"fully drained"))
            replay = [o for o in remote_ops(journal) if o["seq"] > before]
            seen = Counter(identity(o["event_kind"],o["record_id"],o["valid_time"]) for o in replay)
            ordered = [o["valid_time"] for o in replay] == sorted(o["valid_time"] for o in replay)
            a1,counts = completeness(store,journal)
            if index == 0:
                record("A1",a1,counts)
                rewind = as_of(journal,middle_seq)
                record("A8",middle == rewind,{"mid_seq":middle_seq,"later_head":journal.head,
                    "pg_sha256":digest(middle),"replay_sha256":digest(rewind),
                    "rows":{t:len(s) for t,s in middle.items()}})
                views = believed_vs_true(journal,cutoff)
                def remote_state(view):
                    r5 = [r for r in view["readings"].values() if r["device_id"] == "R-5"]
                    alerts = [a for a in view["alerts"].values() if a["device_id"] == "R-5"]
                    last = max(r5,key=lambda r:r["valid_time"])
                    return {"dark":sum(d["status"] == "dark" for d in view["devices"].values()),
                            "reading_time":last["valid_time"],"pressure":last["value"],
                            "alert_times":[a["raised_at"] for a in alerts]}
                old,new = [remote_state(views[k]) for k in ("believed","true")]
                record("A9",old["dark"] == 8 and not old["alert_times"] and len(new["alert_times"]) == 1
                       and old["reading_time"] < new["reading_time"] <= cutoff.isoformat().replace("+00:00","Z")
                       and datetime.fromisoformat(new["alert_times"][0]) <= cutoff,
                       {"cutoff":cutoff.isoformat(),"believed_seq":views["seq"],"believed":old,"valid_as_of":new})
                chain = trace(journal,reading["id"])
                events = ["device_registered","reading","pipeline_run","alert_raised","operator_action","alert_acked"]
                targets = [o["record_id"] for o in chain]
                ordered_seqs = [o["seq"] for o in chain]
                correct = ([o["event_kind"] for o in chain] == events and targets[0:2] == ["F-3",reading["id"]]
                           and targets[3] == targets[5] == a["id"] and chain[3]["caused_by"] == targets[2]
                           and chain[5]["caused_by"] == targets[4] and ordered_seqs == sorted(ordered_seqs))
                record("A10",correct,[{k:o[k] for k in ("seq","event_kind","record_id","caused_by")} for o in chain])
                record("A11",all(s["literal_check"] for s in samples) and ordered and seen == expected,
                       {"samples":samples,"replayed":len(replay),"identities_and_multiplicities_match":seen==expected,
                        "source_time_order":ordered})
                original = journal.verify()
                copy = tmp/"altered"
                shutil.copytree(path,copy)
                secondary = Journal(copy)
                try:
                    op = next(o for o in journal.ops() if o["record_id"] == reading["id"])
                    obj = copy/"objects"/op["hash"][:2]/op["hash"][2:]
                    raw = obj.read_bytes()
                    altered = raw.replace(b"mm/s",b"cm/s",1)
                    obj.write_bytes(altered)
                    damaged = secondary.verify()
                    record("A7",altered != raw and original and not damaged and journal.verify(),
                           {"seq":op["seq"],"mutation":"mm/s to cm/s","intact_original":original,"altered_copy":damaged})
                finally:
                    secondary.close()
                journal.close()
                restarts = [process_verdict(store,path,tmp) for _ in range(2)]
                journal = Journal(path)
                record("A6",all(r["chain_ok"] and r["divergences"] == [] for r in [clean,*restarts]),
                       {"after_heal":clean,"separate_app_processes":restarts})
            expected_id = {"reading":reading["id"],"ack":a["id"],
                           "delete":next(a["id"] for a in store.rows("alerts") if a["device_id"]=="R-5")}[solo]
            tamper(store,solo)
            one = verify(store,journal)
            diffs = one["divergences"]
            matching = [o for o in journal.ops() if o["record_id"] == expected_id]
            ok = one["chain_ok"] and len(diffs)==1 and diffs[0]["record_id"]==expected_id and diffs[0]["seq"]==matching[-1]["seq"]
            if ok:
                fields = diffs[0]["fields"]
                if solo=="reading":
                    ok = fields == {"value":{"postgres":18,"journal":480}}
                elif solo=="delete":
                    ok = diffs[0]["kind"]=="unjournaled_deletion"
                else:
                    ok = set(fields)=={"ack_at"} and fields["ack_at"]["postgres"]<a["raised_at"]<=fields["ack_at"]["journal"]
            record(("A2","A3","A4")[index],ok,one)
            for kind in ("reading","delete","ack"):
                if kind != solo:
                    tamper(store,kind)
            all_edits = verify(store,journal)
            classes = sorted([d["kind"],sorted(d["fields"])] for d in all_edits["divergences"])
            if index == 0:
                record("A5",all_edits["chain_ok"] and classes == [["changed",["ack_at"]],["changed",["value"]],
                       ["unjournaled_deletion",[]]],all_edits)
            rounds.append({"run":index+1,"seed":seed,"seed_verified":seeded,"clean":len(clean["divergences"]),
                           "all_edits":len(all_edits["divergences"]),"chain":all_edits["chain_ok"],
                           "divergence_classes":classes})
            journal.close()
            journal = None
        record("A12",all(r["seed_verified"] and r["clean"]==0 and r["all_edits"]==3 and r["chain"]
                         and r["divergence_classes"]==rounds[0]["divergence_classes"] for r in rounds),rounds)
        return {f"A{i}":results[f"A{i}"] for i in range(1,13)}
    finally:
        if journal:
            journal.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="edgesim-evidence-") as tmp, local_database(Path(tmp)/"db") as dsn:
        s = Store(dsn)
        with s.connect() as c:
            pg = c.execute("SHOW server_version").fetchone()["server_version"]
        report = {"at":datetime.now(timezone.utc).isoformat(),"platform":platform.system(),"python":platform.python_version(),
                  "postgres":pg,"nedb_engine":version("nedb-engine"),"criteria":collect(s,Path(tmp)/"journal",Path(tmp))}
    args.output.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    for label,result in report["criteria"].items():
        print(label,result["verdict"])
    return int(any(r["verdict"]!="PASS" for r in report["criteria"].values()))


if __name__ == "__main__":
    sys.exit(main())
