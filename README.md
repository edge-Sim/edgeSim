# EdgeSim

A local fleet operations console for inspecting NEDB shadow writes beside PostgreSQL. Run a 24-device fleet across Outpost, Factory and Remote. Isolate a site, run an incident while the link is down, then reconcile the application's current records with their sealed history.

![Live fleet console with the Postgres and NEDB data paths](docs/fleet-console.webp)

## Start the console

Use Python 3.11 or newer in a virtual environment. Install the dependencies while connected. On a platform with native wheels for NEDB and pgserver:

```sh
python -m pip install -r requirements-local.txt
python -m demo
```

Open **http://127.0.0.1:8787**. The launcher creates a private local PostgreSQL cluster, a dedicated database named `edgesim`, and an embedded NEDB directory under `.edgesim/`. Subsequent runs reuse them. The running console needs no cloud service, CDN, or outbound requests.

If you already have PostgreSQL, create an empty database named `edgesim`, install `requirements.txt`, set `DEMO_DATABASE_URL` to its connection string and run `python -m demo.server`. Use a dedicated database and the same journal directory across restarts. Use `--tick 2`, `--port 8787`, or `--journal PATH` to override defaults. NEDB 30.10.90 uses its default loose-object format. One server process owns the journal.

## Present the demo

Follow the **Walkthrough** button from the top of the console, or use **Control deck** to drive each step manually. Click a topology node for live data, a device for its controls and recent samples, or a journal record for its causal trace. The amber journal and blue application paths show which system supplies the evidence.

1. Inject the F-3 vibration fault and acknowledge its alert.
2. Partition Remote, inject the R-5 pressure incident and heal the link. Watch the site go dark and its queue drain.
3. Verify the clean run. Apply the three fixed SQL edits through **Tamper**. Verify again to see the changed reading, missing alert and backdated acknowledgement.
4. Rewind, trace the incident, and compare the Remote site's transaction-time and valid-time views. The walkthrough prepares another incident for the viewer's own edit.
5. Use **Harness → Reset demo** to erase this demonstration's history and reseed both stores.

The [presenter runbook](RUNBOOK.md) lists the expected observations. The console binds to loopback. It is intended for a local presenter or screenshare.

![Verification after the three direct database edits](docs/reconciliation.webp)

## Evidence and scope

Each application mutation and outbox row share a PostgreSQL transaction. A serialized drainer appends one immutable operation per outbox identity to native NEDB and acknowledges the row after flush. The console exposes current backlog. AS OF, VALID AS OF and TRACE use the native binding. Verification checks journal content and chain continuity, then compares a consistent PostgreSQL snapshot with the sealed head.

Simulated devices sign lineage-style pipeline runs with local Ed25519 keys before transport. Ingress checks each signature against that device's key. The sealed evidence retains the source envelope, public key and signature. These local identities last for a simulator session. A source signature proves which simulation key produced the event. Its measurement can still be physically impossible. The source-side queues live in process memory. Link partitions preserve queued data; shutting down the process discards undelivered events. This is a single-node demonstration with four shadowed business tables.

## Test

Point `EDGESIM_TEST_DSN` to a local PostgreSQL account with permission to create disposable databases. Install `requirements.txt` and run:

```sh
python -m unittest discover -s tests -v
```

The suite uses real PostgreSQL and native NEDB for restart recovery, reconciliation, temporal replay, deliberate journal corruption, and three consecutive reset-to-reveal rehearsals. Database tests report a skip when the test DSN is absent.

For the browser rehearsal on Linux or macOS, install the optional local launcher and Playwright, install its Chromium browser, then run `python scripts/browser_rehearsal.py`. It creates its own disposable stores and tests the full guided walkthrough, mobile layout and UI reset. Set `CHROMIUM_PATH` to use an existing Chromium executable.

Licensed under [BUSL-1.1](LICENSE) with the Interchained NEDB additional use grant and change date.
