# EdgeSim acceptance evidence

**12 of 12 checks passed.** The spec ran on Linux with PostgreSQL 16.2 and native NEDB 30.10.90. The recorded run began at 2026-12-02T21:35:54.441697+00:00 and took 5.372 seconds. [Download the measurements](acceptance.json).

| ID | Result | Measured evidence |
|---|---|---|
| A1 | PASS | Across three scripted runs, the independent trigger, outbox and NEDB agreed on all 107 device, 96 reading, 3 alert and 8 operator-action mutations per run. Operation identities and mappings matched. |
| A2 | PASS | The F-3 reading was the sole difference at sequence 53. PostgreSQL held 18 mm/s and NEDB held 480 mm/s. The chain verified. |
| A3 | PASS | The R-5 alert was the sole difference. PostgreSQL had no row. Its journal record was present at sequence 203. |
| A4 | PASS | The sole changed field was `ack_at` at sequence 117. PostgreSQL held 2026-12-02T21:34:45.000485Z and NEDB held 2026-12-02T21:35:59.236047Z. |
| A5 | PASS | All three edits together produced exactly three differences at sequences 53, 117 and 203. The chain verified. |
| A6 | PASS | The clean run reconciled after kill/restore and partition/heal. Two successive application processes reopened the same stores and each reported zero differences. |
| A7 | PASS | Changing one operation in a throwaway journal from mm/s to cm/s at sequence 53 caused native verification to fail. The original verified. |
| A8 | PASS | At head 214, replay of sequence 121 matched the captured PostgreSQL state across 24 devices, 41 readings, 1 alert and 4 actions. Both snapshots hashed to `a139137661d1a3f9f381a2da1249e804c203c4fef6d5a8edd7ebaaaabab78a0f`. |
| A9 | PASS | At 2026-12-02T21:35:55.960834+00:00, the arrival-time view had eight dark devices, R-5 at 161.31 kPa and no R-5 alert. After heal, VALID AS OF recovered 325 kPa and the alert at 2026-12-02T21:35:46.404930Z. |
| A10 | PASS | Native TRACE returned device registration (11), F-3 reading (53), consuming pipeline (55), alert (56), operator action (116) and acknowledgement (117), in sequence order. |
| A11 | PASS | All 46 queued source identities matched the sealed events in valid-time order. Generated equaled sealed plus held at four named samples and all 36 individual seal boundaries checked. |
| A12 | PASS | Three resets produced 24 seeded devices and zero readings, alerts or actions. Each full run returned zero differences before the edits and the same three differences after them. Every chain verified. |

## A11 partition accounting

The source keeps each envelope through delivery and releases it when the journal seals it. The last two columns divide the envelopes still held by the source.

| Sample | Generated | Sealed | Still held | Awaiting delivery | Delivered, awaiting seal |
|---|---:|---:|---:|---:|---:|
| Partitioned | 68 | 22 | 46 | 46 | 0 |
| Link restored | 68 | 22 | 46 | 0 | 46 |
| Partial seal | 68 | 33 | 35 | 0 | 35 |
| Fully sealed | 68 | 68 | 0 | 0 | 0 |

## Reproduce

With the local dependencies installed, open **Evaluator review → Run 12 checks** or run the acceptance script. It provisions disposable real PostgreSQL and NEDB stores. Record IDs and timestamps change between runs.

```sh
python -m scripts.acceptance --output review-results.json
```

Runtime and runner SHA-256: `769a3411d6221d27d10b4e49f0f462fd848167be3b58aa1d7b81a8525da84ab5`. The Chromium rehearsal also passed the isolated F-3 reveal, 18-step walkthrough, exports and mobile layout. The acceptance JSON above records the Linux run. The maintainer verified the local demo on Windows. The Windows Server 2022 browser rehearsal also exercised physical replacement, a delayed PostgreSQL shutdown, browser reconnection and sealing a new reading. [Windows execution log](https://github.com/interchained/EdgeSim/actions/runs/46993071079).

A separate Windows run froze the directory cleanup process mid-deletion. Browser Stop exited in 1.00 s and a Windows console interrupt (Ctrl+Break) exited in 1.17 s. Both restarts finished the saved replacement and produced a running 24-device fleet. [Windows interrupted-recovery log](https://github.com/interchained/EdgeSim/actions/runs/46995101506).
