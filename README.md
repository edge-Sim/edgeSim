# EdgeSim

A local fleet operations console for inspecting NEDB shadow writes beside PostgreSQL. Run a 24-device fleet across Outpost, Factory and Remote. Isolate a site, run an incident while the link is down, then reconcile the application's current records with their sealed history.

![Live fleet console with the Postgres and NEDB data paths](docs/fleet-console.webp)

## Start the console

Use Python 3.11 or newer in a virtual environment. Install the dependencies while connected. On a platform with native wheels for NEDB and pgserver:

```sh
export NEDB_PORTAL_READS=1
export NITRO_NEDB_HYDRATION=true
export NEDB_FAST_FSYNC=1

python -m pip install -r requirements-local.txt
python -m demo
```

Open **http://127.0.0.1:8787**. The launcher creates a private local PostgreSQL cluster, a dedicated database named `edgesim`, and an embedded NEDB directory under `.edgesim/`. Subsequent runs reuse them. The running console needs no cloud service, CDN, or outbound requests.

If you already have PostgreSQL, create an empty database named `edgesim`, install `requirements.txt`, set `DEMO_DATABASE_URL` to its connection string and run `python -m demo.server`. Use a dedicated database and the same journal directory across restarts. Use `--tick 2`, `--port 8787`, or `--journal PATH` to override defaults. NEDB 30.10.90 uses its default loose-object format. One server process owns the journal.

The console opens while the stores are starting. The page and terminal show the current stage and elapsed time. EdgeSim defaults `NITRO_NEDB_HYDRATION` to `true`. On the first start with an existing journal, NEDB builds `.edgesim/journal/checkpoints/native-live-v1.bin`. Later starts load that checkpoint and the console reads its latest 100 journal entries. Full verification still checks the entire history.

Press **Ctrl+C** or **Ctrl+Z** in the foreground terminal to stop. Windows console sessions also accept **Ctrl+Break**. The terminal prints **EdgeSim stopped** after cleanup. From the browser, use **Stop server** on the startup screen or **Control deck → Harness → Stop server** when live. From a second terminal in the same environment, run `python -m demo.stop` (add `--port PORT` for a custom port).

EdgeSim flushes each native batch before acknowledging it in PostgreSQL. Its embedded writer disables the independent periodic flush timer. Keep the default exclusive, unencrypted loose-object store for this demo's recovery path. `NEDB_PORTAL_READS` serves sealed v3 segments and has no effect on this store. The `NEDBD_*` settings configure a separate daemon.

## Present the demo

Start with **Try the live reveal**. Capture the F-3 vibration fault, change PostgreSQL to 18 mm/s, and select **Reveal the original**. The comparison puts the application’s current 18 beside the sealed 480 mm/s and shows the sensor’s 25 mm/s limit, the sequence and the hash. Each click operates on disposable PostgreSQL and native NEDB stores separate from your fleet session.

For the full fleet exercise, follow the **Walkthrough** button from the top of the console, or use **Control deck** to drive each step manually. Click a topology node for live data, a device for its controls and recent samples, or a journal record for its causal trace. The amber journal and blue application paths show which system supplies the evidence.

1. Inject the F-3 vibration fault and acknowledge its alert.
2. Partition Remote, inject the R-5 pressure incident and heal the link. Watch the site go dark and its queue drain.
3. Verify the clean run. Apply the three fixed SQL edits through **Tamper**. Verify again to see the changed reading, missing alert and backdated acknowledgement.
4. Rewind, trace the incident, and compare the Remote site's transaction-time and valid-time views. The walkthrough prepares another incident for the viewer's own edit.
5. Use **Harness → Reset demo** to erase this demonstration's history and reseed both stores.

Presenter notes explain each observed change. After direct SQL edits, **Verify records** reports **PostgreSQL reconciliation failed** and identifies the changed fields. The independent **Hash chain** result tells you whether the sealed history still verifies. A failed chain stops the comparison.

Open **Evaluator review → Run 12 checks** to execute A1–A12 on fresh real stores, inspect each result, and export a printable report or the underlying JSON. The console distinguishes the bundled evidence from your own run. [Evidence by acceptance ID](docs/review/README.md) · [Presenter runbook](RUNBOOK.md).

The console binds to loopback. It is intended for a local presenter or screenshare.

## Evidence and scope

Each application mutation and outbox row share a PostgreSQL transaction. A serialized drainer appends one immutable operation per outbox identity to native NEDB and acknowledges the row after flush. The console exposes current backlog. AS OF, VALID AS OF and TRACE use the native binding. Verification checks journal content and chain continuity, then compares a consistent PostgreSQL snapshot with the sealed head.

Simulated devices sign lineage-style pipeline runs with local Ed25519 keys before transport. Ingress checks each signature against that device's key. The sealed evidence retains the source envelope, public key and signature. These local identities last for a simulator session. A source signature proves which simulation key produced the event. Its measurement can still be physically impossible. The source retains each envelope until NEDB seals its outbox ID. Remote custody shows the counts awaiting delivery, awaiting seal and sealed. The source queues live in process memory. Link partitions preserve queued data; shutting down the process discards undelivered events. This is a single-node demonstration with four shadowed business tables.

## Test

Point `EDGESIM_TEST_DSN` to a local PostgreSQL account with permission to create disposable databases. Install `requirements.txt` and run:

```sh
python -m unittest discover -s tests -v
```

The suite uses real PostgreSQL and native NEDB for restart recovery, reconciliation, temporal replay, deliberate journal corruption, and three consecutive reset-to-reveal rehearsals. Database tests report a skip when the test DSN is absent.

For the browser rehearsal, install the optional local launcher and Playwright, install its Chromium browser, then run `python scripts/browser_rehearsal.py`. It creates its own disposable stores and tests the full guided walkthrough, mobile layout and UI reset. Set `CHROMIUM_PATH` to use an existing Chromium executable.

Run `python -m scripts.shutdown_rehearsal` to exercise a blocked MANIFEST replacement, orderly shutdown, abrupt exit, and verified recovery on disposable stores. To rehearse keyboard input, install `pexpect` on Unix or `pywinpty` on Windows, then run `python -m scripts.terminal_rehearsal`.

Licensed under [BUSL-1.1](LICENSE) with the Interchained NEDB additional use grant and change date.
