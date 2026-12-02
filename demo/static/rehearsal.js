/* Guided presenter controls. All writes require a click on the named action. */
window.Walkthrough = (() => {
  let ctx, host, progress, button, hint, edit, resume;
  let state = {}, step = 0, busy = false, runId;
  let baseline, faultAlert, readingId, priorAlerts, priorRemoteAlerts, generatedAtInjection, comparisonTime;
  let baselineCount, changed, confirmed, viewerChange;
  function found(result, edits) {
    return result?.chain_ok && Object.entries(edits || {}).length > 0 && Object.entries(edits).every(([kind, id]) =>
      result.divergences.some(d => d.record_id === id && (kind === "delete" ? d.kind === "unjournaled_deletion" :
        Object.hasOwn(d.fields, kind === "reading" ? "value" : "ack_at"))));
  }
  const control = (action, fields = {}) => ctx.api("control", {action, ...fields});
  const alerts = () => state.alerts || [];
  const remote = () => state.network?.Remote;
  const freshFault = () => alerts().find(a => a.device_id === "F-3" && a.kind === "impossible_value" &&
    !priorAlerts?.has(a.id) && (!faultAlert || a.id === faultAlert));
  const freshRemote = () => alerts().find(a => a.device_id === "R-5" && a.kind === "threshold" &&
    !priorRemoteAlerts?.has(a.id));
  const dark = () => {
    const devices = (state.fleet || []).filter(d => d.site === "Remote");
    return devices.length === 8 && devices.every(d => d.status === "dark");
  };

  async function injectFault() {
    faultAlert = undefined;
    priorAlerts = new Set(alerts().map(a => a.id));
    baseline ??= state.head;
    await control("impossible");
  }

  const scenario = [
    {label: "Inject F-3 fault", run: injectFault},
    {kind: "ack", label: "Acknowledge F-3 alert", ready: freshFault, wait: "Waiting for the F-3 reading and pipeline alert",
      run: async () => {
        if (freshFault().state === "dismissed") {
          await injectFault();
          return false;
        }
        faultAlert = freshFault().id;
        await control("ack", {alert_id: faultAlert, actor: "presenter"});
      }},
    {label: "Partition Remote", run: () => control("partition")},
    {label: "Inject R-5 threshold", ready: dark, wait: "Waiting for all eight Remote devices to go dark",
      run: async () => {
        priorRemoteAlerts = new Set(alerts().map(a => a.id));
        const injected = await control("remote_threshold");
        generatedAtInjection = injected.network.Remote.generated;
      }},
    {label: "Heal Remote", ready: () => remote()?.generated > generatedAtInjection,
      wait: "Waiting for the next source tick inside the partition",
      run: async () => {
        const healed = await control("heal");
        comparisonTime = new Date(Date.parse(healed.clock) - 1).toISOString();
      }},
  ];

  const stages = [
    ...scenario,
    {label: "Verify starting records", ready: freshRemote, wait: "Waiting for the buffered R-5 alert",
      run: async () => {
        const r = await ctx.openView("verify");
        if (!r?.chain_ok) return false;
        baselineCount = r.divergences.length;
        return true;
      }},
    {label: "Apply all three direct SQL edits",
      ready: () => baselineCount != null || state.verification?.verdict === "match",
      wait: "Verify the starting records before applying the direct edits.",
      run: async () => {
        const result = await ctx.api("tamper", {kind: "all"});
        changed = result.changed;
        readingId = changed.reading;
      }},
    {label: "Verify three edits", run: async () => {
      const r = await ctx.openView("verify");
      confirmed = changed ? found(r, changed) : r?.chain_ok && r.divergences.length === 3;
      if (r && !confirmed) ctx.notify("The comparison has not identified all three edits for this incident.");
      return confirmed;
    }},
    {label: "Rewind before F-3 fault",
      ready: () => confirmed || state.verification?.chain_ok === true && state.verification.count === 3,
      wait: "Requires a passing chain and three divergences",
      run: () => ctx.openView("history", baseline)},
    {label: "Trace F-3 reading", run: () => ctx.openView("trace", readingId)},
    {label: "Compare Remote at partition time", run: () => ctx.openView("temporal", comparisonTime)},
    ...scenario.map(stage => ({...stage, label: `Viewer setup · ${stage.label}`})),
    {label: "Apply selected direct SQL edit", choose: true, ready: freshRemote,
      wait: "Waiting for the viewer’s R-5 alert", run: async () => {viewerChange = (await ctx.api("tamper", {kind: edit.value})).changed;}},
    {label: "Verify viewer’s edit", run: async () => {
      const r = await ctx.openView("verify");
      return viewerChange ? found(r, viewerChange) : Boolean(r?.chain_ok && r.divergences.length);
    }}
  ];

  function render() {
    if (!host) return;
    const current = stages[step];
    const error = state.writer_error || state.error;
    const ready = !error && Array.isArray(state.fleet) && (!current?.ready || current.ready());
    progress.textContent = current ? `Walkthrough · ${step + 1}/${stages.length}` : "Walkthrough complete";
    edit.hidden = !current?.choose;
    edit.disabled = busy;
    button.hidden = !current;
    button.disabled = busy || !ready;
    const fault = current?.kind === "ack" ? freshFault() : null;
    if (current) button.textContent = fault?.state === "dismissed" ? "Inject replacement F-3 fault" : current.label;
    resume.hidden = step !== 0 || !resumable();
    resume.disabled = busy;
    let wait = current?.wait;
    if (current?.kind === "ack" && !fault) {
      if (!state.running) wait = "Resume the simulation to deliver the F-3 reading.";
      else if (state.killed?.includes("F-3")) wait = "Restore F-3 in the control deck.";
      else if (state.partitions?.some(p => p === "Factory" || p === "F-3")) wait = "Heal the F-3 link in the control deck.";
    }
    hint.textContent = error || (!current ? "Use Reset demo for a fresh run." :
      !ready && wait ? wait : fault ? fault.detail : step === 0 ? "Start with a sensor reading. Follow its record through a network outage and a direct database edit." : step === 6 && baselineCount ? baselineCount + " existing differences recorded in the baseline." : "");
  }

  async function next() {
    if (busy || button.disabled || !stages[step]) return;
    busy = true;
    render();
    try {
      if (await stages[step].run() !== false) step++;
      save();
      await ctx.refresh();
    } catch (error) {
      ctx.notify(error.message || String(error));
    } finally {
      busy = false;
      render();
    }
  }

  function init(context) {
    ctx = context;
    host = document.getElementById("walkthrough");
    if (!host) return;
    progress = document.createElement("strong");
    button = document.createElement("button");
    button.type = "button";
    button.addEventListener("click", next);
    resume = document.createElement("button");
    resume.type = "button";
    resume.textContent = "Continue from acknowledged F-3";
    resume.hidden = true;
    resume.onclick = async () => {
      const alert = resumable();
      if (!alert || busy) return;
      busy = true;
      render();
      try {
        const ops = await ctx.api("trace", {record_id:alert.id, table:"alerts"});
        const raised = ops.find(o => o.record_id === alert.id && o.event_kind === "alert_raised");
        const reading = ops.find(o => o.record_id === raised?.evidence?.reading_id && o.event_kind === "reading");
        if (!reading) throw Error("The F-3 incident is still being sealed. Try again after the outbox drains.");
        baseline = Math.max(0, reading.seq - 1);
        faultAlert = alert.id;
        step = 2;
        save();
        await ctx.refresh();
      } catch (e) {ctx.notify(e.message);}
      finally {busy = false; render();}
    };
    edit = document.createElement("select");
    edit.setAttribute("aria-label", "Viewer’s direct SQL edit");
    for (const [value, label] of [
      ["reading", "Change new F-3 reading"], ["delete", "Delete new R-5 alert"],
      ["ack", "Backdate new F-3 acknowledgement"]
    ]) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = label;
      edit.append(option);
    }
    hint = document.createElement("small");
    hint.setAttribute("role", "status");
    host.replaceChildren(progress, document.createTextNode(" "), edit, button, resume, document.createTextNode(" "), hint);
    render();
  }

  function resumable() {
    const latest = alerts().find(a => a.device_id === "F-3" && a.kind === "impossible_value");
    return latest?.state === "acked" && latest.ack_at >= latest.raised_at ? latest : null;
  }

  function save() {
    try {
      sessionStorage.setItem("edgesim.walkthrough", JSON.stringify({runId,step,baseline,faultAlert,
        readingId,priorAlerts:[...(priorAlerts || [])],priorRemoteAlerts:[...(priorRemoteAlerts || [])],
        generatedAtInjection,comparisonTime,baselineCount,changed,confirmed,viewerChange}));
    } catch { /* Storage is optional on restricted browsers. */ }
  }

  function update(live) {
    if (!live) return;
    if (!state.fleet || live.run_id !== runId) {
      runId = live.run_id;
      let saved;
      try { saved = JSON.parse(sessionStorage.getItem("edgesim.walkthrough")); } catch {}
      if (!runId || saved?.runId !== runId) saved = {};
      ({baseline,faultAlert,readingId,generatedAtInjection,comparisonTime,baselineCount,changed,confirmed,viewerChange} = saved || {});
      step = Number.isInteger(saved?.step) && saved.step >= 0 && saved.step <= stages.length ? saved.step : 0;
      priorAlerts = new Set(saved?.priorAlerts);
      priorRemoteAlerts = new Set(saved?.priorRemoteAlerts);
    }
    state = live;
    // The feed and the guide both operate on the same Postgres alert.
    if (!busy && stages[step]?.kind === "ack") {
      const fault = freshFault();
      if (fault && faultAlert !== fault.id) {faultAlert = fault.id; save();}
      if (fault?.state === "acked") {
        step++;
        save();

      }
    }
    render();
  }

  function nextAfterAck(alertId) {
    return alertId === faultAlert && (step === 2 || step === 13) ? "Next: Partition Remote" : null;
  }
  return {init, update, nextAfterAck};
})();
