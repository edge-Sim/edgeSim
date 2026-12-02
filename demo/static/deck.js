/* Local control requests and a read-only tail of the native journal. */
window.Deck = (() => {
  let ctx, host, tail, body, nodeSelect, targetSelect, output, tableBody, tailCount;
  let state = {}, busy = false, paused = false, renderedHash, active = "Network";
  const groups = new Map();
  const tabs = new Map();
  const el = (tag, className, text) => {
    const n = document.createElement(tag);
    if (className) n.className = className;
    if (text !== undefined) n.textContent = text;
    return n;
  };

  function button(label, fn, style = "") {
    const b = el("button", "ed-btn " + style, label);
    b.type = "button";
    b.addEventListener("click", fn);
    return b;
  }

  function select(label, values) {
    const wrap = el("label", "ed-field");
    wrap.append(el("span", "", label));
    const s = el("select", "ed-select");
    for (const [value, title] of values) s.add(new Option(title, value));
    wrap.append(s);
    return {wrap, s};
  }

  function run(label, fn, style = "") {
    const b = button(label, async () => {
      if (busy) return;
      busy = true;
      body.disabled = true;
      output.textContent = label + "…";
      try {
        const message = await fn();
        await ctx.refresh();
        output.textContent = typeof message === "string" ? message : label + " completed.";
      } catch (err) {
        output.textContent = err.message || String(err);
        ctx.notify(output.textContent);
      } finally {
        busy = false;
        body.disabled = false;
      }
    }, style);
    return b;
  }

  const control = (action, values = {}) => ctx.api("control", {action, ...values});
  function setGroup(group) {
    active = group;
    for (const [name, panel] of groups) {
      panel.hidden = name !== group;
      tabs.get(name).setAttribute("aria-pressed", String(name === group));
    }
    output.textContent = "";
  }

  function makeDeck() {
    host = document.getElementById("deck");
    if (!host) return;
    const heading = el("div", "ed-heading");
    heading.append(el("h2", "", "Control deck"));
    const nav = el("div", "ed-tabs");
    nav.setAttribute("role", "group");
    nav.setAttribute("aria-label", "Control groups");
    body = el("fieldset", "ed-body");
    body.setAttribute("aria-label", "Simulation controls");
    output = el("output", "ed-result");
    output.setAttribute("aria-live", "polite");
    for (const name of ["Network", "Incidents", "Audit", "Tamper", "Harness"]) {
      const group = el("div", "ed-group");
      group.id = "ed-" + name.toLowerCase();
      const tab = button(name, () => setGroup(name), "ed-tab");
      tab.setAttribute("aria-controls", group.id);
      groups.set(name, group);
      tabs.set(name, tab);
      nav.append(tab);
      body.append(group);
    }

    const sites = ["Remote", "Factory", "Outpost"].map(s => [s, s]);
    targetSelect = select("Link target", sites);
    nodeSelect = select("Node", []);
    const link = el("div", "ed-control-line");
    link.append(targetSelect.wrap,
      run("Partition", () => control("partition", {target:targetSelect.s.value})),
      run("Heal link", () => control("heal", {target:targetSelect.s.value})));
    const nodes = el("div", "ed-control-line");
    nodes.append(nodeSelect.wrap,
      run("Kill node", () => control("kill", {device_id:nodeSelect.s.value})),
      run("Restore", () => control("restore", {device_id:nodeSelect.s.value})));
    const profileSite = select("Site", sites);
    const profile = select("Latency", [["normal","Normal"],["degraded","Degraded"]]);
    const latency = el("div", "ed-control-line");
    latency.append(profileSite.wrap, profile.wrap,
      run("Apply profile", () => control("latency", {site:profileSite.s.value, profile:profile.s.value})));
    groups.get("Network").append(link, nodes, latency);
    groups.get("Incidents").append(
      run("Inject F-3 impossible reading", () => control("impossible")),
      run("Inject R-5 threshold incident", () => control("remote_threshold")));
    groups.get("Audit").append(run("Verify journal", () => ctx.openView("verify"), "ed-gold"),
      run("Rewind by sequence", () => ctx.openView("history", state.head)),
      run("Believed vs true", () => ctx.openView("temporal")));
    const tamper = groups.get("Tamper");
    tamper.append(el("p", "ed-note", "Direct SQL against Postgres, outside the application."));
    for (const [kind, label] of [["reading","Change reading"], ["delete","Delete alert"],
                                ["ack","Backdate ack"], ["all","Apply all three"]]) {
      tamper.append(run(label, async () => {
        const r = await ctx.api("tamper", {kind});
        return Object.keys(r.changed).length + " direct SQL edit(s) applied.";
      }, "ed-tamper"));
    }
    const harness = groups.get("Harness");
    harness.append(el("p", "ed-note", "Reset clears the demo database and journal, then reseeds all 24 devices."));
    const reset = button("Reset demo…", () => {
      reset.hidden = true;
      confirm.hidden = false;
      confirm.firstElementChild.focus();
    });
    const confirm = el("div", "ed-confirm");
    confirm.hidden = true;
    const cancel = button("Cancel", () => {confirm.hidden = true; reset.hidden = false; reset.focus();});
    confirm.append(cancel, run("Clear and reseed", async () => {
      await ctx.api("reset", {confirm:"RESET"});
      confirm.hidden = true;
      reset.hidden = false;
      return "Demo reset.";
    }, "ed-tamper"));
    const stop = button("Stop server", async () => {
      stop.disabled = true;
      try {
        await ctx.stopServer();
        output.textContent = "Shutdown requested. You may close this tab.";
      } catch (err) {
        output.textContent = err.message;
        stop.disabled = false;
      }
    });
    harness.append(reset, confirm, stop);
    heading.append(nav);
    host.replaceChildren(heading, body, output);
    setGroup(active);
  }

  function makeTail() {
    tail = document.getElementById("tail");
    if (!tail) return;
    const header = el("div", "ed-heading");
    const title = el("div", "ed-title");
    title.append(el("h2", "", "Journal tail"));
    tailCount = el("span", "ed-badge", "NEDB");
    title.append(tailCount);
    const pause = button("Pause tail", () => {
      paused = !paused;
      pause.textContent = paused ? "Resume tail" : "Pause tail";
      pause.setAttribute("aria-pressed", String(paused));
      if (!paused) drawRows();
    });
    pause.setAttribute("aria-pressed", "false");
    header.append(title, pause);
    const box = el("div", "ed-scroll");
    const table = el("table", "ed-table");
    table.setAttribute("aria-label", "NEDB journal, newest operations first");
    const tr = el("tr");
    for (const label of ["Seq / hash","Operation / record","Cause","Source time"]) {
      const th = el("th","",label);
      th.scope = "col";
      tr.append(th);
    }
    const thead = el("thead");
    thead.append(tr);
    tableBody = el("tbody");
    table.append(thead, tableBody);
    box.append(table);
    tail.replaceChildren(header, box);
  }

  function short(id) {
    const s = String(id || "—");
    const parts = s.split("/");
    return parts.length >= 4 ? [parts[0],parts[1],"…",parts.at(-1)].join("/") : s;
  }

  function drawRows() {
    if (!tableBody || paused || tableBody.contains(document.activeElement)) return;
    const ops = state.tail || [];
    const version = ops[0]?.hash ?? "";
    if (version === renderedHash) return;
    renderedHash = version;
    const frag = document.createDocumentFragment();
    for (const op of ops) {
      const row = el("tr");
      const seq = el("td", "ed-seq");
      seq.append(el("strong","","#" + op.seq));
      const hash = el("code","",String(op.hash || "").slice(0,10));
      hash.title = op.hash || "";
      seq.append(hash);
      const target = el("td");
      const trace = button(op.event_kind || op.op_kind, async () => {
        try {await ctx.openView("trace", op.record_id);} catch (err) {ctx.notify(err.message || String(err));}
      }, "ed-trace");
      trace.setAttribute("aria-label", "Trace " + op.record_id);
      const record = el("small", "", short(op.record_id));
      record.title = op.table_name + "/" + op.record_id;
      target.append(trace, record);
      const cause = el("td", "ed-cause", short(op.caused_by));
      cause.title = op.caused_by || "";
      const source = el("td", "ed-clock");
      const time = el("time");
      time.dateTime = op.valid_time || "";
      const date = new Date(op.valid_time);
      time.textContent = isNaN(date) ? "—" : date.toISOString().slice(11,19) + "Z";
      time.title = op.valid_time || "";
      source.append(time);
      row.append(seq,target,cause,source);
      frag.append(row);
    }
    if (!ops.length) {
      const row = el("tr"), cell = el("td","","Waiting for journal operations.");
      cell.colSpan = 4;
      row.append(cell); frag.append(row);
    }
    tableBody.replaceChildren(frag);
  }

  function update(live) {
    if (!live) return;
    state = live;
    if (nodeSelect) {
      const ids = (state.fleet || []).map(d => d.id).sort();
      const signature = ids.join(",");
      if (nodeSelect.s.dataset.members !== signature) {
        const selected = nodeSelect.s.value;
        nodeSelect.s.replaceChildren(...ids.map(id => new Option(id,id)));
        if (ids.includes(selected)) nodeSelect.s.value = selected;
        const old = targetSelect.s.value;
        targetSelect.s.replaceChildren(...["Remote","Factory","Outpost",...ids].map(id => new Option(id,id)));
        targetSelect.s.value = old || "Remote";
        nodeSelect.s.dataset.members = signature;
      }
    }
    drawRows();
  }

  return {init(context) {ctx = context; makeDeck(); makeTail();}, update};
})();
