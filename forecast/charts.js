/* The page's charts: the waterfall of reasons, what-if lines and dots, a game's timeline, and calibration. */
(function (root) {
  'use strict';
  const { percent, points } = root.ForecastMoment;
  const { escapeHtml } = root.ForecastCourt;

  const tip = (() => {
    let node;
    return {
      show(html, x, y) {
        if (!node) { node = document.createElement('div'); node.className = 'tip'; document.body.append(node); }
        node.innerHTML = html;
        node.hidden = false;
        const box = node.getBoundingClientRect();
        node.style.left = `${Math.max(8, Math.min(innerWidth - box.width - 8, x - box.width / 2))}px`;
        node.style.top = `${y - box.height - 14 < 8 ? y + 18 : y - box.height - 14}px`;
      },
      hide() { if (node) node.hidden = true; },
    };
  })();

  const SCALES = [[0.1, 0.05], [0.2, 0.05], [0.3, 0.1], [0.4, 0.1], [0.6, 0.2], [0.8, 0.2], [1, 0.25]];      // [axis top, tick step]
  const niceMax = value => (SCALES.find(([top]) => top >= value) || [1])[0];

  /* Reasons, stacked from the average possession to this one. rows: [{label, detail, value}] in probability units. */
  function waterfall(element, average, p, rows) {
    let at = average;
    const steps = rows.map(row => { const from = at; at += row.value; return { ...row, from, to: at }; });
    const low = Math.min(average, p, ...steps.map(s => s.to)), high = Math.max(average, p, ...steps.map(s => s.to));
    const pad = Math.max(0.02, (high - low) * 0.06), min = Math.max(0, low - pad), span = high + pad - min;
    const x = v => (100 * (v - min) / span).toFixed(2);
    const mark = v => `<span class="tick" style="left:${x(v)}%"></span>`;
    element.innerHTML = `<div class="fall" role="table" aria-label="Reasons, in percentage points">
      <div class="fall-row end" role="row"><span role="rowheader">Average possession</span><span class="track" role="cell">${mark(average)}</span><b role="cell">${percent(average, 1)}</b></div>
      ${steps.map(s => `<div class="fall-row" role="row"><span role="rowheader">${s.label}<small>${escapeHtml(s.detail)}</small></span>
        <span class="track" role="cell" aria-hidden="true"><i class="${s.value < 0 ? 'down' : 'up'}" style="left:${x(Math.min(s.from, s.to))}%;width:${(100 * Math.abs(s.value) / span).toFixed(2)}%"></i></span>
        <b role="cell">${points(s.value)}</b></div>`).join('')}
      <div class="fall-row end" role="row"><span role="rowheader">This possession</span><span class="track" role="cell">${mark(p)}</span><b role="cell">${percent(p, 1)}</b></div></div>`;
  }

  const W = 420, H = 210, M = { left: 40, right: 14, top: 14, bottom: 30 };

  function frame(yMax, xTicks, body, label) {
    const y = v => M.top + (H - M.top - M.bottom) * (1 - v / yMax), step = SCALES.find(([top]) => top === yMax)[1], steps = Array.from({ length: Math.round(yMax / step) + 1 }, (_, i) => i * step);
    return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${escapeHtml(label)}">
      ${steps.map(v => `<path class="grid" d="M${M.left} ${y(v).toFixed(1)}H${W - M.right}"/><text class="axis" x="${M.left - 7}" y="${(y(v) + 4).toFixed(1)}" text-anchor="end">${percent(v)}</text>`).join('')}
      ${xTicks.map(([px, text]) => `<text class="axis" x="${px.toFixed(1)}" y="${H - 9}" text-anchor="middle">${text}</text>`).join('')}${body(y)}</svg>`;
  }

  /* A step line over data [{x, p}], evenly spaced, with the current value marked and a crosshair. */
  function line(element, data, options) {
    const yMax = niceMax(Math.max(...data.map(d => d.p)) * 1.05);
    const px = i => M.left + (W - M.left - M.right) * i / (data.length - 1);
    const now = data.findIndex(d => d.now);
    element.innerHTML = frame(yMax, options.ticks.map(([i, t]) => [px(i), t]), y => {
      const path = data.map((d, i) => `${i ? 'L' : 'M'}${px(i).toFixed(1)} ${y(d.p).toFixed(1)}`).join('');
      return `<path class="line" d="${path}"/><path class="cross" visibility="hidden" d=""/>` +
        (now < 0 ? '' : `<circle class="now" cx="${px(now).toFixed(1)}" cy="${y(data[now].p).toFixed(1)}" r="6"/>`);
    }, options.label);
    const svg = element.firstElementChild, cross = svg.querySelector('.cross');
    svg.onpointermove = event => {
      const box = svg.getBoundingClientRect();
      const i = Math.round(((event.clientX - box.left) / box.width * W - M.left) / (W - M.left - M.right) * (data.length - 1));
      const d = data[Math.max(0, Math.min(data.length - 1, i))], cx = px(data.indexOf(d));
      cross.setAttribute('d', `M${cx.toFixed(1)} ${M.top}V${H - M.bottom}`);
      cross.setAttribute('visibility', 'visible');
      tip.show(`<b>${percent(d.p, 1)}</b> ${escapeHtml(options.text(d))}`, box.left + cx / W * box.width, event.clientY);
    };
    svg.onpointerleave = () => { tip.hide(); cross.setAttribute('visibility', 'hidden'); };
    svg.onclick = event => {
      const box = svg.getBoundingClientRect();
      const i = Math.round(((event.clientX - box.left) / box.width * W - M.left) / (W - M.left - M.right) * (data.length - 1));
      options.pick(data[Math.max(0, Math.min(data.length - 1, i))]);
    };
  }

  /* One dot per category, sorted as given. */
  function dots(element, data, pick) {
    const max = niceMax(Math.max(...data.map(d => d.p)) * 1.05);
    const focused = element.contains(document.activeElement) ? document.activeElement.dataset.key : null;
    element.innerHTML = `<div class="dots">${data.map((d, i) => `<button type="button" data-i="${i}" data-key="${d.key}" aria-pressed="${Boolean(d.now)}">
      <span>${escapeHtml(d.label)}</span><span class="rail"><i style="left:${(100 * d.p / max).toFixed(1)}%"></i></span><b>${percent(d.p, 1)}</b></button>`).join('')}</div>`;
    element.firstElementChild.onclick = event => {
      const button = event.target.closest('button');
      if (button) pick(data[Number(button.dataset.i)]);
    };
    if (focused) { const again = element.querySelector(`[data-key="${focused}"]`); if (again) again.focus(); }
  }

  /* Every possession of a game. rows: [{p, period, foul (1, 0 or null), text}] */
  function timeline(element, rows, current, average, pick) {
    const width = 1000, height = 116, base = height - 18, max = niceMax(Math.max(0.3, ...rows.map(r => r.p)));
    const step = width / Math.max(rows.length, 60), y = v => base - (base - 14) * v / max;
    const periods = rows.map((r, i) => i === 0 || r.period !== rows[i - 1].period ? [i, r.period] : null).filter(Boolean);
    // The slider stays in place between draws, so a drag or a run of key presses is not cut off.
    if (!element.querySelector('.strip')) element.innerHTML = '<div class="strip"></div><input type="range" min="0" aria-label="Possession">';
    const [strip, input] = element.children;
    strip.innerHTML = `<svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" aria-hidden="true">
      ${rows.map((r, i) => `<rect class="bar${i === current ? ' at' : ''}${r.foul ? ' foul' : ''}" x="${(i * step + step * .12).toFixed(2)}" y="${y(r.p).toFixed(1)}" width="${(step * .76).toFixed(2)}" height="${(base - y(r.p)).toFixed(1)}"/>`).join('')}
      <path class="mean" d="M0 ${y(average).toFixed(1)}H${width}"/>
      ${periods.slice(1).map(([i]) => `<path class="split" d="M${(i * step).toFixed(1)} 4V${height}"/>`).join('')}</svg>
      <div class="period-names" aria-hidden="true">${periods.map(([i, period]) => `<span style="left:${(100 * i * step / width).toFixed(2)}%">${root.ForecastMoment.periodText(period)}</span>`).join('')}</div>`;
    input.max = rows.length - 1;
    input.value = current;
    input.setAttribute('aria-valuetext', rows[current].text);
    input.style.width = `${(100 * rows.length * step / width).toFixed(2)}%`;
    input.oninput = () => pick(Number(input.value));
    const find = event => {
      const box = strip.getBoundingClientRect();
      return Math.floor((event.clientX - box.left) / box.width * width / step);
    };
    strip.onclick = event => { const i = find(event); if (rows[i]) pick(i); };
    element.onpointermove = event => {
      const row = rows[find(event)];
      if (row) tip.show(`<b>${percent(row.p, 1)}</b> ${escapeHtml(row.text)}`, event.clientX, element.getBoundingClientRect().top);
      else tip.hide();
    };
    element.onpointerleave = () => tip.hide();
  }

  /* Forecast against what happened. groups: [{name, bins: [{p, y, n}]}] */
  function calibration(element, groups, max) {
    const size = 340, left = 62, m = 44, x = v => left + (size - left - 18) * v / max, y = v => size - m - (size - m - 12) * v / max;
    const ticks = Array.from({ length: Math.round(max / 0.1) + 1 }, (_, i) => i / 10);
    element.innerHTML = `<svg viewBox="0 0 ${size} ${size}" role="img" aria-label="Forecast chance against how often a foul was called; the table below has the same numbers">
      ${ticks.map(v => `<path class="grid" d="M${x(0)} ${y(v).toFixed(1)}H${x(max)}"/><text class="axis" x="${left - 7}" y="${(y(v) + 4).toFixed(1)}" text-anchor="end">${percent(v)}</text><text class="axis" x="${x(v).toFixed(1)}" y="${size - m + 18}" text-anchor="middle">${percent(v)}</text>`).join('')}
      <text class="axis" x="${(x(0) + x(max)) / 2}" y="${size - 6}" text-anchor="middle">Forecast chance</text>
      <text class="axis" transform="translate(12 ${(y(0) + y(max)) / 2}) rotate(-90)" text-anchor="middle">How often a foul was called</text>
      <path class="ideal" d="M${x(0)} ${y(0)}L${x(max)} ${y(max)}"/>
      ${groups.map((g, k) => g.bins.map(b => `<circle class="dot s${k}" cx="${x(b.p).toFixed(1)}" cy="${y(b.y).toFixed(1)}" r="5" data-tip="${escapeHtml(`${g.name}: said ${percent(b.p, 1)}, called ${percent(b.y, 1)} of ${b.n.toLocaleString('en-US')} possessions`)}"/>`).join('')).join('')}</svg>`;
    element.onpointerover = event => {
      const text = event.target.dataset && event.target.dataset.tip;
      if (text) tip.show(escapeHtml(text), event.clientX, event.clientY);
      else tip.hide();
    };
    element.onpointerleave = () => tip.hide();
  }

  root.ForecastCharts = { waterfall, line, dots, timeline, calibration };
})(self);
