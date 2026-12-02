/* The three scenes advance only after a response from the real case stores. */
window.Incident = (() => {
  const $ = id => document.getElementById(id);
  let api, announce, state, busy = false, elapsed;
  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  const fmt = n => Number(n).toLocaleString("en-US", {maximumFractionDigits:2});
  function reading(source, n, units) {
    const box = el("div", "proof-reading");
    box.append(el("small", "", source), el("strong", "", fmt(n)), el("span", "", units));
    return box;
  }
  function comparison(diff) {
    const pairs = diff.fields.value, c = diff.context, units = c.unit || "";
    const box = el("div", "proof-comparison");
    box.setAttribute("aria-label", "Reading comparison");
    const values = el("div", "proof-values");
    values.append(reading("PostgreSQL now", pairs.postgres, units), reading("NEDB original", pairs.journal, units));
    box.append(values);
    if (Number.isFinite(c.range_max) && pairs.journal > c.range_max && c.range_max > 0) {
      box.append(el("p", "proof-limit", "The sealed reading was " + fmt(pairs.journal / c.range_max) +
        "× the simulated sensor’s upper limit of " + fmt(c.range_max) + " " + units + "."));
    }
    return box;
  }
  function traceEvidence(diff) {
    const block = el("details", "proof-id");
    block.append(el("summary", "", "Inspect record and journal hash"), el("code", "", diff.record_id));
    if (diff.hash) block.append(el("code", "", diff.hash));
    return block;
  }
  function command(title, op) {
    const b = el("button", "story-primary gold-btn", title);
    b.onclick = () => act(op);
    return b;
  }
  function render() {
    const box = $("incident-content"), phase = state.phase;
    box.replaceChildren();
    const header = text => {
      const title = el("h2", "", text);
      title.id = "incident-title";
      box.append(title);
    };
    const intro = text => box.append(el("p", "story-lede", text));
    $("incident-end").hidden = phase === "idle" || phase === "revealed";
    if (phase === "idle") {
      header("Can a fault disappear from the record?");
      intro("A factory sensor trips above 25 mm/s. Capture a fault, edit its reading in PostgreSQL, then ask the journal what happened.");
      box.append(command("Capture a fault", "capture"));
    } else if (phase === "captured") {
      header("F-3 tripped the vibration limit.");
      intro("The operator sees the fault. PostgreSQL and NEDB agree on the reading. Change the application’s copy to a value inside the normal range.");
      box.append(reading("Measured vibration", state.pg_value, state.unit), el("p", "proof-limit",
        "Normal range " + state.range.join("–") + " " + state.unit + " · clean comparison at #" + state.head_before),
        command("Change PostgreSQL to 18 mm/s", "edit"));
    } else if (phase === "edited") {
      header("The reading now looks normal.");
      intro("PostgreSQL accepted the direct SQL edit. This is the value someone checking the application would see.");
      box.append(reading("PostgreSQL now", state.pg_value, state.unit), el("p", "proof-limit",
        "Journal head #" + state.head_before + " → #" + state.head_after_edit + " · " + state.backlog + " pending outbox rows"),
        command("Reveal the original", "reveal"));
    } else {
      const result = state.verification;
      const diff = result.divergences?.find(d => d.record_id === state.reading_id && d.fields.value);
      if (result.verdict === "mismatch" && diff) {
        header("The original reading was " + fmt(diff.fields.value.journal) + " " + state.unit + ".");
        box.append(comparison(diff));
        intro("PostgreSQL reconciliation failed. NEDB sealed the original at #" + diff.seq +
          ". Its hash chain verified through #" + result.head + ".");
        box.append(traceEvidence(diff));
      } else {
        header(result.chain_ok ? "Inspect the comparison" : "Journal integrity failed");
        intro(result.chain_ok ? "The comparison did not identify the expected F-3 field change." :
          "A trusted comparison requires an intact journal.");
      }
      const save = el("button", "story-primary", "Save case evidence");
      save.onclick = () => {
        const url = URL.createObjectURL(new Blob([JSON.stringify(state, null, 2) + "\n"], {type:"application/json"}));
        const a = el("a"); a.href = url; a.download = "EdgeSim-F3-" + state.case_id + ".json"; a.click();
        setTimeout(() => URL.revokeObjectURL(url), 10000);
      };
      box.append(save, command("New case", "end"));
    }
  }
  async function act(op) {
    if (busy) return;
    busy = true;
    const messages = {capture:"Starting isolated stores and capturing the fault", edit:"Applying the direct edit in PostgreSQL",
      reveal:"Verifying the NEDB chain and comparing the sealed record", end:"Closing the case", load:"Opening the case"};
    const started = Date.now();
    const progress = () => $("incident-status").textContent = messages[op] + " · " + Math.floor((Date.now()-started)/1000) + " s";
    progress(); elapsed = setInterval(progress, 500);
    $("incident-content").setAttribute("aria-busy", "true");
    $("incident-dialog").querySelectorAll("button:not(#incident-close)").forEach(b => b.disabled = true);
    try {
      state = op === "load" ? await api("incident") : await api("incident/" + op, {case_id:state?.case_id});
      render();
      $("incident-status").textContent = "";
      if (op === "capture") announce("Fault captured", "F-3 reported " + state.pg_value + " " + state.unit + ". Both stores matched at #" + state.head_before + ".");
      if (op === "edit") announce("Application reading changed", "PostgreSQL now shows " + state.pg_value + " " + state.unit + ". The journal head stayed at #" + state.head_after_edit + ".");
      if (op === "reveal" && state.verification.verdict === "mismatch") announce("Edit detected", "The independent comparison found the changed reading. You can save the record, hash and sequence.");
    } catch (error) {
      $("incident-status").textContent = error.message;
      if (!state) {
        $("incident-content").replaceChildren(el("h2", "", "Live reveal unavailable"), command("Retry", "load"));
      }
    } finally {
      clearInterval(elapsed); busy = false;
      $("incident-content").setAttribute("aria-busy", "false");
      $("incident-dialog").querySelectorAll("button").forEach(b => b.disabled = false);
    }
  }
  function init(request, cue) {
    api = request; announce = cue;
    $("open-incident").onclick = () => { $("incident-dialog").showModal(); if (!busy) act("load"); };
    $("incident-close").onclick = () => $("incident-dialog").close();
    $("incident-end").onclick = () => act("end");
  }
  return {init, comparison, traceEvidence};
})();
