(() => {
  'use strict';
  let display, ctx, selected = null, details = null, historyToken = 0;
  let prevFleet = '', prevIncidents = '';
  const timeFormat = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', hour:'2-digit', minute:'2-digit', second:'2-digit' });
  const fmt = new Intl.NumberFormat('en', { maximumFractionDigits: 2 });
  const siteOrder = ['Outpost','Factory','Remote'];
  const el = (tag, cls, value) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (value !== undefined) node.textContent = value;
    return node;
  };
  const label = str => String(str ?? '').replaceAll('_',' ');
  const time = stamp => stamp && Number.isFinite(Date.parse(stamp)) ? timeFormat.format(new Date(stamp)) : '—';
  const siteRank = site => siteOrder.includes(site) ? siteOrder.indexOf(site) : siteOrder.length;
  const badge = (status) => {
    const allowed = ['online','dark','fault','killed','open','acked','dismissed'];
    const node = el('span','fv-state' + (allowed.includes(status) ? ' fv-' + status : ''), label(status));
    return node;
  };
  const button = (text, fn, cls='fv-button') => {
    const b = el('button', cls, text);
    b.type = 'button';
    b.addEventListener('click', fn);
    return b;
  };
  function freshness(device) {
    if (!device.last_seen) return 'Awaiting heartbeat';
    if (ctx.historical) return time(device.last_seen) + ' UTC';
    const seconds = Math.max(0, Math.round((Date.parse(ctx.state.clock) - Date.parse(device.last_seen)) / 1000));
    if (!Number.isFinite(seconds)) return time(device.last_seen) + ' UTC';
    return seconds < 60 ? seconds + 's ago' : Math.floor(seconds / 60) + 'm ago';
  }
  function readingText(row) { return fmt.format(row.value) + ' ' + row.unit; }
  async function control(body, b) {
    if (ctx.historical || b.disabled) return;
    b.disabled = true;
    try {
      await ctx.api('control', body);
      await ctx.refresh();
      if (selected && details?.open) openDevice(selected);
    } catch (err) { ctx.notify(err.message); }
    finally { b.disabled = false; }
  }
  const action = (title, body) => button(title, e => control(body, e.currentTarget));
  function trace(id) {
    if (details?.open) details.close();
    ctx.openView('trace', id);
  }
  function addNextStep(container, alert) {
    const label = !ctx.historical && alert.state === 'acked' && Walkthrough.nextAfterAck(alert.id);
    if (!label) return;
    container.append(button(label, () => {
      if (details?.open) details.close();
      const next = document.querySelector('#walkthrough button');
      next?.scrollIntoView({block:'center'});
      next?.focus({preventScroll:true});
    }));
  }
  function fleetPane(node) {
    const groups = new Map();
    for (const d of display.fleet) {
      if (!groups.has(d.site)) groups.set(d.site, []);
      groups.get(d.site).push(d);
    }
    const frag = document.createDocumentFragment();
    for (const [site, devices] of [...groups].sort((a,b) => siteRank(a[0]) - siteRank(b[0]))) {
      const group = el('section','fv-site');
      const head = el('div','fv-site-head');
      head.append(el('h3','fv-site-name',site), el('span','fv-site-count',devices.length + ' nodes'));
      if (!ctx.historical) {
        const cut = ctx.state.partitions?.includes(site);
        const toggle = action(cut ? 'Heal site' : 'Partition site', {action:cut ? 'heal' : 'partition',target:site});
        toggle.classList.add('fv-site-toggle'); toggle.ariaLabel = toggle.textContent + ' ' + site;
        head.append(toggle);
      }
      const grid = el('div','fv-grid');
      for (const d of devices) {
        const card = button('',() => openDevice(d.id),'fv-device');
        card.dataset.state = d.status;
        card.ariaLabel = 'Inspect ' + d.id + ', ' + label(d.kind) + ', ' + d.status;
        card.title = d.name + ' · ' + d.status + ' · ' + freshness(d);
        const line = el('span','fv-device-line');
        line.append(el('i','fv-led'),el('strong','',d.id),el('small','fv-device-status',d.status));
        const sample = d.metrics?.find(r => r.metric === 'vibration') || d.metrics?.[0];
        card.append(line, el('span','fv-kind',label(d.kind)), el('span','fv-value',sample ? readingText(sample) : '—'),el('span','fv-fresh',freshness(d)));
        grid.append(card);
      }
      group.append(head,grid); frag.append(group);
    }
    if (!groups.size) frag.append(el('p','fv-empty','No devices at this sequence.'));
    replacePane(node, frag);
  }

  function incidentPane(node) {
    const rows = [...display.alerts.map(row => ({row, type:'alert', at:row.raised_at})),
      ...display.events.map(row => ({row, type:'action', at:row.at}))]
      .sort((a,b) => Date.parse(b.at) - Date.parse(a.at));
    const frag = document.createDocumentFragment();
    for (const {row, type, at} of rows) {
      const item = el('article','fv-event');
      const head = el('div','fv-event-head');
      const title = el('strong','',label(type === 'alert' ? row.kind : row.action));
      head.append(title,el('time','fv-time',time(at)));
      const meta = el('div','fv-event-meta');
      if (type === 'alert') {
        meta.append(badge(row.state),el('span','',row.device_id));
        item.append(head,meta,el('p','fv-detail',row.detail));
        if (row.ack_at) item.append(el('p','fv-detail','Acknowledged by ' + row.ack_by + ' · ' + time(row.ack_at) + ' UTC'));
        const controls = el('div','fv-actions');
        if (!ctx.historical && row.state === 'open') controls.append(action('Acknowledge',{action:'ack',alert_id:row.id}));
        if (!ctx.historical && row.state !== 'dismissed') controls.append(action('Dismiss',{action:'dismiss',alert_id:row.id}));
        controls.append(button('Trace', () => trace(row.id)));
        addNextStep(controls,row);
        item.append(controls);
      } else {
        meta.append(el('span','',row.actor));
        if (row.target_id) {
          const target = el('span','fv-target',row.target_id);
          target.title = row.target_id; meta.append(target);
        }
        item.append(head,meta);
      }
      frag.append(item);
    }
    if (!rows.length) frag.append(el('p','fv-empty','No incidents or operator actions recorded.'));
    replacePane(node, frag);
  }
  function replacePane(node, fragment) {
    const buttons = [...node.querySelectorAll('button')];
    const focusIndex = buttons.indexOf(document.activeElement);
    const top = node.scrollTop;
    node.replaceChildren(fragment);
    node.scrollTop = top;
    if (focusIndex >= 0) node.querySelectorAll('button')[focusIndex]?.focus({preventScroll:true});
  }
  function metricTable(rows, received=false) {
    const box = el('div','fv-table-wrap');
    const table = el('table','fv-table');
    const tr = el('tr');
    for (const title of ['Metric','Reading','Source UTC', ...(received ? ['Received UTC'] : []), '']) tr.append(el('th','',title));
    const head = el('thead'); head.append(tr); table.append(head);
    const body = el('tbody');
    for (const row of rows) {
      const line = el('tr');
      line.append(el('td','',label(row.metric)),el('td','',readingText(row)),el('td','',time(row.valid_time)));
      if (received) line.append(el('td','',time(row.received_time)));
      const cell = el('td');
      cell.append(button('Trace',() => trace(row.id))); line.append(cell); body.append(line);
    }
    table.append(body); box.append(table); return box;
  }
  function deviceControls(device) {
    const body = el('div','fv-controls');
    const cut = ctx.state.partitions?.includes(device.id);
    const dead = ctx.state.killed?.includes(device.id);
    body.append(action(cut ? 'Heal device link' : 'Partition device',{action:cut ? 'heal' : 'partition',target:device.id}),
      action(dead ? 'Restore node' : 'Kill node',{action:dead ? 'restore' : 'kill',device_id:device.id}));
    if (ctx.state.partitions?.includes(device.site)) body.append(el('span','fv-detail',device.site + ' site link is partitioned.'));
    const form = el('form','fv-form');
    const selectLabel = el('label','','Metric');
    const select = el('select');
    const thresholds = device.config?.thresholds || {};
    const metrics = [...new Set([...(device.metrics || []).map(r => r.metric), ...Object.keys(thresholds)])];
    if (!metrics.length) return body;
    for (const metric of metrics) {
      const option = el('option','',label(metric)); option.value = metric; select.append(option);
    }
    selectLabel.append(select);
    const limitLabel = el('label','','Alert threshold');
    const input = el('input'); input.type = 'number'; input.step = 'any'; input.required = true;
    const populate = () => { input.value = thresholds[select.value] ?? ''; };
    select.addEventListener('change',populate); populate();
    limitLabel.append(input); const save = el('button','fv-button','Save threshold'); save.type = 'submit';
    form.addEventListener('submit',e => {
      e.preventDefault();
      if (form.reportValidity()) control({action:'config',device_id:device.id,patch:{thresholds:{[select.value]:input.valueAsNumber}}},save);
    });
    form.append(selectLabel,limitLabel,save); body.append(form); return body;
  }
  async function openDevice(id) {
    const device = display.fleet.find(d => d.id === id);
    if (!device) return;
    if (!details) {
      details = el('dialog','fv-dialog');
      details.setAttribute('aria-labelledby','fv-dialog-title');
      document.body.append(details);
      details.addEventListener('close',() => { selected = null; historyToken++; });
      details.addEventListener('click',e => { if (e.target === details) {
        const r = details.getBoundingClientRect();
        if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) details.close();
      } });
    }
    selected = id;
    const token = ++historyToken;
    const head = el('header','fv-dialog-head');
    const name = el('h2','',device.id + ' · ' + label(device.kind));
    name.id = 'fv-dialog-title';
    const dismiss = button('Close',() => details.close());
    head.append(name,dismiss);
    const sub = el('div','fv-dialog-meta');
    const content = el('div','fv-dialog-content');
    const latest = el('section','fv-latest');
    const incidentList = el('section','fv-device-incidents');
    content.append(latest);
    if (!ctx.historical) content.append(el('h3','','Device controls'),deviceControls(device));
    content.append(incidentList);
    const history = el('section','fv-history');
    if (!ctx.historical) {
      history.append(el('h3','','Recent samples'),el('p','fv-empty','Loading samples…')); content.append(history);
    }
    details.replaceChildren(head,sub,content);
    if (!details.open) details.showModal();
    updateDevice(device);
    if (ctx.historical) return;
    try {
      const {readings} = await ctx.api('readings',{device_id:id});
      if (token !== historyToken || !details.open) return;
      history.replaceChildren(el('h3','','Recent samples'), readings.length ? metricTable(readings,true) : el('p','fv-empty','Awaiting samples.'));
    } catch (err) {
      if (token === historyToken) history.replaceChildren(el('p','fv-empty',err.message));
    }
  }
  function updateDevice(device) {
    const sub = details.querySelector('.fv-dialog-meta');
    sub.replaceChildren(badge(device.status), el('span','',device.name), el('span','','Heartbeat ' + freshness(device)));
    details.querySelector('.fv-latest').replaceChildren(el('h3','','Latest readings'),
      device.metrics?.length ? metricTable(device.metrics) : el('p','fv-empty','Awaiting samples.'));
    const list = details.querySelector('.fv-device-incidents');
    list.replaceChildren();
    for (const a of display.alerts.filter(a => a.device_id === device.id)) {
      if (!list.firstChild) list.append(el('h3','','Device alerts'));
      const row = el('div','fv-device-alert');
      row.append(badge(a.state),el('span','',a.detail));
      if (!ctx.historical && a.state === 'open') row.append(action('Acknowledge',{action:'ack',alert_id:a.id}));
      row.append(button('Trace', () => trace(a.id)));
      addNextStep(row,a);
      list.append(row);
    }
  }

  window.FleetView = {update(next, context) {
    const modeChanged = ctx && ctx.historical !== context.historical;
    ctx = context; display = next;
    if (modeChanged && details?.open) details.close();
    if (details?.open && selected) {
      const device = display.fleet.find(d => d.id === selected);
      if (device) updateDevice(device);
    }
    const fleet = document.getElementById('fleet'), incidents = document.getElementById('incidents');
    if (fleet) {
      const key = JSON.stringify([display.fleet,ctx.historical,ctx.state.clock,ctx.state.partitions]);
      if (key !== prevFleet) { fleetPane(fleet); prevFleet = key; }
    }
    if (incidents) {
      const key = JSON.stringify([display.alerts,display.events,ctx.historical,display.alerts.map(a => Walkthrough.nextAfterAck(a.id))]);
      if (key !== prevIncidents) { incidentPane(incidents); prevIncidents = key; }
    }
  }};
})();
