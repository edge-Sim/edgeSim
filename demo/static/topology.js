(() => {
  "use strict";

  const sites = ["Outpost", "Factory", "Remote"];
  const nodes = [...sites, "Network", "Application", "Postgres", "NEDB", "Verify"];
  const edges = [
    ...sites.map(site => [site, "Network"]), ["Network", "Application"],
    ["Application", "Postgres"], ["Postgres", "NEDB"], ["NEDB", "Verify"]
  ];
  const labels = { Network: "Network", Application: "Application", Postgres: "Postgres", NEDB: "NEDB journal", Verify: "Verify" };
  const art = {
    Outpost: '<path class="tp-shadow" d="m-30 10 25-12 33 13-26 14z"/><path d="m-24 6 12-6 16 6-12 6z M-24 6v10l16 7 12-7V6 M-8 12v11 M-20 11l5 2v4l-5-2z M4 10l12-6 10 4-12 7z M14 15v5l12-7V8 M11 5l5-25 5 25 M13-7l6 3-7 5 M16-20v-5 M11-22q-6 4-2 10 M21-22q6 4 2 10"/>',
    Factory: '<path class="tp-shadow" d="m-30 11 33-13 29 12-33 15z"/><path d="m-25 5 10-5v4l10-5v4L5-2l16 7-29 14-17-7z M-25 5l17 8 29-14 M-8 13v6 M-20 9v3m5-1v3m12-3 5-2m-5 6 5-2m4-7 5-2m-5 6 5-2 M7-3V-15l4-2 3 2v15 M7-15l4 2 3-2 M17 0v-11l4-2 3 1V4 M17-11l4 2 3-3"/>',
    Remote: '<path class="tp-shadow" d="m-30 11 26-12 34 12L2 25z"/><path d="m-23 8 15-7 15 7-15 8z M-23 8v7l15 7 15-7V8 M-8 16v6 M-18 13l5 2v3l-5-2z M6 11l9-23 8 22 M11 0l8 5-10 4 M15-12v-10 M8-18q-6 6 0 13 M4-22q-10 10-3 20 M21-18q6 6 0 13"/>',
    Network: '<path class="tp-shadow" d="m-32 11 26-13 37 13-27 13z"/><path d="m-27 0 21-10 32 12-22 12z M-27 0v8L4 21 26 10V2 M4 14v7 M-22 4l5 2m3 1 5 2m3 1 5 2 M10 14l3-1m3-2 3-1 M-13-1l10 4m-6-7 10 4m-6-6 10 4"/>',
    Application: '<path class="tp-shadow" d="m-31 10 28-12 33 15L2 25z"/><path d="m-23-13 12-5L24-5 12 1z M-23-13v23l35 14V1 M12 24l12-8V-5 M-19-7 7 3v14l-26-10z M-12-1l-3 2 3 3m5-4-3 7m6-3 3 4-3 1"/>',
    Postgres: '<path class="tp-shadow" d="m-31 12 28-12 33 12L2 25z"/><g transform="translate(0,-2)"><ellipse cy="-13" rx="20" ry="8"/><path d="M-20-13v28c0 11 40 11 40 0v-28 M-20-4c0 11 40 11 40 0 M-20 5c0 11 40 11 40 0"/><path d="M-13-1l5 2m-5 7 5 2"/></g>',
    NEDB: '<path class="tp-shadow" d="m-33 12 32-15 34 14L2 28z"/><path class="tp-plate" d="m-24 5 24-11L24 5 0 17z M-24 5v6L0 24l24-13V5 M0 17v7"/><path class="tp-plate" d="m-24-3 24-11L24-3 0 9z M-24-3v5L0 15 24 2v-5 M0 9v6"/><path class="tp-plate" d="m-24-11 24-11 24 11L0 1z M-24-11v5L0 7 24-6v-5 M0 1v6"/><path d="m-10-11 8-4 10 4-8 4z"/>',
    Verify: '<path class="tp-shadow" d="m-24 13 22-11 25 9-22 12z"/><path class="tp-plate" d="m0-21 18 7-2 19Q11 15 0 21-11 15-16 5l-2-19z"/><path d="m-7-2 5 6 10-11"/>'
  };
  const number = value => Number.isFinite(value) ? value.toLocaleString() : "—";
  let state = {}, selected = "NEDB", mount, svg, details, compact, observer;
  const positions = {
    wide: [[36,34],[36,102],[36,170],[235,88],[370,88],[501,88],[640,88],[780,88]],
    narrow: [[54,30],[172,30],[290,30],[54,140],[172,140],[290,140],[225,230],[85,230]]
  };

  function build() {
    compact = mount.clientWidth < 650;
    const points = positions[compact ? "narrow" : "wide"];
    const [width, height] = compact ? [344,286] : [834,211];
    mount.replaceChildren();
    mount.classList.add("tp-host");
    mount.insertAdjacentHTML("afterbegin", '<svg class="tp-svg" role="group" aria-label="Live data path"></svg><div class="tp-detail" aria-label="Selected component"></div>');
    svg = mount.firstElementChild;
    details = mount.lastElementChild;
    svg.setAttribute("viewBox", '0 0 ' + width + ' ' + height);
    svg.innerHTML = '<defs><pattern id="tp-grid" width="22" height="22" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r=".7" fill="#78a0af" opacity=".28"/></pattern></defs><rect width="100%" height="100%" fill="url(#tp-grid)"/>';
    edges.forEach(([from,to], i) => {
      const [x,y] = points[nodes.indexOf(from)], [u,v] = points[nodes.indexOf(to)];
      let d;
      if (compact && i < 3) {
        d = 'M'+x+' '+(y+55)+' V93 Q'+x+' 99 '+(x===u?x:x-6)+' 99 H'+(u+6)+' Q'+u+' 99 '+u+' 105 V'+(v-24);
      } else if (compact && from === "Postgres") {
        d = 'M'+(x+27)+' '+y+' H327 V207 Q327 215 319 215 H'+(u+36)+' Q'+(u+30)+' 215 '+(u+27)+' '+(v-4);
      } else if (compact && from === "NEDB") {
        d = 'M'+(x-31)+' '+y+' H'+(u+26);
      } else if (!compact && i < 3) {
        d = 'M144 '+y+' H155 C184 '+y+' 178 '+v+' 201 '+v;
      } else {
        d = 'M'+(x+31)+' '+y+' H'+(u-30);
      }
      svg.insertAdjacentHTML("beforeend", '<g data-edge="'+i+'" class="tp-edge'+(i>=5?' tp-gold':'')+'"><path class="tp-wire" d="'+d+'"/><path class="tp-pulse" pathLength="100" d="'+d+'"/></g>');
    });
    nodes.forEach((name,i) => {
      const [x,y] = points[i];
      const side = !compact && i < 3;
      const anchor = side ? "start" : "middle";
      const tx = side ? 36 : 0, ty = side ? -2 : 37;
      svg.insertAdjacentHTML("beforeend", '<g class="tp-node'+(i>=6?' tp-gold':'')+'" data-node="'+name+'" tabindex="0" role="button" aria-label="'+name+' details" transform="translate('+x+' '+y+')"><rect class="tp-hit" x="'+(side?-32:-49)+'" y="-26" width="'+(side?139:98)+'" height="'+(side?56:88)+'" rx="6"/><g class="tp-icon">'+art[name]+'</g><text class="tp-label" text-anchor="'+anchor+'" x="'+tx+'" y="'+ty+'">'+(labels[name]||name)+'</text><text class="tp-value" text-anchor="'+anchor+'" x="'+tx+'" y="'+(ty+16)+'"></text></g>');
    });
    svg.querySelectorAll(".tp-node").forEach(node => {
      const select = () => { selected = node.dataset.node; paint(); };
      node.addEventListener("click", select);
      node.addEventListener("keydown", event => {
        if (event.key === " " || event.key === "Enter") { event.preventDefault(); select(); }
      });
    });
    paint();
  }

  function metrics(name) {
    const net = state.network || {}, fleet = state.fleet || [], check = state.verification;
    if (sites.includes(name)) {
      const n = net[name] || {};
      return [["Devices", state.fleet ? number(fleet.filter(d => d.site === name).length) : "—"],
              ["Awaiting delivery", number(n.in_transit)], ["Awaiting seal", number(n.awaiting_seal)], ["Sealed", number(n.sealed)], ["Link profile", n.profile || "—"]];
    }
    if (name === "Network") {
      const sum = key => sites.every(s => Number.isFinite(net[s]?.[key])) ? number(sites.reduce((n,s) => n+net[s][key],0)) : "—";
      return [["Delivered", sum("delivered")], ["Awaiting delivery", sum("in_transit")], ["Retries", sum("retries")]];
    }
    if (name === "Application") return [["Capture", "Transactional outbox"], ["Simulation", state.running == null ? "—" : state.running ? "Running":"Stopped"], ["Error",state.error || "—"]];
    if (name === "Postgres") return [["Registered devices", state.fleet ? number(fleet.length) : "—"], ["Outbox backlog", number(state.backlog)], ["Shadow writer error",state.writer_error || "—"]];
    if (name === "NEDB") return [["Head sequence", number(state.head)], ["Latest op hash", state.tail?.[0]?.hash?.slice(0,16) || "—"], ["Outbox backlog", number(state.backlog)]];
    if (check?.stale) return [["Comparison", "SQL edited · verify again"]];
    return [["NEDB chain", !check ? "Awaiting verification" : check.chain_ok == null ? "Unavailable" : check.chain_ok ? "Pass" : "Fail"],
            ["PostgreSQL comparison", !check ? "Awaiting run" : check.chain_ok === false ? "Unavailable" : check.count ? "Failed" : "Matched"], ["Divergences", number(check?.count)], ["Verified sequence", number(check?.head)]];
  }

  function subtitle(name) {
    if (sites.includes(name)) {
      if (state.partitions?.includes(name)) return "PARTITIONED";
      if (!state.fleet) return "—";
      const members = state.fleet.filter(d => d.site === name);
      return members.length+' DEVICES';
    }
    if (name === "Network") return state.partitions ? number(state.partitions.length)+' PARTITIONED' : "—";
    if (name === "Application") return state.running == null ? "—" : state.running ? "RUNNING" : "STOPPED";
    if (name === "Postgres") return state.backlog == null ? "—" : number(state.backlog)+' IN OUTBOX';
    if (name === "NEDB") return state.head == null ? "—" : 'SEQ '+number(state.head);
    const check = state.verification;
    if (!check) return "AWAITING RUN";
    if (check.stale) return "VERIFY AGAIN";
    if (check.verdict === "match") return "RECORDS MATCH";
    return check.chain_ok === false ? "CHAIN FAILED" : check.chain_ok === true ? number(check.count)+' DIVERGED' : "UNAVAILABLE";
  }

  function paint() {
    svg.querySelectorAll(".tp-node").forEach(node => {
      const name = node.dataset.node;
      node.querySelector(".tp-value").textContent = subtitle(name);
      node.setAttribute("aria-pressed", String(name === selected));
      node.classList.toggle("tp-mismatch", name === "Verify" && !state.verification?.stale && ["mismatch","chain_failed"].includes(state.verification?.verdict));
      node.classList.toggle("tp-cut", !!state.partitions?.includes(name));
    });
    details.replaceChildren();
    const title = document.createElement("strong");
    title.textContent = labels[selected] || selected;
    details.append(title);
    for (const [label,value] of metrics(selected)) {
      const item = document.createElement("span"), key = document.createElement("small");
      key.textContent = label;
      item.append(key,document.createTextNode(String(value)));
      details.append(item);
    }
    edges.slice(0,3).forEach(([name],i) => svg.querySelector('[data-edge="'+i+'"]').classList.toggle("tp-cut", !!state.partitions?.includes(name)));
  }

  function update(next) {
    if (!next) return;
    const before = state;
    state = next;
    const host = document.getElementById("topology");
    if (!host) return;
    if (host !== mount) {
      observer?.disconnect();
      mount = host;
      build();
      observer = new ResizeObserver(() => { if (compact !== (host.clientWidth < 650)) build(); });
      observer.observe(host);
    } else { paint(); }
    const delivered = sites.map(name => (state.network?.[name]?.delivered ?? 0) > (before.network?.[name]?.delivered ?? Infinity));
    const advanced = Number.isFinite(before.head) && state.head > before.head;
    const ran = state.verification && state.verification.head !== before.verification?.head;
    const moving = [...delivered, delivered.some(Boolean), delivered.some(Boolean), advanced, ran];
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    moving.forEach((active,i) => {
      if (!active) return;
      const pulse = svg.querySelector('[data-edge="'+i+'"]:not(.tp-cut) .tp-pulse');
      if (!pulse || pulse.getAnimations().length) return;
      pulse.animate([{strokeDashoffset:0,opacity:0},{offset:.1,opacity:1},{offset:.85,opacity:1},{strokeDashoffset:-100,opacity:0}], {duration:950,easing:"linear"});
    });
  }
  window.Topology = { update };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => update(state), {once:true});
  else update(state);
})();
