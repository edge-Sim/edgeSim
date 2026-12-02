/* Presenter cues come from completed requests and observed fleet transitions. */
window.Guide = (() => {
  const $ = id => document.getElementById(id);
  let live, runId, timer, notes = [], faultId, remoteId, quiet = false;
  const text = (tag, value) => {
    const n = document.createElement(tag);
    n.textContent = value;
    return n;
  };
  function toast(title, body) {
    if (quiet) return;
    const toast = $("toast"), dialog = [...document.querySelectorAll("dialog[open]")].at(-1);
    (dialog || document.body).append(toast);
    toast.replaceChildren(text("strong", title), text("span", body));
    clearTimeout(timer);
    timer = setTimeout(() => toast.replaceChildren(), 9000);
  }
  function renderNotes() {
    $("note-count").textContent = notes.length ? "· " + notes.length : "";
    $("note-list").replaceChildren(...notes.map(n => {
      const li = document.createElement("li");
      li.append(text("strong", n.title + ". "), document.createTextNode(n.body));
      return li;
    }));
  }
  function cue(title, body) {
    if (notes[0]?.title === title && notes[0]?.body === body) return;
    notes.unshift({title, body});
    notes = notes.slice(0, 18);
    try { sessionStorage.setItem("edgesim.notes", JSON.stringify({runId, notes})); } catch {}
    renderNotes();
    toast(title, body);
  }
  function observe(state) {
    if (runId !== state.run_id) {
      runId = state.run_id;
      let saved;
      try { saved = JSON.parse(sessionStorage.getItem("edgesim.notes")); } catch {}
      notes = saved?.runId === runId && Array.isArray(saved.notes) ? saved.notes.slice(0,18) : [];
      renderNotes(); faultId = remoteId = null; live = null;
    }
    if (live && faultId !== null) {
      const a = state.alerts.find(a => a.device_id === "F-3" && a.kind === "impossible_value");
      if (a && a.id !== faultId) {
        faultId = null;
        cue("F-3 raised an alert", a.detail + ". Acknowledge it to record the operator’s response.");
      }
    }
    if (live && remoteId !== null) {
      const a = state.alerts.find(a => a.device_id === "R-5" && a.kind === "threshold");
      if (a && a.id !== remoteId) {
        remoteId = null;
        cue("The R-5 alert arrived", a.detail + ". Its source timestamp places the incident inside the partition.");
      }
    }
    live = state;
  }
  function action(op, body, result) {
    if (op === "tamper") {
      const n = Object.keys(result.changed).length;
      cue("Direct SQL committed", "PostgreSQL accepted " + n + (n === 1 ? " edit" : " edits") + " outside the shadow writer. Press Verify records to uncover the difference.");
      return;
    }
    if (op !== "control") return;
    const target = body.target || "Remote";
    switch (body.action) {
      case "impossible":
        faultId = live?.alerts.find(a => a.device_id === "F-3" && a.kind === "impossible_value")?.id || "";
        cue("F-3 fault armed", "Watch the incident feed. The next source tick will send a vibration reading above the sensor’s limit.");
        break;
      case "ack": {
        const a = live?.alerts.find(a => a.id === body.alert_id);
        cue("Operator acknowledgement recorded", (a?.device_id || "The alert") + " now has an acknowledgement time. The outbox carries the operator action and its link to the alert.");
        break;
      }
      case "partition":
        cue(target + " link cut", "Devices keep collecting at the source. The application can show only readings that reached PostgreSQL.");
        break;
      case "remote_threshold":
        remoteId = live?.alerts.find(a => a.device_id === "R-5" && a.kind === "threshold")?.id || "";
        cue("R-5 incident armed", "Watch Remote’s held-event count. The partition keeps new source readings out of the application until you heal the link.");
        break;
      case "heal":
        cue(target + " link restored", result.replayed + " buffered events reached PostgreSQL. Each device keeps its copy until NEDB seals the write.");
        break;
      case "kill":
        cue(body.device_id + " stopped", "A stopped node produces no new events. A partitioned node keeps collecting into its local queue.");
        break;
      case "restore":
        cue(body.device_id + " restored", "The device can collect readings again on the next source tick.");
        break;
    }
  }
  function verified(r) {
    const n = r.divergences?.length;
    if (r.verdict === "chain_failed") cue("Journal integrity failed", "The comparison stopped because the evidence chain could not be verified.");
    if (r.verdict === "match") cue("Clean comparison", "All four PostgreSQL tables match the sealed journal through #" + r.head + ".");
    if (r.verdict === "mismatch") cue("PostgreSQL reconciliation failed", n + " " + (n === 1 ? "record differs" : "records differ") + " from the intact journal at #" + r.head + ". Open a record to inspect its last sealed operation.");
  }
  function init() {
    document.addEventListener("close", e => {
      if (e.target.contains?.($("toast"))) {
        $("toast").replaceChildren();
        document.body.append($("toast"));
      }
    }, true);
    const settings = $("guide-toasts");
    try {quiet = sessionStorage.getItem("edgesim.quiet") === "true";} catch {}
    settings.checked = !quiet;
    settings.onchange = () => {
      quiet = !settings.checked;
      if (quiet) $("toast").replaceChildren();
      try { sessionStorage.setItem("edgesim.quiet", String(quiet)); } catch {}
    };
  }
  return {action, observe, cue, verified, toast, init};
})();
