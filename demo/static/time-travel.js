window.TimeTravel = (() => {
  const get = id => document.getElementById("time-" + id);
  const stamp = value => value.replace("T", " ").replace(/(?:Z|\+00:00)$/, " UTC");
  function init(api, openView) {
    let evidence, loading = false;
    function show(result) {
      const check = result.report?.criteria?.A9;
      if (check?.verdict !== "PASS") throw Error("A verified partition reconstruction is unavailable. Inspect A9 in Evaluator review.");
      evidence = check.evidence;
      get("origin").textContent = result.origin === "session" ? "Measured this session · A9" : "Recorded rehearsal · A9";
      get("cutoff").textContent = stamp(evidence.cutoff);
      get("old").textContent = evidence.believed.pressure;
      get("arrival").textContent = evidence.believed.alert_times.length + " R-5 alerts in the journal through #" + evidence.believed_seq + ". Last reading at " + stamp(evidence.believed.reading_time) + ".";
      get("cover").hidden = false;
      get("answer").hidden = true;
      get("reconstruct").disabled = false;
    }
    async function load(fresh) {
      if (loading) return;
      loading = true;
      get("run").disabled = true;
      try {
        let result = await api("review", fresh ? {} : undefined);
        if (fresh || result.state === "running" || result.state === "cancelling") {
          if (result.report) show(result);
          get("reconstruct").disabled = true;
          const id = result.run_id;
          while (result.state === "running" || result.state === "cancelling") {
            get("status").textContent = result.stage || "Running the partition and recovery on disposable stores…";
            await new Promise(resolve => setTimeout(resolve, 500));
            result = await api("review");
            if (result.run_id !== id) throw Error("Another review started. Open Evaluator review to inspect it.");
          }
          if (result.state !== "complete") throw Error(result.error || "The rehearsal ended before completion.");
        }
        show(result);
        get("status").textContent = "";
      } catch (error) {get("status").textContent = error.message;}
      finally {loading = false; get("run").disabled = false; get("reconstruct").disabled = !evidence;}
    }
    get("reconstruct").onclick = () => {
      const recovered = evidence.valid_as_of;
      get("new").textContent = recovered.pressure;
      get("valid").textContent = recovered.alert_times.length + (recovered.alert_times.length === 1 ? " R-5 alert" : " R-5 alerts") + " at this cutoff. Source reading at " + stamp(recovered.reading_time) + ".";
      get("cover").hidden = true;
      get("answer").hidden = false;
      get("return").focus({preventScroll:true});
      get("status").textContent = "The cutoff stayed fixed. After reconnect, the journal placed the delayed measurement at its source time. The earlier operator view is still available.";
    };
    get("return").onclick = () => {
      get("answer").hidden = true;
      get("cover").hidden = false;
      get("status").textContent = "";
      get("reconstruct").focus({preventScroll:true});
    };
    get("run").onclick = () => load(true);
    get("investigate").onclick = () => openView("temporal");
    get("history").onclick = () => openView("history");
    load(false);
  }
  return {init};
})();
