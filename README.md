# EdgeSim

A machine on the factory floor reported **480 mm/s**. Someone changed the PostgreSQL reading to **18 mm/s**. Which value triggered the alert? EdgeSim lets an evaluator make that edit, recover the original from NEDB, and follow the reading through the pipeline to the operator who acknowledged it.

The demo runs 24 synthetic devices across Outpost, Factory and Remote. PostgreSQL holds the current application records. Each application mutation writes an outbox row in the same transaction. A single writer seals that row into a separate native NEDB journal. During a network partition, the operator sees an old reading while the remote device keeps recording. After the link heals, you can replay both views at the same instant.

![Remote pressure before and after delayed readings arrived, shown at the same cutoff](docs/time-travel.png)

## For evaluators

The question this system answers is deliberately narrow: *if application records in PostgreSQL are changed outside the application, can a separately sealed NEDB journal detect the change, identify it precisely, and reconstruct what the records were — including for events that arrived late, after a network partition?* Everything in the repository is arranged so that question can be tested, not just asserted: both stores are real, the tamper is made by the evaluator, and the acceptance checks grade themselves against an independent PostgreSQL trigger the application does not control.

Read in this order:

1. **This README** — run the console, work the walkthrough, run the 12 checks yourself.
2. **[Evaluation method](docs/evaluation-method.md)** — the claims register (C1–C12, each mapped to the acceptance criterion that can fail it), the system model, the trust and threat model, and how verification works.
3. **[Acceptance evidence](docs/review/README.md)** — the bundled measurements by criterion, with the raw record in [acceptance.json](docs/review/acceptance.json).

