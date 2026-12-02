"""Browser projection shared by the live and historical views."""
from .store import canonical


def summarize(devices, readings, alerts, actions):
    recent = {}
    for row in readings:
        key = (row["device_id"], row["metric"])
        if key not in recent or recent[key]["valid_time"] < row["valid_time"]:
            recent[key] = row
    fleet = []
    for device in sorted(devices, key=lambda d: (d["site"], d["id"])):
        metrics = [r for (device_id, _), r in recent.items() if device_id == device["id"]]
        fleet.append({**device, "metrics": sorted(metrics, key=lambda r: r["metric"])})
    return {"fleet": fleet, "alerts": sorted(alerts, key=lambda a: a["raised_at"], reverse=True)[:80],
            "events": sorted(actions, key=lambda a: a["at"], reverse=True)[:20]}


def historical(snapshot):
    return summarize(snapshot["devices"].values(), snapshot["readings"].values(), snapshot["alerts"].values(),
                     (a for a in snapshot["operator_actions"].values() if a["action"] != "pipeline_run"))


def live(store):
    with store.connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        devices = store.rows("devices", conn)
        readings = canonical(conn.execute("""
            SELECT DISTINCT ON (device_id, metric) * FROM readings
            ORDER BY device_id, metric, valid_time DESC, id DESC
        """).fetchall())
        alerts = canonical(conn.execute("SELECT * FROM alerts ORDER BY raised_at DESC LIMIT 80").fetchall())
        actions = canonical(conn.execute("""
            SELECT * FROM operator_actions WHERE action <> 'pipeline_run' ORDER BY at DESC LIMIT 20
        """).fetchall())
    return summarize(devices, readings, alerts, actions)
