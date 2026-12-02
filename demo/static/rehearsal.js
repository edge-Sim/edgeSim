/* Guided presenter controls. All writes require a click on the named action. */
window.Walkthrough = (() => {
  let ctx, host, progress, button, hint, edit;
  let state = {}, step = 0, busy = false, previousHead = 0;
  let baseline, faultAlert, readingId, priorAlerts, priorRemoteAlerts, generatedAtInjection, comparisonTime;
  const control = (action, fields = {}) => ctx.api("control", {action, ...fields});
  const alerts = () => state.alerts || [];
  const remote = () => state.network?.Remote;
  const freshFault = () => alerts().find(a => a.device_id === "F-3" && a.kind === "impossible_value" &&
    a.state === "open" && !priorAlerts?.has(a.id));
  const freshRemote = () => alerts().find(a => a.device_id === "R-5" && a.kind === "threshold" &&
    !priorRemoteAlerts?.has(a.id));
  const dark = () => {
    const devices = (state.fleet || []).filter(d => d.site === "Remote");
    return devices.length === 8 && devices.every(d => d.status === "dark");
  };

  async function injectFault() {
    priorAlerts = new Set(alerts().map(a => a.id));
    baseline ??= state.head;
    await control("impossible");
  }

  const scenario = [
    {label: "Inject F-3 fault", run: injectFault},
    {label: "Acknowledge F-3 alert", ready: freshFault, wait: "Waiting for the F-3 alert",
      run: async () => {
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
    {label: "Verify clean run", ready: freshRemote, wait: "Waiting for the buffered R-5 alert",
      run: () => ctx.openView("verify")},
    {label: "Apply all three direct SQL edits",
      ready: () => state.verification?.chain_ok === true && state.verification.count === 0,
      wait: "Requires a passing chain and zero divergences",
      run: async () => {
        const result = await ctx.api("tamper", {kind: "all"});
        readingId = result.changed.reading;
      }},
    {label: "Verify three edits", run: () => ctx.openView("verify")},
    {label: "Rewind before F-3 fault",
      ready: () => state.verification?.chain_ok === true && state.verification.count === 3,
      wait: "Requires a passing chain and three divergences",
      run: () => ctx.openView("history", baseline)},
    {label: "Trace F-3 reading", run: () => ctx.openView("trace", readingId)},
    {label: "Compare Remote at partition time", run: () => ctx.openView("temporal", comparisonTime)},
    ...scenario.map(stage => ({...stage, label: `Viewer setup · ${stage.label}`})),
    {label: "Apply selected direct SQL edit", choose: true, ready: freshRemote,
      wait: "Waiting for the viewer’s R-5 alert", run: () => ctx.api("tamper", {kind: edit.value})},
    {label: "Verify viewer’s edit", run: () => ctx.openView("verify")}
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
    if (current) button.textContent = current.label;
    hint.textContent = error || (!current ? "Use Reset demo for a fresh run." :
      !ready && current.wait ? current.wait : "");
  }

  async function next() {
    if (busy || button.disabled || !stages[step]) return;
    busy = true;
    render();
    try {
      await stages[step].run();
      step++;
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
    host.replaceChildren(progress, document.createTextNode(" "), edit, button, document.createTextNode(" "), hint);
    render();
  }

  function update(live) {
    if (!live) return;
    if (typeof live.head === "number" && live.head < previousHead) {
      step = 0;
      baseline = undefined;
    }
    previousHead = live.head ?? previousHead;
    state = live;
    render();
  }

  return {init, update};
})();
