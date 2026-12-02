window.Evaluator = (() => {
  "use strict";
  const byId = id => document.getElementById(id);
  const checks = {
    A1: ["Shadow completeness", "Capture", "An independent PostgreSQL trigger counts each business mutation. The outbox identities and NEDB sequences must account for every one."],
    A2: ["Edited reading", "Tamper detection", "Change the F-3 vibration reading in PostgreSQL. Verify must identify the field, both values and the last journal sequence."],
    A3: ["Deleted alert", "Tamper detection", "Delete the R-5 alert from PostgreSQL. Verify must identify exactly one missing record."],
    A4: ["Backdated acknowledgement", "Tamper detection", "Move the F-3 acknowledgement before the alert was raised. Compare the two recorded timestamps."],
    A5: ["Three direct edits", "Tamper detection", "Apply all three SQL edits together and reconcile the four business tables against the journal."],
    A6: ["Clean restarts", "Negative control", "Verify the clean fleet after link and device recovery, then reopen both stores in two separate application processes."],
    A7: ["Altered journal copy", "Negative control", "Change one operation payload in a disposable copy and execute native chain verification on the altered store."],
    A8: ["Sequence replay", "Temporal evidence", "Reconstruct all four shadowed tables from NEDB at the sequence of an earlier PostgreSQL snapshot."],
    A9: ["Two views of Remote", "Temporal evidence", "Compare the last report available during the partition with the source-time record recovered after the link returned."],
    A10: ["Causal trace", "Provenance", "Trace the F-3 reading through its device, pipeline, alert and operator acknowledgement in sequence order."],
    A11: ["Partition recovery", "Event custody", "Follow the original Remote events from the devices through PostgreSQL commit to a durable NEDB receipt."],
    A12: ["Three repeat runs", "Repeatability", "Reset and reseed both stores before each run. Compare the clean and tampered Verify results across all three runs."]
  };
  const ids = Object.keys(checks);
  const colors = ["sealed", "awaiting", "transit"];
  const names = ["Sealed", "Awaiting seal", "Awaiting delivery"];
  let api, current, selected = "A11", timer, generation = 0, displayed, busy = false;
  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = String(text);
    return node;
  }
  function stamp(value) {
    return value ? String(value).replace("T", " ").replace(/(Z|\+00:00)$/, " UTC") : "—";
  }
  const chain = value => value === true ? "Pass" : value === false ? "Fail" : "Unavailable";
  const qty = value => Number.isFinite(value) ? value.toLocaleString("en-US") : "—";
  const note = text => el("p", "rv-note", text);
  const pending = () => ["running", "cancelling"].includes(current?.state);

  function paintBar(bar, values) {
    const total = values.reduce((n, v) => n + v, 0);
    [...bar.children].forEach((part, i) => {
      part.style.width = total ? (100 * values[i] / total) + "%" : "0";
    });
  }
  function custody(state) {
    if (!state) return;
    const values = [state.sealed, state.awaiting_seal, state.in_transit];
    ["produced", ...colors].forEach((key, i) => {
      byId("custody-" + key).textContent = qty(i === 0 ? state.generated : values[i - 1]);
    });
    paintBar(byId("custody-bar"), values);
  }
  function table(headers, rows) {
    const box = el("div", "rv-tablebox"), t = el("table", "rv-table");
    const head = t.createTHead().insertRow();
    for (const h of headers) {
      const cell = el("th", "", h);
      cell.scope = "col";
      head.append(cell);
    }
    const body = t.createTBody();
    for (const row of rows) {
      const tr = body.insertRow();
      for (const val of row) tr.insertCell().textContent = val ?? "—";
    }
    box.append(t);
    return box;
  }
  function pair(first, second) {
    const container = el("div", "rv-comparison");
    for (const [label, value, extra] of [first, second]) {
      const box = el("div", "rv-reading");
      box.append(el("small", "", label), el("strong", "", value));
      if (extra) box.append(el("code", "", extra));
      container.append(box);
    }
    return container;
  }
  function key() {
    const k = el("div", "rv-key");
    colors.forEach((cls, i) => k.append(el("span", cls, names[i])));
    return k;
  }
  function partition(e) {
    const chart = el("div", "rv-samples");
    for (const sample of e.samples) {
      const row = el("div", "rv-sample"), bar = el("div", "rv-bar");
      colors.forEach(c => bar.append(el("i", c)));
      bar.setAttribute("aria-hidden", "true");
      paintBar(bar, [sample.sealed, sample.committed_awaiting_seal, sample.in_transit]);
      row.append(el("span", "", sample.stage), bar, el("span", "rv-stage", sample.sealed + " / " + sample.generated + " sealed"));
      chart.append(row);
    }
    const sampled = e.single_op_checks || [];
    return [chart, key(), table(["Sample", "Generated", "NEDB", "Held at source"], e.samples.map(
      s => [s.stage, s.generated, s.sealed, s.source_queued])),
      note(qty(e.replayed) + " events replayed · " + (e.source_time_order ? "source-time order preserved" : "source-time order failed")
        + " · " + (e.identities_and_multiplicities_match ? "event identities matched" : "event identity mismatch")),
      note(qty(sampled.filter(p => p.passed).length) + " / " + qty(sampled.length) + " additional single-operation boundaries passed.")];
  }
  function details(id, e) {
    if (id === "A11") return partition(e);
    if (id === "A1") {
      return [table(["Business table", "Trigger", "Outbox", "NEDB"],
        Object.entries(e.counts).map(([name, values]) => [name, ...values])),
        note((e.exact_identity_mapping ? "Every outbox identity matched a journal sequence." : "Outbox identity mismatch detected.")),
        ...((e.runs || []).length ? [table(["Run", "Identity and count checks"], e.runs.map(r => [r.run, chain(r.passed)]))] : [])];
    }
    if (["A2", "A3", "A4", "A5"].includes(id)) {
      const items = [note("NEDB chain " + chain(e.chain_ok) + " · head #" + e.head + " · " + (e.divergences?.length ?? "—") + " divergences")];
      for (const diff of e.divergences || []) {
        for (const [field, values] of Object.entries(diff.fields || {})) {
          const unit = diff.table === "readings" && field === "value" ? " mm/s" : "";
          items.push(pair(["PostgreSQL", stampValue(values.postgres) + unit, field],
                          ["NEDB", stampValue(values.journal) + unit, "Last operation #" + diff.seq]));
        }
        if (!Object.keys(diff.fields || {}).length) {
          const missing = diff.kind === "unjournaled_deletion";
          items.push(pair(["PostgreSQL", missing ? "Missing" : "Present", diff.table],
                          ["NEDB", missing ? "Present" : "Missing", diff.seq == null ? "" : "Last operation #" + diff.seq]));
        }
        items.push(el("code", "rv-hash", diff.record_id));
      }
      return items;
    }
    if (id === "A6") {
      const stages = [["After heal", e.after_heal], ...e.separate_app_processes.map((run,i) => ["Restart " + (i + 1) + " · PID " + run.pid, run])];
      return [table(["Inspection", "Head", "Chain", "Divergences"],
        stages.map(([name,r]) => [name, r.head, chain(r.chain_ok), r.divergences?.length ?? "—"]))];
    }
    if (id === "A7") return [pair(["Original journal", chain(e.intact_original), "Integrity check"],
                                   ["Altered copy", chain(e.altered_copy), "Native verify()"]),
                               note("Operation #" + e.seq + " · " + e.mutation)];
    if (id === "A8") return [note("Capture #" + e.mid_seq + " · replay executed at head #" + e.later_head),
      table(["Shadowed table", "Snapshot rows"], Object.entries(e.rows)),
      note("PostgreSQL snapshot · SHA-256"), el("code", "rv-hash", e.pg_sha256),
      note("NEDB replay · SHA-256"), el("code", "rv-hash", e.replay_sha256)];
    if (id === "A9") return [note("Cutoff " + stamp(e.cutoff)),
      pair(["Believed at #" + e.believed_seq, e.believed.pressure + " kPa", "R-5 · " + e.believed.alert_times.length + " alerts"],
           ["Valid at cutoff", e.valid_as_of.pressure + " kPa", "R-5 · " + e.valid_as_of.alert_times.length + " alerts"]),
      table(["Observation", "Believed at cutoff", "Recovered after heal"], [
        ["Reading time", stamp(e.believed.reading_time), stamp(e.valid_as_of.reading_time)],
        ["Alert time", stamp(e.believed.alert_times[0]), stamp(e.valid_as_of.alert_times[0])],
        ["Dark devices", e.believed.dark, e.valid_as_of.dark]])];
    if (id === "A10") return [table(["Sequence", "Operation", "Record"], e.map(op => ["#" + op.seq, op.event_kind, op.record_id]))];
    return [table(["Run", "Seed", "Clean differences", "After edits", "Chain"],
      e.map(r => [r.run, chain(r.seed_verified), r.clean, r.all_edits, chain(r.chain)]))];
  }
  function stampValue(value) {
    return typeof value === "string" && value.includes("T") ? stamp(value) : String(value);
  }
  function drawDetail(panel, id, record, raw) {
    panel.replaceChildren();
    const [name, category, description] = checks[id];
    panel.append(el("div", "rv-eyebrow", id + " / " + category));
    const title = el("div", "rv-title");
    const result = record?.verdict || "Unmeasured";
    title.append(el("h3", "", name), el("span", "rv-verdict " + (result === "PASS" ? "rv-success" : "rv-failure"), result));
    panel.append(title, el("p", "rv-description", description));
    if (!record) return;
    panel.append(...details(id, record.evidence));
    if (raw) {
      const section = el("details");
      section.append(el("summary", "", "Inspect measured JSON"), el("pre", "", JSON.stringify(record, null, 2)));
      panel.append(section);
    }
  }
  function choose(id) {
    selected = id;
    byId("rv-list").querySelectorAll("button").forEach(button => {
      button.setAttribute("aria-pressed", String(button.dataset.check === id));
    });
    drawDetail(byId("rv-detail"), id, (pending() ? current.measurements : current?.report?.criteria)?.[id], true);
  }
  function verdictCount(report) {
    return ids.filter(id => report?.criteria?.[id]?.verdict === "PASS").length;
  }
  function metadata(report) {
    return [stamp(report.at), report.platform, "PostgreSQL " + report.postgres, "NEDB " + report.nedb_engine].join(" · ");
  }
  function render() {
    const report = current.report;
    const active = pending();
    const records = active ? current.measurements : report?.criteria;
    ReviewSignals.update(current, records || {}, choose);
    const fresh = current.origin === "session";
    const displayKey = active ? current.run_id + "/" + current.completed.length : current.origin + "/" + (report?.at || "");
    if (displayKey !== displayed) {
      displayed = displayKey;
      const passes = verdictCount({criteria:records});
      byId("rv-score").textContent = report ? passes + " / " + ids.length : "—";
      byId("rv-score").classList.toggle("issue", Boolean(active ? Object.values(records || {}).some(r => r.verdict === "FAIL") : report && passes !== ids.length));
      byId("rv-origin").textContent = active ? "Measuring on fresh stores" : report ? (fresh ? "Measured in this session" : "Bundled rehearsal") : "No completed review";
      byId("rv-meta").textContent = active ? "Live observations from the isolated run" : report ? metadata(report) : "";
      const hash = active ? null : report?.source_sha256;
      byId("rv-build").textContent = hash ? "Source SHA-256 · " + hash.slice(0, 16) : "";
      byId("rv-build").title = hash || "";
      for (const button of byId("rv-list").children) {
        const verdict = records?.[button.dataset.check]?.verdict;
        const badge = button.lastChild;
        badge.textContent = verdict === "PASS" ? "✓" : verdict === "FAIL" ? "×" : "·";
        badge.className = verdict === "PASS" ? "rv-success" : "rv-failure";
        button.setAttribute("aria-label", button.dataset.check + " " + checks[button.dataset.check][0] + ", " + (verdict || "unmeasured"));
      }
      choose(selected);
    }
    const box = byId("rv-progress"), status = byId("rv-status");
    box.hidden = current.state === "idle";
    box.classList.toggle("error", current.state === "error");
    byId("rv-count").hidden = !active;
    byId("rv-count").value = current.completed.length;
    if (current.state === "running") status.textContent = current.stage + " · " + current.completed.length + " / 12";
    if (current.state === "cancelling") status.textContent = "Cancelling and closing the disposable stores…";
    if (current.state === "error") status.textContent = "Run stopped · " + current.error;
    if (current.state === "cancelled") status.textContent = "Run cancelled. The last completed report is shown.";
    if (current.state === "complete") status.textContent = "Run completed in " + report.elapsed_seconds + " s.";
    byId("rv-run").disabled = active || busy;
    byId("rv-cancel").hidden = !active;
    byId("rv-cancel").disabled = current.state === "cancelling" || busy;
    byId("rv-json").disabled = active || !report;
    byId("rv-export").disabled = active || !report;
  }
  function problem(error) {
    const box = byId("rv-progress");
    box.hidden = false;
    box.classList.add("error");
    byId("rv-count").hidden = true;
    byId("rv-status").textContent = error.message;
  }
  async function update(endpoint = "review", body) {
    const token = ++generation;
    clearTimeout(timer);
    if (body !== undefined) {
      busy = true;
      byId("rv-run").disabled = byId("rv-cancel").disabled = true;
    }
    try {
      const result = await api(endpoint, body);
      if (token !== generation) return;
      current = result;
      busy = false;
      render();
    } catch (error) {
      if (token !== generation) return;
      busy = false;
      if (current) render();
      else byId("rv-run").disabled = false;
      problem(error);
    }
    if (byId("review-dialog").open && pending()) timer = setTimeout(() => update(), 500);
  }
  function open(id) {
    if (id) choose(id);
    const dialog = byId("review-dialog");
    if (!dialog.open) dialog.showModal();
    update();
  }
  function download(blob, extension) {
    const a = el("a");
    a.href = URL.createObjectURL(blob);
    const date = current.report.at.slice(0, 19).replace(/:/g, "-");
    a.download = "EdgeSim-evidence-" + date + "Z." + extension;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  }
  function exportReport() {
    const report = current.report;
    const doc = document.implementation.createHTMLDocument("EdgeSim · Evaluator report");
    doc.documentElement.lang = "en";
    const style = doc.createElement("style");
    style.textContent = reportStyle;
    doc.head.append(style);
    const heading = el("header");
    heading.append(el("div", "rv-eyebrow", "INTERCHAINED / EDGESIM"), el("h1", "", "Evaluator report"),
      el("strong", "", verdictCount(report) + " of 12 acceptance checks passed"),
      note(metadata(report)), note("Python " + report.python + " · " + report.elapsed_seconds + " s · " + (current.origin === "session" ? "Measured in this session" : "Bundled rehearsal")),
      note("Runtime and runner SHA-256"), el("code", "rv-hash", report.source_sha256 || "Unavailable"));
    doc.body.append(heading);
    for (const id of ids) {
      const section = el("section");
      drawDetail(section, id, report.criteria[id], false);
      doc.body.append(section);
    }
    download(new Blob(["<!doctype html>\n", doc.documentElement.outerHTML], {type:"text/html;charset=utf-8"}), "html");
  }
  const reportStyle = `
    :root { color-scheme:light; font:15px/1.45 system-ui,sans-serif; color:#182532; background:#fff; }
    body { max-width:850px; margin:auto; padding:32px 5%; } h1 { font-size:36px; letter-spacing:-.04em; margin:6px 0; }
    h3 { margin:0; font-size:23px; } header,section { padding:20px 0; border-bottom:1px solid #aeb7bf; }
    .rv-eyebrow { font:12px monospace; letter-spacing:.08em; color:#405770; text-transform:uppercase; }
    .rv-title,.rv-comparison,.rv-key,.rv-sample { display:flex; align-items:center; gap:14px; }
    .rv-title { justify-content:space-between; } .rv-verdict { font:bold 13px monospace; }
    .rv-success { color:#145b4f; } .rv-failure { color:#923628; } .rv-note { margin:7px 0; }
    .rv-table { border-collapse:collapse; width:100%; margin:12px 0; font:13px/1.4 monospace; }
    th,td { border-bottom:1px solid #cfd4da; padding:6px 9px 6px 0; text-align:left; overflow-wrap:anywhere; }
    .rv-reading { padding:10px 14px; border-left:3px solid #57758e; flex:1; min-width:0; }
    .rv-reading:nth-child(2) { border-color:#ad823e; } .rv-reading strong,.rv-reading small,.rv-reading code { display:block; overflow-wrap:anywhere; }
    .rv-reading strong { font:600 19px monospace; margin:5px 0; } .rv-hash { display:block; overflow-wrap:anywhere; margin:5px 0; color:#314c64; }
    .rv-sample { margin:5px 0; } .rv-sample>span:first-child { width:105px; } .rv-bar { flex:1; height:9px; display:flex; background:#e3e9ed; }
    .sealed { --swatch:#b1884d; } .awaiting { --swatch:#6889a9; } .transit { --swatch:#9da8b2; }
    .rv-bar i,.rv-key span::before { background:var(--swatch); } .rv-key { flex-wrap:wrap; font-size:12px; } .rv-key span::before { content:""; display:inline-block; width:8px; height:8px; margin-right:5px; }
    @media print { @page { margin:12mm; } body { padding:0; font-size:10pt; } h1 { font-size:24pt; } h3 { font-size:16pt; } header,section { break-inside:avoid; padding:10px 0; } th,td { font-size:8.5pt; } * { print-color-adjust:exact; } }
    @media(max-width:540px){ body{padding:16px 4%;} .rv-comparison{align-items:stretch;} .rv-reading{padding:7px;} .rv-sample{gap:5px;} }`;
  function init(request) {
    api = request;
    const list = byId("rv-list");
    for (const id of ids) {
      const button = el("button");
      button.dataset.check = id;
      button.append(el("span", "rv-id", id), el("span", "rv-name", checks[id][0]), el("span", "", "·"));
      button.onclick = () => choose(id);
      list.append(button);
    }
    byId("open-review").onclick = () => open();
    byId("inspect-custody").onclick = () => open("A11");
    byId("rv-close").onclick = () => byId("review-dialog").close();
    byId("review-dialog").addEventListener("close", () => clearTimeout(timer));
    byId("rv-run").onclick = () => update("review", {});
    byId("rv-cancel").onclick = () => update("review/cancel", {run_id:current.run_id});
    byId("rv-json").onclick = () => download(new Blob([JSON.stringify(current.report, null, 2) + "\n"], {type:"application/json"}), "json");
    byId("rv-export").onclick = exportReport;
    if (location.hash === "#review") open();
  }
  return {init, custody};
})();
