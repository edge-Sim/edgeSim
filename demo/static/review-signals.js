window.ReviewSignals = (() => {
  let signature, announcedRun, pinned, displayedRun, announced = new Set();
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  function card(title, id, ready, inspect) {
    const b = el("button", "signal-card");
    b.type = "button";
    b.disabled = !ready;
    b.onclick = () => {
      inspect(id);
      document.getElementById("rv-detail").scrollIntoView({block:"nearest"});
    };
    b.append(el("span", "signal-title", title), el("small", "signal-id", id));
    return b;
  }
  function bars(card, values, labels, unit) {
    const max = Math.max(1, ...values);
    values.forEach((value, i) => {
      const row = el("span", "signal-row");
      row.append(el("small", "", labels[i]), el("strong", "", value + unit));
      const rail = el("span", "signal-rail"), fill = el("i", i ? "sealed" : "awaiting");
      fill.style.width = (100 * value / max) + "%";
      rail.append(fill); row.append(rail); card.append(row);
    });
  }
  function update(state, records, inspect) {
    const active = ["running","cancelling"].includes(state.state);
    if (displayedRun !== state.run_id) {pinned = null; displayedRun = state.run_id;}
    const stages = active ? (state.stages || []) : (records.A11?.evidence.samples || []);
    const sample = stages.find(s => s.stage === pinned) || (active ? state.custody : stages.at(-1));
    const key = [state.run_id, state.state, state.report?.at, state.completed.length, sample?.seq, sample?.stage, stages.length, pinned].join("/");
    if (signature === key) return;
    signature = key;
    const box = document.getElementById("rv-signals");
    const custody = card("Remote event custody", "A11", records.A11, inspect);
    if (sample) {
      custody.append(el("strong", "signal-total", sample.sealed + " / " + sample.generated), el("small", "", "sealed · journal #" + sample.seq));
      const rail = el("span", "signal-stack");
      for (const [field, cls] of [["sealed","sealed"],["committed_awaiting_seal","awaiting"],["in_transit","transit"]]) {
        const fill = el("i", cls); fill.style.width = 100 * sample[field] / Math.max(1,sample.generated) + "%"; rail.append(fill);
      }
      custody.append(rail, el("small", "", sample.in_transit + " in transit · " + sample.committed_awaiting_seal + " awaiting seal"));
    } else custody.append(el("small", "", "Awaiting source counters"));
    const pressure = card("R-5 during the outage", "A9", records.A9, inspect);
    const time = records.A9?.evidence;
    if (time) bars(pressure, [time.believed.pressure,time.valid_as_of.pressure], ["Known then","Recovered"], " kPa");
    else pressure.append(el("small", "", "Awaiting time comparison"));
    const tamper = card("F-3 after the SQL edit", "A2", records.A2, inspect);
    const field = records.A2?.evidence.divergences?.find(d => d.context?.device_id === "F-3")?.fields?.value;
    if (field) bars(tamper, [field.postgres,field.journal], ["PostgreSQL","Journal"], " mm/s");
    else tamper.append(el("small", "", "Awaiting field comparison"));
    box.replaceChildren(custody, pressure, tamper);
    const history = document.getElementById("rv-history");
    const points = stages.map(s => {
      const b = el("button", "signal-point", s.stage);
      b.append(el("small", "", "#" + s.seq));
      b.setAttribute("aria-pressed", String(s === sample || s.stage === sample?.stage));
      b.onclick = () => {
        pinned = s.stage === pinned ? null : s.stage;
        signature = null;
        update(state, records, inspect);
        [...history.querySelectorAll("button")].find(n => n.dataset.stage === s.stage)?.focus({preventScroll:true});
      };
      b.dataset.stage = s.stage;
      return b;
    });
    history.replaceChildren(el("span", "", "Remote recovery"), ...points);
    if (!points.length) history.append(el("small", "", "Awaiting the first journal checkpoint"));
    if (announcedRun !== state.run_id) {announced.clear(); announcedRun = state.run_id;}
    if (!state.run_id || !document.getElementById("review-dialog").open || !["running","complete"].includes(state.state)) return;
    const notices = [
      ["A9", "Outage reconstructed", time && time.believed.pressure + " kPa known at the cutoff. The recovered source reading was " + time.valid_as_of.pressure + " kPa."],
      ["A2", "SQL comparison measured", field && "PostgreSQL held " + field.postgres + " mm/s. The journal held " + field.journal + " mm/s."],
      ["complete", "Evaluation complete", state.state === "complete" && Object.values(records).filter(r => r.verdict === "PASS").length + " of 12 checks passed. Select a chart to inspect its measurements."]
    ];
    const newItems = notices.filter(([id,,message]) => message && !announced.has(id));
    for (const [id] of newItems) announced.add(id);
    if (newItems.length) {
      const [,title,body] = newItems.at(-1);
      Guide.cue(title, body);
    }
  }
  return {update};
})();
