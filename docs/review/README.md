# EdgeSim acceptance evidence · December 2, 2026

**11 PASS, 1 FAIL.** The open item is A11. The subject is EdgeSim runtime commit `91e7fbf8f011ecf9abfb67a4b06ede05bff3dac1`. The checks ran on Linux with PostgreSQL 16.2 and native nedb-engine 30.10.90. [Machine-readable measurements](acceptance.json) include the full record identifiers, sequence numbers, timestamps and per-round outcomes.

| ID | Verdict | Observed evidence |
|---|---|---|
| A1 | PASS | An independent PostgreSQL trigger counted 107 device, 96 reading, 3 alert and 8 operator-action mutations. The outbox and journal matched each count, including record identity, operation kind and outbox-to-sequence mapping. The chain passed. |
| A2 | PASS | Editing only F-3's vibration reading yielded one difference at seq 53. PostgreSQL held 18 mm/s and NEDB held 480 mm/s. The chain passed. |
| A3 | PASS | Deleting only the R-5 alert yielded one unjournaled deletion. Its last journal operation was seq 203. The chain passed. |
| A4 | PASS | Backdating only the acknowledgement yielded one difference at seq 117. PostgreSQL held 20:37:52.463235Z and NEDB held 20:39:07.087229Z. The chain passed. |
| A5 | PASS | All three edits yielded exactly three differences at sequences 53, 117 and 203. The chain passed. |
| A6 | PASS | After kill/restore and partition/heal, reconciliation returned zero differences. Two successive server processes opened the same stores and independently returned zero differences. |
| A7 | PASS | Changing one stored unit from mm/s to cm/s in the copied operation at seq 53 made verification fail on the copy. The original verified successfully. |
| A8 | PASS | A four-table snapshot at seq 121 included 24 devices, 41 readings, 1 alert and 4 actions. Replaying seq 121 at head 214 matched every row. Both serializations produced SHA-256 b172a648bce9bb154e052d69cc80352fe4db09f1f5135c9e4c946efacc21b107. |
| A9 | PASS | At cutoff 20:39:01.903230Z the believed view at seq 166 showed eight dark devices, an older R-5 pressure of 161.31 kPa and no R-5 alert. After heal, VALID AS OF the same instant recovered 325 kPa and the alert at source time 20:38:50.809521Z. |
| A10 | PASS | Native TRACE returned F-3 registration (11), reading (53), consuming pipeline (55), alert (56), operator action (116) and acknowledgement (117), in sequence order. |
| A11 | **FAIL** | Immediately after heal, the source counter was 68, NEDB had sealed 22 and the device queue held 0. The remaining 46 had committed to the PostgreSQL outbox. All 46 later matched their original identities and source timestamps exactly, with no duplicates, and sealed in valid-time order. |
| A12 | PASS | Three resets each yielded 24 seeded devices and zero readings, alerts and operator actions. Each run went from zero divergences to the same three divergence classes and passed chain verification. Three separate 18-step Chromium rehearsals also passed the audience edit, temporal comparison, mobile width and UI reset. |

## A11 sampling record

| Sample | Generated at Remote | Sealed in NEDB | Device queue | Committed, awaiting seal |
|---|---:|---:|---:|---:|
| During partition | 68 | 22 | 46 | 0 |
| Heal returned, before drain | 68 | 22 | 0 | 46 |
| Partial drain | 68 | 33 | 0 | 35 |
| Drain complete | 68 | 68 | 0 | 0 |

The source releases an event when the application transaction commits. Sealing happens later. Pausing the drainer between those two events produces a counterexample to the two-term invariant. The final accounting and replay order passed. A decision to include the outbox in the invariant changes the acceptance criterion and belongs to the reviewer.

## Reproduce

With the local dependencies installed, run the following from the checkout. Both commands provision disposable real stores. The acceptance command writes the evidence before returning a nonzero status for any failed criterion.

```sh
python -m scripts.review
python -m scripts.acceptance --output review-results.json
```

For the separate browser run, follow the Playwright setup in the project README and run `python scripts/browser_rehearsal.py`. Timestamps, record identifiers and process identifiers are run-specific. Tests use simulated source times and independently observed journal transaction times.

## Windows launcher regression

On a disposable Linux copy of the packaged PostgreSQL installation, removing its named timezone files reproduced the reported FATAL error for TimeZone UTC. The patched connection used PostgreSQL's built-in GMT. A -05:00 input of 15:00 normalized to 20:00Z. All 12 automated tests and the Chromium walkthrough passed in this configuration. Native Windows execution of the patched build remains unverified.