| Bundled evidence | Recorded value |
|---|---|
| Acceptance result | **12 of 12 passed (A1–A12)** |
| Environment | Linux, Python 3.12.16, PostgreSQL 16.2, native NEDB 30.10.90 |
| Recorded run | Started 2026-12-02T21:35:54Z, 5.372 s; runtime and runner SHA-256 `769a3411d6221d27d10b4e49f0f462fd848167be3b58aa1d7b81a8525da84ab5` |
| Platform coverage | Windows desktop verified by the maintainer; Windows Server 2022 rehearsals linked under [Start the console](#start-the-console); macOS pending |
| Data | Synthetic only; the console binds to loopback and makes no outbound requests |

A fresh run will produce different record IDs, timestamps and sequence numbers from the bundled run. That is expected: cite the JSON exported from *your* run alongside any finding, and treat the bundled JSON as the record of its run only. Where this README and a run's JSON ever disagree, the JSON governs.

## Start the console

**Tested on Windows and Linux.** The maintainer verified the Windows desktop demo. Automated rehearsals also exercise the browser against real PostgreSQL and native NEDB on Windows Server 2022 with Python 3.12. The bundled A1–A12 report records its own Linux environment. macOS verification is pending. [Windows rehearsal](https://github.com/interchained/EdgeSim/actions/runs/46993071079) · [Acceptance evidence](docs/review/README.md)

Create a Python 3.12 environment in a new checkout.

```sh
git clone https://github.com/interchained/EdgeSim.git
cd EdgeSim
python -m venv .venv
```

Activate the environment in your shell.

| Shell | Command |
|---|---|
| Windows Git Bash | `source .venv/Scripts/activate` |
| Windows PowerShell | `.\.venv\Scripts\Activate.ps1` |
| Linux Bash | `source .venv/bin/activate` |

Set the NEDB environment for this shell, install the dependencies and start the launcher.

```sh
export NEDB_PORTAL_READS=1
export NITRO_NEDB_HYDRATION=true
export NEDB_FAST_FSYNC=1

python -m pip install -r requirements-local.txt
python -m demo
```

Open the [local console](http://127.0.0.1:8787). Wait for **Console ready** and a moving journal head. The launcher provisions PostgreSQL under `.edgesim/postgres` and opens the journal at `.edgesim/journal`. Later launches reopen the same pair. Hydration is enabled by default; the exports above are the configuration the rehearsals run under, so keep them set in the shell that serves the demo.

**Already have EdgeSim?** Stop the current launcher, activate your existing environment and pull the latest build.

```sh
git pull --ff-only origin main
python -m demo
```

## Walkthrough

### Give the evaluator the first click

1. Open **Try the live reveal** and select **Capture a fault**. Point out the F-3 reading and its sealed sequence.
2. Choose **Change PostgreSQL to 18 mm/s**. Ask the evaluator which value the original alert used.
3. Select **Reveal the original**. Read the two values side by side. PostgreSQL now says **18**. NEDB still says **480**. Choose **Save case evidence** to keep the result. This short case runs on disposable stores, so the live fleet is ready for the longer exercise.

### Take the live fleet through an outage

Open **Walkthrough** in Overview. Each action advances when its real prerequisite arrives. **Presenter notes** keeps the explanations after a toast disappears.

| Operator action | What to look for |
|---|---|
| **Inject F-3 fault**, then **Acknowledge F-3 alert** | A device tile identifies F-3. The alert in the incident feed is the item to acknowledge. If you already acknowledged it there, use **Next: Partition Remote** or **Continue from acknowledged F-3** when offered. |
| **Partition Remote**, then **Inject R-5 threshold** | Wait for all eight Remote devices to go dark. In **Event custody**, watch source events accumulate while the other sites continue reporting. The operator has no R-5 threshold alert yet. |
| **Heal Remote**, then **Verify starting records** | The buffered alert arrives. On a clean run the journal chain is intact and PostgreSQL matches at the sealed head. A backlog counts committed events still awaiting seal. |
| **Apply all three direct SQL edits**, then **Verify three edits** | Expect **PostgreSQL reconciliation failed**, an **intact** journal chain and exactly **three** divergent records. Inspect the F-3 value, the missing R-5 alert, and both acknowledgement timestamps. Each result identifies its last sealed sequence. |
| **Rewind before F-3 fault**, then **Trace F-3 reading** | Open the historical fleet and inspect the earlier state. **Return to live** exits the snapshot. Trace follows registration, reading, consuming pipeline run, alert, operator action and acknowledgement in sequence order. |
| **Compare Remote at partition time** | Both columns use the same cutoff. **Believed at the time** includes events that had arrived. **True at the source** includes later arrivals whose source time falls before that cutoff. |
| Hand over the controls for the remaining viewer steps | Create the second incident, let the evaluator choose one edit, and match the new finding to the record they changed. Earlier direct edits can still appear in the total. |

**Why can the chain pass after SQL tampering?** The two checks answer different questions. Chain verification checks the sealed NEDB history. Reconciliation compares current PostgreSQL records with that history. Three SQL edits should fail reconciliation while the journal stays intact. Criterion **A7** changes a sealed payload in a throwaway journal copy and checks that native chain verification detects the change.

### Explore another moment

- **Reconstruct this moment** opens the A9 example at the cutoff printed on the card. The evidence label tells you whether the measurements came from the bundled rehearsal or a session review. In the bundled run, the operator knew **161.31 kPa** and had no R-5 alert. After recovery, the same instant shows **325 kPa** and an alert. [Recorded A9 measurements](docs/review/README.md)
- **Rewind the live fleet** accepts an exact sequence. Choose **View fleet at sequence**. If you want to inspect an earlier completed page while your target loads, choose **View loaded fleet at #…**. The displayed sequence tells you which snapshot you opened.
- **Compare a live timestamp** captures a sealed head. It considers records through that head because a later arrival can describe an earlier event. The console prepares journal pages in the background and shows the prepared sequence, throughput and estimated remaining time on longer reads. Repeating a comparison reuses the prepared pages.

## Run and keep the evidence

Select **Evaluator review → Run 12 checks**. The review creates its own PostgreSQL and NEDB stores. Select an acceptance ID to inspect its measurements, then choose **Export report** or **Download JSON**. You can also run the same checks from the command line.

```sh
python -m scripts.acceptance --output review-results.json
```

| Criteria | What the evaluator checks |
|---|---|
| A1 | Independent mutation counts, outbox identities and sealed operations agree for each of the four business tables. |
| A2–A5 | Each direct edit produces its specified finding in isolation. Applying all three produces exactly three. |
| A6–A7 | Clean application activity reconciles after disruptions. Deliberate corruption of a journal copy fails native verification. |
| A8–A10 | Historical replay matches a captured SQL snapshot. Late arrivals change the valid-time view. Trace returns the full causal history. |
| A11–A12 | Source events remain accounted for across a partition and drain. Three reset-to-reveal runs produce the same verdicts. |

The bundled run passed **12/12** on PostgreSQL 16.2 and native NEDB 30.10.90. Sequence numbers, timestamps and record IDs belong to the run that produced them. [Measurements by ID](docs/review/README.md) · [Raw JSON](docs/review/acceptance.json) · [Architecture, trust assumptions and verification method](docs/evaluation-method.md)

**Scale rehearsal.** On a Linux host using temporary memory-backed storage, Chromium tested **150,024 sealed operations**. The console became ready in **2.621 s**, the first live comparison took **11.251 s**, the repeat took **0.531 s**, and a prepared rewind to **#1,668** took **0.113 s**. The test also checked the returned reading against PostgreSQL. With Playwright and Chromium installed, reproduce it with `python -m scripts.scale_rehearsal`. These are single-run browser measurements. [Scale evidence](docs/review/scale-rehearsal.json)

## Stop, reset and recover

| Control | Effect |
|---|---|
| **Pause simulation** | Pauses fleet generation and keeps the console open for inspection. |
| **Stop server** or **Ctrl+C** | Shuts down the launcher. The console shows **SYSTEM SHUTDOWN**. The terminal returns to its prompt after local services close. A second terminal can request the same stop with `python -m demo.stop`. |
| **Control deck → Harness → Reset demo** | Clears the live demo records and journal history, then reseeds the existing setup. |
| **Live demo stores → Run on fresh stores** | After confirmation, closes both stores, physically clears the dedicated data directories, starts a new PostgreSQL cluster and seals 24 fresh device registrations. The panel shows the completed steps and old and new PostgreSQL cluster IDs. |

**During a large replacement**, watch the current step. PostgreSQL shutdown shows the process ID and elapsed time. Directory inspection and removal report entry counts and measured rates as work advances. The launcher prints progress during recovery, so the terminal also shows where it is spending time.

**If you stop halfway through cleanup**, leave `.edgesim` in place. Start `python -m demo` again. The launcher reads the saved replacement intent and resumes the confirmed work. A dropped browser connection retries automatically. A successful restart ends with a new fleet and an advancing sealed head.

**Measured shutdown during cleanup.** A Windows Server 2022 rehearsal suspended the cleanup worker during deletion of a 16,384-file fixture. **Stop server** returned in **1.00 s** and a console interrupt (Ctrl+Break) returned in **1.17 s**. After each interruption the next launch finished the replacement and brought up 24 devices. [Windows shutdown and restart log](https://github.com/interchained/EdgeSim/actions/runs/46995101506)

**If the physical reset stops at the ownership check**, read the displayed reason. Physical replacement applies to the default launcher-managed directories. An additional database in the cluster blocks deletion. For an externally managed PostgreSQL instance, use a dedicated `edgesim` database, set `DEMO_DATABASE_URL`, and launch with `python -m demo.server`.

## What the evidence establishes — and what it does not

Established by the bundled run, and reproducible by a fresh one:

- The shadow is complete for the four tables it covers: mutation, outbox row and sealed operation agree in count and identity, measured independently (A1).
- Direct PostgreSQL edits, deletions and backdating are each reported as exactly the divergences they are — record, field, both values, sealed sequence — and clean runs report none, even after partitions, kills and restarts (A2–A6).
- The sealed history is itself tamper-evident, and it can rebuild an earlier state exactly, separate what was believed at a moment from what was true at that moment, and walk an incident's causal chain end to end (A7–A10).
- Nothing generated at a partitioned site is lost or duplicated in the drain, and the whole exercise resets and repeats with the same verdicts (A11–A12).

Not established, and not claimed:

- **That any measurement was physically true.** A signed 480 mm/s reading is journaled as 480 mm/s. Signing identifies the simulation key that produced an event; verification proves the record was not altered after sealing. Neither authenticates a sensor.
- **Protection against an attacker who holds both stores.** The journal is a separate directory on the same host, checked by its own chain. There is no replication, external anchoring or witness cosigning in this system, and a consistent rewrite of both stores is outside the model — see the threat model in the [evaluation method](docs/evaluation-method.md).
- **Production readiness.** EdgeSim is a single-node demonstration on synthetic data. It asserts no compliance with any law, regulation or industry standard, and its scale figures are single-run browser measurements from a memory-backed rehearsal host — descriptive, not a benchmark.
- **Durability of events that never arrived.** Undelivered source events live in simulator memory and are discarded if the process stops. Delivered and sealed state is what the recovery rehearsals cover.
- **Anything about unshadowed data.** Only **devices, readings, alerts and operator actions** are shadowed. Tables outside that set are outside every claim here.

## Scope, security and data handling

EdgeSim binds to loopback and is an evaluation tool, not a hardened service: it has no multi-user access control and should not be exposed to a network. Database connection strings are supplied by the operator through environment variables and are never stored in the repository — point `DEMO_DATABASE_URL` and `EDGESIM_TEST_DSN` only at dedicated databases. Simulated devices use session-local signing keys. Production assurance would require additional evidence about the host, sensor authenticity, external anchoring, durable device queues and operating controls.

The local recovery path uses an exclusive, unencrypted loose-object journal, so do not reuse this configuration for data that needs confidentiality. If your shell also serves another NEDB project, start EdgeSim in a shell with its default storage settings. The loader reports incompatible packed storage, shared-open or encryption settings before opening the journal.

**Reproducibility notes.** The acceptance runner and the rehearsals provision their own disposable stores and remove them afterwards. When reporting test results, report the skip count with them: database tests skip when `EDGESIM_TEST_DSN` is absent, and a skipped test is not a passed test. The commands for every rehearsal — browser, scale, shutdown, recovery, terminal — are tabulated at the end of the [evaluation method](docs/evaluation-method.md#reproduce-a-review-finding).

**Licensing in brief.** EdgeSim is under [BUSL-1.1](LICENSE) with the Interchained NEDB additional use grant: production use without a further licence only below the annual-revenue threshold stated in the licence, no managed/hosted offering, and a change date of 2030-09-11 after which the Apache License, Version 2.0 applies to EdgeSim's own source. That summary is not the licence; read `LICENSE` itself. Dependencies are inventoried in [Third-party components](THIRD_PARTY.md).

**Terms used here.** *Sealed* — appended to the NEDB journal, flushed, and assigned a sequence number. *Valid time* — when an event was true at its source; *transaction time* — when the system learned of it; late events separate the two, which is what `VALID AS OF` exposes. *Custody* — where a source event sits before sealing: awaiting delivery, delivered and awaiting seal, or sealed. The full glossary and component map are in the [evaluation method](docs/evaluation-method.md).

[Presenter runbook](RUNBOOK.md) · [License and NEDB additional use grant](LICENSE) · [Third-party components](THIRD_PARTY.md)

Feedback and issues are welcome. When opening a pull request, include the steps you ran and the result you observed.
