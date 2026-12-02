(() => {
  "use strict";

  const titles = {verify: "Integrity report", history: "Rewind and compare",
    trace: "Causal trace", temporal: "Believed vs true"};
  const clock = new Intl.DateTimeFormat(undefined, {hour: "2-digit", minute: "2-digit",
    second: "2-digit", fractionalSecondDigits: 3, hour12: false});
  const pretty = value => String(value).replaceAll("_", " ");
  const time = stamp => stamp && Number.isFinite(Date.parse(stamp)) ? clock.format(new Date(stamp)) : "—";
  const value = item => item == null ? "—" : typeof item === "object" ? JSON.stringify(item) : String(item);
  let session = 0;

  function el(tag, className, content) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (content != null) node.textContent = content;
    return node;
  }

  function group(className, ...children) {
    const box = el("div", className);
    box.append(...children);
    return box;
  }

  function button(label, callback) {
    const b = el("button", "iv-button", label);
    b.type = "button";
    b.addEventListener("click", callback);
    return b;
  }

  function message(text, isError = false) {
    const note = el("p", isError ? "iv-message iv-error" : "iv-message", text);
    note.setAttribute("role", isError ? "alert" : "status");
    return note;
  }

  function metric(label, score, tone) {
    return group("iv-stat", el("span", "iv-caption", label), el("strong", tone, score));
  }

  function verdict(data, body, ctx) {
    const differences = data.divergences;
    const clean = data.verdict === "match";
    const title = !data.chain_ok ? "Journal integrity failed" : clean ? "PostgreSQL matches the journal" : "PostgreSQL reconciliation failed";
    const explanation = !data.chain_ok ? "The evidence chain failed verification. The record comparison was skipped." :
      clean ? "The sealed history agrees with the current state of all four shadowed tables." :
      differences.length + (differences.length === 1 ? " record differs" : " records differ") +
        " from the sealed history. NEDB’s hash chain is intact through #" + data.head + ".";
    body.append(group("iv-finding " + (clean ? "iv-match" : "iv-mismatch"), el("h3", "iv-verdict", title), el("p", "", explanation)),
      group("iv-stats", metric("NEDB hash chain", data.chain_ok ? "Intact" : "Failed", data.chain_ok ? "iv-good" : "iv-bad"),
        metric("Divergent records", differences == null ? "Unchecked" : differences.length, differences?.length ? "iv-bad" : ""),
        metric("Sequence examined", "#" + data.head, "iv-mono")));
    Guide.verified(data);
    if (!data.chain_ok || !differences?.length) return;
    for (const diff of differences) {
      const card = el("section", "iv-card"), c = diff.context || {};
      const reading = diff.table === "readings" && diff.fields.value && c.metric &&
        Number.isFinite(diff.fields.value.postgres) && Number.isFinite(diff.fields.value.journal);
      const ack = diff.table === "alerts" && diff.fields.ack_at;
      const deleted = diff.kind === "unjournaled_deletion";
      const device = c.device_id ? c.device_id + " " : "";
      const heading = reading ? device + c.metric + " reading changed" : ack ? device + "acknowledgement time changed" :
        deleted && diff.table === "alerts" ? device + "alert missing from PostgreSQL" : pretty(diff.kind);
      card.append(group("iv-card-top", el("h3", "", heading), el("span", "iv-chip", diff.table),
        el("span", "iv-seq", diff.seq == null ? "Unsealed" : "Sealed #" + diff.seq)));
      if (reading) card.append(Incident.comparison(diff));
      if (ack && c.raised_at && Date.parse(ack.postgres) < Date.parse(c.raised_at)) {
        const early = (Date.parse(c.raised_at) - Date.parse(ack.postgres)) / 1000;
        card.append(el("p", "iv-explanation", "PostgreSQL places the acknowledgement " + early +
          " seconds before the alert was raised. The journal records the operator’s response at " + ack.journal + "."));
      }
      if (deleted && c.detail) card.append(el("p", "iv-explanation", "The journal retains the alert: " + c.detail + "."));
      const rows = Object.entries(diff.fields || {}).map(([key, pair]) => [key, pair.postgres, pair.journal]);
      if (!rows.length) {
        const deleted = diff.kind === "unjournaled_deletion";
        rows.push(["Record", deleted ? "Missing" : "Present", deleted ? "Present" : "Missing"]);
      }
      const t = el("table", "iv-table");
      const tr = t.createTHead().insertRow();
      ["Field", "Postgres", "NEDB"].forEach(label => tr.append(el("th", "", label)));
      const tb = t.createTBody();
      for (const [key, pg, nedb] of rows) {
        const row = tb.insertRow();
        row.append(el("th", "", key), el("td", "iv-pg", value(pg)), el("td", "iv-journal", value(nedb)));
      }
      if (!reading) card.append(t);
      card.append(Incident.traceEvidence(diff));
      if (diff.seq != null) card.append(button("Trace record", () => open("trace",
        {...ctx, record: {id: diff.record_id, table: diff.table}})));
      body.append(card);
    }
  }

  function renderTrace(ops, body, selected) {
    body.append(el("code", "iv-id", selected.id));
    if (!ops.length) return body.append(message("No journal operations found for this record."));
    const list = el("ol", "iv-chain");
    for (const op of ops) {
      const item = el("li", op.record_id === selected.id ? "iv-selected" : "");
      const d = el("details");
      const summary = el("summary");
      summary.append(el("span", "iv-seq", "#" + op.seq), el("strong", "", pretty(op.event_kind)),
        el("time", "", time(op.transaction_time)));
      d.append(summary, el("code", "iv-id", op.record_id));
      const fields = el("dl", "iv-details");
      for (const [key, val] of [["Table", op.table_name], ["Caused by", op.caused_by],
        ["Valid time", op.valid_time], ["Sealed", op.transaction_time], ["Hash", op.hash]]) {
        fields.append(el("dt", "", key), el("dd", "", value(val)));
      }
      const proof = op.evidence?.source_signature;
      if (proof) {
        for (const [name, field] of [["Source signature",proof.algorithm], ["Public key",proof.public_key], ["Signature",proof.signature]]) {
          fields.append(el("dt","",name),el("dd","",field));
        }
      }
      d.append(fields);
      item.append(d);
      list.append(item);
    }
    body.append(list);
    return ops;
  }

  function projection(title, data, subtitle, siteOnly) {
    const card = el("section", "iv-projection");
    card.append(el("h3", "", title), el("div", "iv-caption", subtitle));
    const devices = data.fleet || [];
    const counts = new Map();
    for (const row of devices) counts.set(row.status, (counts.get(row.status) || 0) + 1);
    const chips = group("iv-chips");
    for (const [key, count] of counts) chips.append(el("span", "iv-chip", count + " " + key));
    card.append(chips);
    const chosen = devices.filter(device => siteOnly ? device.id === "R-5" : ["R-5", "F-3"].includes(device.id));
    for (const device of chosen) {
      const relevant = device.metrics.find(row => row.metric === (device.id === "F-3" ? "vibration" : "pressure"));
      const sample = relevant ? relevant.value + " " + relevant.unit : "No sample";
      card.append(group("iv-line", el("strong", "", device.id), el("span", "", sample)),
        el("div", "iv-caption", "Last source sample · " + time(relevant?.valid_time)));
    }
    const alerts = data.alerts || [];
    card.append(el("h4", "", "Alerts (" + alerts.length + ")"));
    if (!alerts.length) card.append(el("div", "iv-caption", "No alerts recorded"));
    for (const alert of alerts.slice(0, 8)) {
      const line = el("div", "iv-alert");
      line.append(el("strong", "", alert.device_id + " · " + pretty(alert.kind)),
        el("span", "", alert.detail), el("small", "", "Raised " + time(alert.raised_at) +
          " · " + (alert.ack_at ? "Acknowledged " + time(alert.ack_at) : alert.state)));
      card.append(line);
    }
    if (alerts.length > 8) card.append(el("small", "", "Showing the latest 8 alerts"));
    return card;
  }

  function watchReplay(ctx, progress, active, hintFor, onProgress) {
    const start = performance.now();
    let timer;
    let ended = false;
    const text = el("span", "", progress.textContent);
    const bar = el("progress", "iv-replay-progress");
    bar.setAttribute("aria-label", "Sealed operations read");
    const hint = el("small", "iv-replay-hint");
    hint.hidden = true;
    // Only announce a change in guidance. Measurements update twice a second.
    progress.removeAttribute("role");
    bar.setAttribute("aria-live", "off");
    hint.setAttribute("role", "status");
    progress.replaceChildren(text, bar, hint);
    async function observe() {
      if (ended || !active() || !progress.isConnected) return;
      try {
        const info = await ctx.api("temporal/progress");
        if (ended || !active()) return;
        onProgress?.(info);
        if (performance.now() - start >= 1800) {
          const next = hintFor(info);
          if (hint.textContent !== next) hint.textContent = next;
          hint.hidden = false;
        }
        const speed = info.ops_per_second;
        const pace = speed > 0 ? " · " + Math.round(speed).toLocaleString() + " ops/s · about " +
          Math.ceil((info.total - info.read) / speed) + " s remaining" : "";
        if (info.total > 0) {bar.max = info.total; bar.value = info.read;}
        text.textContent = info.stage + " · " + info.read.toLocaleString() + " / " + info.total.toLocaleString() +
          " operations" + pace + " · " + Math.floor((performance.now() - start) / 1000) + " s elapsed";
      } catch { /* The replay request reports its error in this view. */ }
      if (!ended) timer = setTimeout(observe, 450);
    }
    timer = setTimeout(observe, 250);
    return () => {ended = true; clearTimeout(timer);};
  }

  function renderHistory(body, ctx, dialog, active) {
    const head = ctx.state.head;
    const slider = el("input", "iv-slider");
    Object.assign(slider, {type:"range", min:"0", max:String(head), value:String(ctx.initialSeq ?? head)});
    const label = el("label", "", "Committed sequence");
    const exact = el("input", "iv-exact");
    Object.assign(exact, {type:"number", required:true, min:"0", max:String(head), step:"1", value:slider.value});
    exact.setAttribute("aria-label", "Exact journal sequence");
    const seq = el("output", "iv-seq", "of #" + head);
    const output = group("iv-result");
    let request = 0, timer, current, loading = null, requested = null;
    let resolvePreview;
    const preview = new Promise(resolve => {resolvePreview = resolve;});
    const closed = () => resolvePreview(false);
    dialog.addEventListener("close", closed, {once:true});
    function display(data) {
      dialog.close();
      ctx.onRewind(data);
    }
    const show = button("View fleet at sequence", () => {
      if (!exact.reportValidity()) return;
      requested = Number(slider.value);
      if (current?.seq === requested) return display(current);
      show.textContent = "Opening fleet at #" + requested;
      clearTimeout(timer);
      if (loading !== requested) update();
    });
    let loadedSequence = 0;
    const loaded = button("View loaded fleet", () => {
      slider.value = exact.value = String(loadedSequence);
      requested = loadedSequence;
      clearTimeout(timer);
      update();
    });
    loaded.hidden = true;
    label.append(slider);
    body.append(group("iv-controls", label, exact, seq, show, loaded,
      button("Back to live", () => {dialog.close(); ctx.onLive();})), output);

    async function update() {
      const token = ++request;
      const n = Number(slider.value);
      loading = n;
      const progress = message("Reconstructing the fleet at #" + n + "…");
      output.replaceChildren(progress);
      loaded.hidden = true;
      const stopWatching = watchReplay(ctx, progress, () => active() && token === request,
        info => info.cached_through > 0 && info.cached_through < n
          ? "You can open the loaded fleet now, or keep this view open for sequence #" + n.toLocaleString() + "."
          : "EdgeSim is reconstructing the fleet as it stood at sequence #" + n.toLocaleString() + ".",
        info => {
        loadedSequence = info.cached_through;
        loaded.hidden = !(loadedSequence > 0 && loadedSequence < n);
        loaded.textContent = "View loaded fleet at #" + loadedSequence;
      });
      try {
        const data = await ctx.api("history", {seq:n});
        if (!active() || token !== request || n !== Number(slider.value)) return false;
        current = data;
        loaded.hidden = true;
        resolvePreview(data);
        if (requested === n) display(data);
        else output.replaceChildren(group("iv-split",
          projection("Postgres", ctx.state, "Application snapshot · " + time(ctx.state.clock), false),
          projection("NEDB", data, "AS OF #" + n + (data.transaction_time ? " · " + time(data.transaction_time) : ""), false)));
        return data;
      } catch (error) {
        if (active() && token === request) {
          output.replaceChildren(message(error.message, true));
          resolvePreview(false);
          requested = null;
          show.textContent = "View fleet at sequence";
        }
        return false;
      } finally {
        stopWatching();
        if (token === request) loading = null;
      }
    }
    exact.addEventListener("input", () => {
      if (!exact.value || !exact.validity.valid) return;
      slider.value = exact.value;
      slider.dispatchEvent(new Event("input"));
    });
    slider.addEventListener("input", () => {
      requested = null;
      show.textContent = "View fleet at sequence";
      exact.value = slider.value;
      clearTimeout(timer);
      timer = setTimeout(() => {if (active()) update();}, 160);
    });
    if (ctx.initialSeq == null) {
      output.replaceChildren(message("Choose a sequence, then open the fleet snapshot."));
      resolvePreview(true);
    } else update();
    return preview.finally(() => dialog.removeEventListener("close", closed));
  }

  function cutoff(state) {
    const start = state.events?.find(e => e.action === "partition_started" && e.target_id === "Remote");
    const end = state.events?.find(e => e.action === "partition_healed" && e.target_id === "Remote");
    if (start && end && Date.parse(end.at) > Date.parse(start.at)) return new Date(Date.parse(end.at) - 1);
    return new Date(state.clock || Date.now());
  }

  function renderTemporal(body, ctx, active) {
    const date = ctx.initialTime ? new Date(ctx.initialTime) : cutoff(ctx.state);
    const picker = el("input", "iv-date");
    picker.type = "datetime-local";
    picker.step = "0.001";
    picker.value = new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, -1);
    const label = el("label", "", "Remote site · local time");
    label.append(picker);
    const result = group("iv-result");
    let request = 0;
    async function compare() {
      const token = ++request;
      const t = new Date(picker.value);
      if (!Number.isFinite(t.getTime())) return result.replaceChildren(message("Choose a valid local time.", true));
      const progress = message("Reading the sealed journal…");
      result.replaceChildren(progress);
      const stopWatching = watchReplay(ctx, progress, () => active() && token === request,
        info => ["Comparing arrival and source times", "Complete"].includes(info.stage)
          ? "The journal pages are in memory. EdgeSim is assembling both views of the cutoff you selected."
          : "Your cutoff stays fixed. A reading that arrived after reconnect can still belong to this moment. The next comparison can reuse these pages.");
      try {
        const data = await ctx.api("temporal", {at: t.toISOString()});
        if (!active() || token !== request) return false;
        result.replaceChildren(group("iv-split",
          projection("Believed at the time", data.believed, "Arrived by #" + data.seq, true),
          projection("True at the source", data.true, "Valid at " + time(data.at) + " · head #" + data.head, true)));
        const alerts = side => side.alerts.filter(a => a.device_id === "R-5").length;
        ctx.cue("Two views of the same instant", "R-5 alerts known at the time: " + alerts(data.believed) +
          ". R-5 alerts recovered at source time: " + alerts(data.true) + ".");
        return data;
      } catch (err) {
        if (active() && token === request) result.replaceChildren(message(err.message, true));
        return false;
      } finally {stopWatching();}
    }
    body.append(group("iv-controls", label, button("Compare", compare), button("Stop server", () => ctx.stopServer().catch(error => ctx.cue("Shutdown request failed", error.message)))), result);
    return compare();
  }

  async function open(mode, ctx) {
    mode = ({rewind: "history", asof: "history", believed: "temporal", compare: "temporal"})[mode] || mode;
    const dlg = document.querySelector("#investigation");
    const body = dlg.querySelector("#invest-body");
    const token = ++session;
    const active = () => session === token && dlg.open;
    body.replaceChildren(el("h2", "iv-title", titles[mode] || "Investigation"));
    if (!dlg.open) dlg.showModal();
    if (mode === "history") return renderHistory(body, ctx, dlg, active);
    if (mode === "temporal") return renderTemporal(body, ctx, active);
    if (mode === "trace" && !ctx.record?.id) {
      body.append(message("Select an alert or a device reading to trace its journal history."));
      return;
    }
    const progress = message(mode === "verify" ? "Verifying chain and comparing business records…" : "Reading causal edges…");
    body.append(progress);
    try {
      if (!(mode in titles)) throw new Error("Unknown investigation mode");
      const data = await ctx.api(mode, mode === "trace" ?
        {record_id: ctx.record.id, table: ctx.record.table} : {});
      if (!active()) return false;
      progress.remove();
      if (mode === "verify") verdict(data, body, ctx);
      else {
        renderTrace(data, body, ctx.record);
        if (data.length) ctx.cue("Causal trace resolved", data.length + " linked operations, from " +
          pretty(data[0].event_kind) + " to " + pretty(data.at(-1).event_kind) + ".");
      }
      return data;
    } catch (err) {
      if (active()) progress.replaceWith(message(err.message, true));
      return false;
    }
  }

  window.Investigate = {open};
})();
