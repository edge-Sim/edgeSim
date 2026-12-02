# EdgeSim presenter runbook

Install the local dependencies once with `python -m pip install -r requirements-local.txt`. Run `python -m demo` and open `http://127.0.0.1:8787`.

**Hand the controls to the evaluator.** Open **Try the live reveal** and let them choose **Capture a fault**, **Change PostgreSQL to 18 mm/s** and **Reveal the original**. Ask which reading they would rely on before the last click. PostgreSQL shows 18. NEDB still has the original 480, with the sequence and hash behind it. The case uses disposable stores and can run alongside a live fleet. **Save case evidence** downloads that run.

For the longer fleet exercise, use **Walkthrough** and leave presenter toasts enabled. **Presenter notes** keeps the explanations available after a toast clears. The manual steps below assume a fresh fleet.

| Step | Presenter action | Observation |
| --- | --- | --- |
| 1 | Reset the demo. Confirm the reset, then let two ticks pass. | Three sites show eight devices each. The journal head advances. The backlog shows how many committed mutations still await sealing. |
| 2 | Inject the impossible F-3 reading. Select the new alert and acknowledge it. | F-3 reported 480 mm/s. The pipeline recorded the reading and the alert records which run raised it. |
| 3 | Partition Remote. Inject the R-5 threshold incident. Wait until all eight Remote devices are dark, let the shadow backlog drain, then record the current wall-clock time including seconds. | Outpost and Factory keep reporting. Remote devices generate events locally, and the live incident feed has no R-5 threshold alert yet. Use a time after the threshold event and before healing for the later comparison. |
| 4 | Heal the partition. | The R-5 alert arrives. Its source time falls inside the partition window. |
| 5 | Select **Verify records**. | The chain passes and reconciliation finds zero divergent records. |
| 6 | In the direct database access panel, apply all three edits. Verify again. | The headline reads **PostgreSQL reconciliation failed**. The chain is intact. The report shows the 480 → 18 reading, the missing R-5 alert, and an acknowledgement dated before its alert. Record identities and journal sequence numbers locate the evidence. |
| 7 | Scrub the historical sequence slider to before F-3's fault, through its acknowledgement, and then to head. Return to live. | The incident develops in sealed sequence order. Direct edits to Postgres occupy no journal sequence. |
| 8 | Trace the F-3 incident. | Inspect the device, reading, pipeline run, alert, operator action and acknowledgement. Follow the sequence numbers. |
| 9 | Compare believed and true for the recorded time inside the partition. | The earlier transaction-time view lacks the R-5 alert. The valid-time view includes the recovered source report. |
| 10 | Give the viewer a fresh target. Reset, repeat steps 2–4, and invite them to apply one direct edit and verify. | The report identifies just that edit. A fresh incident is necessary because a deleted alert cannot be deleted twice. |

Open **Evaluator review → Run 12 checks** to execute the acceptance matrix in the console. Select any ID to see the measurements, or export a printable report and the underlying JSON.

For an independent repeatability check, set `EDGESIM_TEST_DSN` to a PostgreSQL connection with permission to create temporary test databases, then run `python -m unittest discover -s tests -p test_rehearsal.py -v`. The rehearsal creates a uniquely named database and a temporary NEDB directory, exercises three resets, and removes its database when it finishes.

To reset an offline instance, stop the server and run `python -m demo.reset` with the same database connection and journal directory. The web control stops its workers before reset. Both reset paths remove the demonstration history.

The trust anchor is the separate, single-node NEDB directory. The application captures provenance for the four shadowed tables. The simulator buffers source events in memory during a link partition. Stopping the simulator discards undelivered events. CPU verification checks the local journal. It does not authenticate the physical sensor or its measurements.
