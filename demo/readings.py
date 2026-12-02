"""Recent application readings for a selected fleet device."""
from .store import canonical


def recent(store, device_id):
    if not isinstance(device_id, str) or not device_id:
        raise ValueError("choose a fleet device")
    with store.connect() as conn:
        if not conn.execute("SELECT 1 FROM devices WHERE id = %s", (device_id,)).fetchone():
            raise ValueError("unknown device")
        rows = conn.execute(
            """SELECT id, metric, value, unit, valid_time, received_time
                 FROM readings WHERE device_id = %s
                 ORDER BY valid_time DESC, id DESC LIMIT 48""", (device_id,),
        ).fetchall()
    return {"readings": canonical(rows)}
