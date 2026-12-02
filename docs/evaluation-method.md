# EdgeSim evaluation method

This reference maps the synthetic fleet, storage model and acceptance criteria to the recorded measurements. For the operator controls, see the [evaluator walkthrough](../README.md#walkthrough).

## System under evaluation

### Components

| Component | Role | Implementation in this repository |
|---|---|---|
| Simulated fleet | 24 devices, 8 per site (Outpost, Factory, Remote), generating readings, heartbeats, and threshold incidents | `demo/fleet.py`, `demo/readings.py`, `demo/simulation.py` |
| Simulated network | Per-site latency/loss profiles, site partitions, device kill/restore, queued delivery | `demo/network.py` |
| Application store | Current application records; the system an operator would normally query | PostgreSQL; schema in `demo/schema.sql`; access via `demo/store.py` |
| Transactional outbox | Captures each mutation, its causal reference, evidence, and valid time in the same PostgreSQL transaction as the mutation itself | `shadow_outbox` table; `demo/store.py` |
| Shadow writer (drainer) | Serially appends one immutable operation per outbox row to NEDB and marks the row sealed only after NEDB flushes the batch | `demo/journal.py` |
| Sealed journal | Append-only, hash-chained record of every shadowed mutation | Native NEDB 30.10.90, embedded, default loose-object format |
| Verification | Checks journal chain integrity, then reconciles a consistent PostgreSQL snapshot against the sealed journal head | `demo/verify.py`, `demo/journal.py` |
| Temporal queries | `AS OF` (replay to a sequence), `VALID AS OF` (valid-time vs. transaction-time), `TRACE` (causal chain) | `demo/temporal.py`, native NEDB binding |
| Console | Local web UI: fleet topology, device and journal inspection, walkthrough, tamper controls, evaluator review runner | `demo/server.py`, `demo/static/` |
| Acceptance runner | Executes A1–A12 against disposable real stores and writes machine-readable evidence | `scripts/acceptance.py`, in-console via `demo/review.py` |

### Shadowed data

Exactly four PostgreSQL tables are shadowed:

| Table | Contents |
|---|---|
| `devices` | Device identity, site, kind, status, configuration, last-seen time |
| `readings` | Device readings: metric, value, unit, valid time, received time, pipeline run |
| `alerts` | Raised alerts: device, kind, detail, raised time, state, acknowledgement |
| `operator_actions` | Operator actions: actor, action, target, time, payload |

Each outbox row records the table, record identity, operation kind
(insert / update / delete), event kind, the after-state, `caused_by`,
supporting evidence, a confidence value, and the event's valid time
(`demo/schema.sql`). Tables outside this list are not shadowed and are
outside every claim in this document.

### Source-event signing

Simulated devices sign lineage-style pipeline runs with local Ed25519 keys
before transport. Ingress checks each signature against that device's key,
and the sealed evidence retains the source envelope, public key, and
signature (`demo/signatures.py`). These identities are generated per
simulator session. A valid signature establishes which simulation key
produced an event — nothing more; see the threat model below.

## Claims register

Each claim below is stated so that it can fail. The acceptance criterion
that tests it, and the recorded outcome, are given for traceability.
Full measured evidence is in [`docs/review/`](review/README.md).

| ID | Claim | Tested by | Recorded outcome |
|---|---|---|---|
| C1 | The shadow is complete: business mutations, outbox rows, and journal operations agree in count, identity, and mapping, per table. | A1 | PASS — 107 device, 96 reading, 3 alert, 8 operator-action mutations per run, agreed by an independent PostgreSQL trigger, the outbox, and NEDB |
| C2 | A direct change to a sealed record's value in PostgreSQL is detected and reported as exactly one divergence, with both values and the sealed sequence. | A2 | PASS — F-3 reading, seq 53: PostgreSQL 18 mm/s, journal 480 mm/s |
| C3 | A direct deletion in PostgreSQL is detected and reported as an unjournaled deletion, located by its last journal operation. | A3 | PASS — R-5 alert, last journal operation seq 203 |
| C4 | A backdated timestamp in PostgreSQL is detected and reported with both timestamps. | A4 | PASS — `ack_at`, seq 117 |
| C5 | Multiple independent direct edits are reported completely and without extras: three edits produce exactly three divergences. | A5 | PASS — seqs 53, 117, 203; chain verified |
| C6 | The shadow path itself creates no false divergences, including after partition/heal, kill/restore, and application restarts. | A6 | PASS — zero divergences in the clean run and in two successive application processes reopening the same stores |
| C7 | The sealed journal is tamper-evident: altering a sealed operation is detected by chain verification. | A7 | PASS — one unit changed (mm/s → cm/s) at seq 53 in a copy: copy fails verification, original passes |
| C8 | Journal replay at a past sequence reproduces the application state captured at that sequence, exactly. | A8 | PASS — replay at seq 121 (head 214) matched the captured snapshot across all four tables; identical SHA-256 |
| C9 | After late events arrive, the system can show both what was believed at a time inside the partition and what was true at that time. | A9 | PASS — believed view: 8 dark devices, R-5 at 161.31 kPa, no R-5 alert; valid-time view: 325 kPa and the alert at its source time |
| C10 | The causal chain for an incident is complete and in sequence order, from device registration to acknowledgement. | A10 | PASS — registration (11), reading (53), pipeline run (55), alert (56), operator action (116), acknowledgement (117) |
| C11 | During and after a partition, source events are accounted for at all times — generated = sealed + held — with no loss, no duplication, and valid-time order preserved on sealing. | A11 | PASS — 46 held identities matched the sealed events; invariant held at 4 named samples and at all 36 individual seal boundaries checked |
| C12 | The demonstration is repeatable: reset restores the seeded state and the full script gives identical results on consecutive runs. | A12 | PASS — three runs, each: 24 seeded devices, zero clean divergences, the same three divergence classes after the edits, chain verified |

## Architecture and data flow

The write path is deliberately ordinary on the application side and strict
on the evidence side:

1. **Simulated event.** A device produces a reading, heartbeat, or incident.
   Pipeline runs are signed with the device's session Ed25519 key.
2. **Network delivery.** The simulated network applies the site's profile.
   A partitioned site's events are held by the source; they are not
   delivered, and the site's devices appear dark.
3. **Application transaction.** On delivery, the application writes the
   business row in PostgreSQL **and** an outbox row — carrying the
   after-state, `caused_by`, evidence, and valid time — in the **same
   transaction**. A mutation therefore cannot commit without its shadow
   record also committing.
4. **Sealing.** A single serialized drainer reads pending outbox rows in
   order, appends one immutable operation per outbox identity to NEDB,
   flushes the native batch, and only then marks the outbox rows with
   their journal sequence numbers. If sealing has not happened, the row
   remains visibly pending; the console exposes the current backlog.
5. **Custody accounting.** The source retains each envelope until NEDB
   seals its outbox identity. At any moment an event is in exactly one
   accounted state: awaiting delivery, delivered and awaiting seal, or
   sealed. This three-state accounting is what criterion A11 measures.
6. **Reading and verification.** Current state is read from PostgreSQL.
   Historical, valid-time, and causal views are read from the journal.
   Verification compares the two.

Design choices an evaluator should note:

- **Application-layer capture, not WAL capture.** The outbox is written by
  the application in the mutation's own transaction because it must carry
  `caused_by` — why the change happened. A PostgreSQL WAL stream shows
  what changed; it does not carry that causal reference.
- **Sealing is eventual by design.** There is a real, observable interval
  between a PostgreSQL commit and its NEDB seal. EdgeSim exposes that
  interval (backlog, custody counts) rather than hiding it. Claims about
  completeness are made at a drained head, or with the pending count
  explicitly accounted — never by assuming the interval is zero.
- **One writer owns the journal.** A single server process drains the
  outbox and owns the NEDB directory. This is a stated constraint of the
  demonstration, not a general property of NEDB.
- **Restart recovery uses native checkpoints.** On first start with an
  existing journal, NEDB builds
  `.edgesim/journal/checkpoints/native-live-v1.bin`; later starts load
  that checkpoint and the console reads the latest 100 journal entries
  for display. Full verification always checks the entire history.

## Trust and threat model

### What is trusted, what is checked

| Element | Treatment |
|---|---|
| PostgreSQL (application store) | **Not trusted for history.** It holds current state and can be changed directly, outside the application. Detecting exactly that is the purpose of the system. |
| NEDB journal directory | **Trust anchor of the demonstration.** A separate, single-node store on the same host. Its integrity is not assumed: chain verification checks content and continuity before any reconciliation result is reported. |
| Application / outbox path | Trusted to write the outbox row in the mutation transaction — and independently checked in evaluation: the acceptance runner installs its own PostgreSQL trigger, outside the application code, and reconciles trigger counts against outbox and journal (A1). |
| Simulated device keys | Session-local Ed25519 identities. A signature proves which simulation key produced an event. |
| Operator | In the demonstration the operator is the evaluator. Tamper controls are deliberate evaluation tools, not an attack simulation against a defended production system. |

### Threats addressed

- Direct UPDATE, DELETE, or timestamp change to a shadowed PostgreSQL
  table, made outside the application → detected and precisely reported
  by reconciliation (A2–A5), provided the journal is intact.
- Alteration of a sealed journal operation → detected by native chain
  verification (A7).
- Loss or duplication of events during a network partition → excluded by
  custody accounting and identity matching (A11).

### Threats **not** addressed

- **A physically false measurement.** A signed reading of 480 mm/s is
  faithfully journaled as 480 mm/s. The signature authenticates the
  simulation key, not the physical world. Verification establishes that
  the record was not changed after the fact — not that the measurement
  was ever physically possible.
- **An attacker who controls both stores and rewrites them consistently,**
  including recomputing the journal chain. EdgeSim's anchor is a separate
  directory on a single host; it does not provide external anchoring,
  replication, or witness cosigning.
- **Compromise of the host, the server process, or device session keys.**
- **Events that never reach the application.** Source queues are held in
  process memory. A partition preserves queued events; **stopping the
  process discards undelivered events.** Sealed and committed state is
  not affected, but in-flight source events are not durable in this
  demonstration.
- **Tables and systems outside the shadowed set** (see **Shadowed data**).

## Verification method

Verification produces two independent results, and the console reports
them separately. Conflating them would overstate the evidence.

1. **Hash-chain verification** — *Is the sealed history itself intact?*
   Native NEDB verification checks journal content and chain continuity
   over the entire history. If the chain fails, the comparison stops:
   a reconciliation result computed against a broken journal would not
   be evidence.
2. **PostgreSQL reconciliation** — *Does current application state match
   the sealed history?* A consistent PostgreSQL snapshot of the four
   shadowed tables is compared with the state replayed from the journal
   at its sealed head. Each divergence is reported with the table,
   record identity, kind (`changed` or `unjournaled_deletion`), the
   differing fields with both the PostgreSQL and journal values, and
   the journal sequence number of the record's last sealed operation.

Consequences an evaluator can rely on:

- A clean result requires **both** checks: chain passes **and** zero
  divergences.
- A tampered PostgreSQL with an intact journal yields: chain **PASS**,
  reconciliation **FAIL** with named divergences (A2–A5). That combination
  is the expected signature of an out-of-application edit.
- A tampered journal yields a chain **FAIL** (A7), regardless of what
  PostgreSQL contains.

The acceptance runner additionally installs an independent PostgreSQL
trigger (`review_mutations`) in its disposable database only, so that
completeness (A1) is measured by an observer that is not part of the
application under test.

## Acceptance evidence

The bundled evidence was produced by `scripts/acceptance.py` against
disposable, real PostgreSQL and NEDB stores — no mocks for either store —
and is reproduced in full, with per-criterion measurements, in
[`docs/review/README.md`](review/README.md) and
[`docs/review/acceptance.json`](review/acceptance.json).

Summary of the recorded run. Provenance: Linux, Python 3.12.16,
PostgreSQL 16.2, native NEDB 30.10.90; the run started at
2026-12-02T21:35:54.441697+00:00 and took 5.372 seconds; runtime and
runner SHA-256
`769a3411d6221d27d10b4e49f0f462fd848167be3b58aa1d7b81a8525da84ab5`.
The same provenance is summarised for evaluators in the
[README](../README.md#for-evaluators):

| ID | Result | One-line measured evidence |
|---|---|---|
| A1 | PASS | Independent trigger, outbox, and NEDB agreed on all mutations per run: 107 devices, 96 readings, 3 alerts, 8 operator actions; identities and outbox-to-sequence mapping matched |
| A2 | PASS | Sole divergence at seq 53: F-3 reading, PostgreSQL 18 mm/s vs. journal 480 mm/s; chain verified |
| A3 | PASS | Sole divergence: R-5 alert missing from PostgreSQL; journal record present, last operation seq 203 |
| A4 | PASS | Sole divergence at seq 117: `ack_at` backdated in PostgreSQL vs. sealed journal timestamp |
| A5 | PASS | All three edits together: exactly three divergences, at seqs 53, 117, 203; chain verified |
| A6 | PASS | Zero divergences after kill/restore and partition/heal, and in two successive application processes reopening the same stores |
| A7 | PASS | One altered unit (mm/s → cm/s) at seq 53 in a copied journal: copy fails native verification; original verifies |
| A8 | PASS | Replay at seq 121 matched the captured PostgreSQL snapshot across 24 devices, 41 readings, 1 alert, 4 actions; identical SHA-256 for both serializations |
| A9 | PASS | Believed view at the cutoff: 8 dark devices, R-5 161.31 kPa, no alert. Valid-time view after heal: 325 kPa and the alert at its source time |
| A10 | PASS | TRACE returned registration, reading, pipeline run, alert, operator action, acknowledgement — seqs 11, 53, 55, 56, 116, 117 — in order |
| A11 | PASS | Generated = sealed + held at 4 named samples and all 36 seal boundaries; all 46 held identities matched, in valid-time order |
| A12 | PASS | Three resets and full runs: identical seeded state, zero clean divergences, same three divergence classes after edits, chain verified each time |

A11 accounting in the recorded run:

| Sample | Generated | Sealed | Still held | Awaiting delivery | Delivered, awaiting seal |
|---|---:|---:|---:|---:|---:|
| Partitioned | 68 | 22 | 46 | 46 | 0 |
| Link restored | 68 | 22 | 46 | 0 | 46 |
| Partial seal | 68 | 33 | 35 | 0 | 35 |
| Fully sealed | 68 | 68 | 0 | 0 | 0 |

The Chromium browser rehearsal for the same build also passed the
isolated F-3 reveal, the 18-step walkthrough, evidence exports, and the
mobile layout. That is a user-interface rehearsal result, not an
acceptance criterion.

![Verification after the three direct database edits](reconciliation.webp)

## Reproduce a review finding

For A2, open the exported JSON and match the reading identity, field and last sealed sequence to the verification panel. For A8, compare both snapshot digests. For A9, keep the cutoff fixed and compare the R-5 value and alert presence in each view. When quoting a result, keep the JSON from that run with the report. Each fresh run generates new record identities and timestamps.

The integration suite uses a dedicated PostgreSQL account with permission to create disposable databases. Set `EDGESIM_TEST_DSN` for that account and run `python -m unittest discover -s tests -v`. Report the skip count alongside the result. Without the DSN, tests that need that connection skip.

To run a browser rehearsal from the repository root, install the local dependencies and browser:

```sh
python -m pip install -r requirements-local.txt playwright
python -m playwright install chromium
```

| Rehearsal | Command |
|---|---|
| Guided walkthrough, isolated reveal, exports and layout | `python -m scripts.browser_rehearsal` |
| Physical replacement and ownership guards | `python -m scripts.browser_rehearsal --fresh-stores-only` |
| Stop during suspended directory cleanup, then resume | `python -m scripts.recovery_shutdown_rehearsal` |
| Interrupt the launcher during suspended cleanup, then resume | `python -m scripts.recovery_shutdown_rehearsal --keyboard` |
| Large-store comparison and rewind | `python -m scripts.scale_rehearsal` |
| Blocked MANIFEST, shutdown and restart recovery | `python -m scripts.shutdown_rehearsal` |
