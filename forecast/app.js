/* Page wiring: where the moment comes from (built, live, replayed), the controls, and the display. */
(function () {
  'use strict';
  const M = ForecastMoment, Live = ForecastLive, Court = ForecastCourt, Charts = ForecastCharts, esc = Court.escapeHtml;
  const $ = id => document.getElementById(id);
  const SIDES = ['away', 'home'];
  // The 2026-27 season is the study's unseen test: the page forecasts those games but never tallies calls against them.
  const UNSEEN_FROM = '2026-10-01';
  const POLL_SECONDS = 15, BOARD_SECONDS = 60;
  const REASONS = [['clock_score', 'Clock and score'], ['team_fouls', 'Team fouls'], ['start', 'Start of the possession'],
    ['attackers', 'Players on offense'], ['defenders', 'Players on defense'], ['teams', 'Team habits'], ['officials', 'Officials'],
    ['foul_trouble', 'Personal fouls'], ['game_flow', 'Fouls so far'], ['setting', 'Schedule and season']];

  let engine, priors, directory, record;
  const state = { mode: 'build', s: null, auto: new Set(), game: null, edited: false, timer: null, poll: null, event: null, open: 0, polled: false };

  const fetchJson = async path => {
    const response = await fetch(path);
    if (!response.ok) throw new Error(`${path}: ${response.status}`);
    return response.json();
  };

  // ---- names and colours ----
  const team = code => priors.teams[code] || { city: code, name: code, color: '#536578' };
  const luminance = hex => {
    const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255).map(v => v <= .04 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
    return .2126 * r + .7152 * g + .0722 * b;
  };
  const look = {
    // The game's own number if its feed gave one, else today's roster number if the player is still on that team.
    player: (p, code) => { const r = priors.players[p.id] || {}; return { jersey: p.jersey || (r.team === code ? r.jersey : null) }; },
    color: code => team(code).color,
    ink: code => luminance(team(code).color) > .183 ? '#000000' : '#ffffff',
  };
  const rates = id => ForecastEngine.playerRates(priors, id), effect = id => ForecastEngine.playerEffect(priors, id);
  const sidesOf = s => ({ off: s[s.offense], def: s[M.other(s.offense)] });

  // ---- the forecast of the moment on screen ----
  const stored = () => state.game && !state.edited ? state.game.rows[state.game.index].stored || null : null;
  function current() {
    if (stored()) return stored();
    const why = engine.explain(state.s), kinds = engine.predict(state.s);
    return { p: why.p, average: why.average, groups: why.groups, shooting: kinds.p * kinds.shooting_given_foul,
      shares: engine.shares(state.s) };
  }

  function details(s) {
    const { off, def } = sidesOf(s), margin = off.score - def.score;
    const short = M.shortNames([...(off.players || []), ...(def.players || [])]);
    // The player who moves the forecast most, for either lineup. A replay brings its own, from the ratings of its time.
    const lead = (t, side) => {
      if (!t.players) return `${t.team} lineup not known, its usual one assumed`;
      const [top, value] = stored() ? stored().lead[side === 'off' ? 0 : 1] : ForecastEngine.leading(priors, t.players, side);
      return `${short(t.players[top])} ${M.points(value)}, the most of the five`;
    };
    const limit = ForecastEngine.FOUL_TROUBLE[s.period] || 5;
    const trouble = def.players ? def.players.filter(p => p.pf >= limit) : [];
    const penalty = ForecastEngine.inPenalty(def.team_fouls, def.late_team_fouls, s.clock, s.period);
    const crew = (s.officials || []).filter(id => id !== null && priors.officials[id]).map(id => M.lastName(priors.officials[id].name));
    const ending = M.ENDINGS.find(e => e[0] === s.prev_end)[1];
    const tired = [off, def].filter(t => t.rest_days === 1).map(t => t.team);
    return {
      clock_score: `${margin === 0 ? 'Tied' : `${off.team} ${margin > 0 ? 'leads' : 'trails'} by ${Math.abs(margin)}`}, ${M.clockText(s.clock)} left in ${M.periodText(s.period)}`,
      team_fouls: penalty ? `${off.team} in the bonus, ${def.team} has ${def.team_fouls}` : `${def.team} has ${def.team_fouls}, no bonus yet`,
      start: ending + (s.after_timeout ? ', then a timeout' : ''),
      attackers: lead(off, 'off'),
      defenders: lead(def, 'def'),
      teams: `${off.team} with the ball, ${def.team} defending`,
      foul_trouble: !def.players ? 'Lineup not known' : trouble.length ? `${trouble.map(short).join(', ')} in foul trouble` : 'No defender in foul trouble',
      game_flow: s.possessions_so_far ? `${def.counted_fouls + off.counted_fouls} in ${s.possessions_so_far} possessions` : 'Game just started',
      officials: crew.length ? crew.join(', ') : 'Crew not named, an average one assumed',
      setting: (s.playoff ? `Playoffs${s.playoff_game_number ? `, game ${s.playoff_game_number}` : ''}` : 'Regular season') +
        (tired.length ? `, ${tired.join(' and ')} on a back-to-back` : ''),
    };
  }

  function render() {
    const s = state.s, now = current(), { off, def } = sidesOf(s), text = details(s);
    drawScoreboard(s);
    Court.update($('court'), s, now.p, now.average, now.shares, look);
    const answer = `<strong>${M.oneIn(now.p)}</strong> possessions like this one bring a defensive foul on ${esc(team(def.team).city)}. ` +
      `<span>Shooting foul ${M.percent(now.shooting)}, any other kind ${M.percent(now.p - now.shooting)}.</span>`;
    $('answer').setAttribute('aria-live', state.timer ? 'off' : 'polite');
    if ($('answer').dataset.text !== answer) { $('answer').innerHTML = answer; $('answer').dataset.text = answer; }
    Charts.waterfall($('waterfall'), now.average, now.p, REASONS.map(([key, label]) => ({ label, detail: text[key], value: now.groups[key] || 0 })));
    drawWho(now.shares, off, def);
    $('mini').innerHTML = `<b>${M.percent(now.p)}</b><span>${esc(s.away.team)} ${s.away.score}, ${esc(s.home.team)} ${s.home.score}<small>${esc(rowText(s))}</small></span>`;
    drawGameLine(now);
    $('whatif').hidden = Boolean(stored());            // those charts run on the current model, not the replay's
    if (!stored()) drawWhatIf(s);
    drawControls(s);
    state.polled = false;
  }

  // One draw per frame, and none while a button is held down: replacing it would lose the click. A clock slider being
  // dragged is kept too; touch and Safari never give it the focus, so the press and its own events say when.
  let queued = false, held = false, waiting = false, sliding = false;
  const renderSoon = () => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; if (held) waiting = true; else render(); });
  };
  const release = () => { const late = waiting || sliding; held = waiting = sliding = false; if (late) setTimeout(renderSoon, 0); };
  document.addEventListener('pointerdown', event => {
    if (event.button || event.ctrlKey) return;           // a press that opens a menu may never be released
    held = Boolean(event.target.closest('button, summary, label, svg'));
    sliding = event.target.matches('[data-range]');
  }, true);
  for (const name of ['pointerup', 'pointercancel']) window.addEventListener(name, release, true);
  window.addEventListener('blur', release);

  function drawScoreboard(s) {
    const { def } = sidesOf(s);
    const side = name => {
      const t = s[name], opponent = s[M.other(name)];
      const bonus = ForecastEngine.inPenalty(opponent.team_fouls, opponent.late_team_fouls, s.clock, s.period);
      return `<div class="team ${name}" style="--team:${look.color(t.team)}"><span class="team-name"><b>${esc(t.team)}</b><small>${esc(team(t.team).name)}</small></span>
        <span class="score">${t.score}</span>
        <span class="fouls">${t.team_fouls} team foul${t.team_fouls === 1 ? '' : 's'}${bonus ? '<em>Bonus</em>' : ''}</span>
        ${s.offense === name ? '<span class="ball">Has the ball</span>' : ''}</div>`;
    };
    $('scoreboard').innerHTML = `${side('away')}<div class="game-clock"><b>${M.clockText(s.clock)}</b><span>${M.periodText(s.period)}</span></div>${side('home')}`;
    $('scoreboard').setAttribute('aria-label', `${s.away.team} ${s.away.score}, ${s.home.team} ${s.home.score}, ${M.clockText(s.clock)} left in ${M.periodText(s.period)}, ${def.team} defending`);
  }

  function drawWho(shares, off, def) {
    const top = (players, share) => players && share ? players.map((p, i) => [p, share[i]]).sort((a, b) => b[1] - a[1]).slice(0, 2)
      .map(([p, v]) => `<li><span>${esc(p.name)}</span><b>${M.percent(v)}</b></li>`).join('') : '';
    const on = top(def.players, shares.defense), by = top(off.players, shares.offense);
    $('who').innerHTML = on && by ? `<div><h3>If one is called, it is most likely on</h3><ol>${on}</ol></div><div><h3>and drawn by</h3><ol>${by}</ol></div>` : '';
  }

  // ---- what-if ----
  const vary = change => { const s = M.copy(state.s); change(s); return engine.predict(M.tidy(s)).p; };
  function drawWhatIf(s) {
    const { off } = sidesOf(s), length = M.periodLength(s.period), step = length / 60;
    const clocks = Array.from({ length: 61 }, (_, i) => length - i * step), nearest = clocks.reduce((a, b) => Math.abs(b - s.clock) < Math.abs(a - s.clock) ? b : a);
    Charts.line($('chart-clock'), clocks.map(clock => ({ clock, now: clock === nearest,
      p: vary(m => { if (clock !== nearest) M.autofill(M.tidy(M.setClock(m, clock)), state.auto, rates); }) })), {
      ticks: [0, 15, 30, 45, 60].map(i => [i, M.clockText(clocks[i])]), label: 'Forecast by time left in the period',
      text: d => `with ${M.clockText(d.clock)} left`, pick: d => edit(m => M.setClock(m, Math.round(d.clock))) });
    const margin = off.score - s[M.other(s.offense)].score, margins = Array.from({ length: 41 }, (_, i) => i - 20);
    const set = (m, value) => { const o = m[m.offense], d = m[M.other(m.offense)]; const base = Math.max(o.score, d.score, 20); o.score = value > 0 ? base : base + value; d.score = value > 0 ? base - value : base; };
    Charts.line($('chart-margin'), margins.map(value => ({ value, p: vary(m => set(m, value)), now: value === margin })), {
      ticks: [[0, 'Down 20'], [10, '−10'], [20, 'Tied'], [30, '+10'], [40, 'Up 20']], label: 'Forecast by score margin',
      text: d => d.value === 0 ? 'if tied' : `if ${off.team} ${d.value > 0 ? 'leads' : 'trails'} by ${Math.abs(d.value)}`, pick: d => edit(m => set(m, d.value)) });
    const endings = M.ENDINGS.filter(([key]) => key === s.prev_end || !['other', 'jump_ball', 'period_start'].includes(key));
    Charts.dots($('chart-ending'), endings.map(([key, label]) => ({ key, label, now: key === s.prev_end,
      p: key === s.prev_end ? engine.predict(s).p : vary(m => { M.setEnding(m, key); if (state.auto.has('prev_possession_seconds')) M.autofill(m, new Set(['prev_possession_seconds'])); }) })),
    d => { if (d.key !== state.s.prev_end) edit(m => M.setEnding(m, d.key)); });
  }

  // ---- editing ----
  function edit(change) {
    if (state.game && !state.edited) { stopPlaying(); state.edited = true; state.auto = new Set(); }
    change(state.s);
    M.autofill(M.tidy(state.s), state.auto, rates);
    renderSoon();
  }
  const touch = (key, change) => edit(m => { state.auto.delete(key); change(m); });

  const stepper = (key, label, value, max = 200) => `<div class="stepper" role="group" aria-label="${esc(label)}">
    <button type="button" data-step="${key}" data-by="-1" aria-label="${esc(label)}: one less"${value <= 0 ? ' disabled' : ''}>−</button>
    <input data-number="${key}" inputmode="numeric" value="${value}" data-max="${max}" aria-label="${esc(label)}">
    <button type="button" data-step="${key}" data-by="1" aria-label="${esc(label)}: one more"${value >= max ? ' disabled' : ''}>+</button></div>`;
  const CHOICES = { period: 'Quarter', offense: 'Team with the ball', playoff_game_number: 'Game of the series' };
  const choice = (name, options, value) => `<div class="choice" role="group" aria-label="${CHOICES[name]}">${options.map(([v, label]) =>
    `<button type="button" data-choice="${name}" data-value="${v}" aria-pressed="${String(v) === String(value)}">${esc(label)}</button>`).join('')}</div>`;
  const guessed = key => state.auto.has(key) ? '<small class="guess">estimated</small>' : '';

  let moreOpen = false, behind = false;
  function drawControls(s) {
    const form = $('controls'), active = document.activeElement;
    if (active && form.contains(active) && active.matches('input[data-number], input[data-clock]') && active.dataset.dirty) return;
    if (state.polled && active && form.contains(active) && active.matches('select')) { behind = true; return; }       // its menu may be open
    const keep = active && form.contains(active) ? ['data-slot', 'data-step', 'data-by', 'data-choice', 'data-value', 'data-number', 'data-clock', 'data-range', 'data-select', 'data-check']
      .filter(a => active.hasAttribute(a)).map(a => `[${a}="${active.getAttribute(a)}"]`).join('') : '';
    if (sliding) {
      form.querySelector('[data-clock]').value = M.clockText(s.clock);
      return;
    }
    const pair = (path, label, max) => `<div class="pair">${SIDES.map(name => `<div><span>${esc(s[name].team)} ${guessed(`${name}.${path}`)}</span>${stepper(`${name}.${path}`, `${s[name].team} ${label}`, s[name][path], max)}</div>`).join('')}</div>`;
    const refs = Object.entries(priors.officials).sort((a, b) => a[1].name.localeCompare(b[1].name));
    const crew = [0, 1, 2].map(i => (s.officials || [])[i] ?? '');
    behind = false;
    form.innerHTML = `
      <fieldset class="wide"><legend>Clock</legend>${choice('period', [[1, 'Q1'], [2, 'Q2'], [3, 'Q3'], [4, 'Q4'], [5, 'OT']], Math.min(s.period, 5))}
        <div class="clock-row"><input type="range" data-range="clock" min="0" max="${M.periodLength(s.period)}" step="1" value="${M.periodLength(s.period) - s.clock}" aria-label="Time left in the period" aria-valuetext="${M.clockText(s.clock)} left">
        <input data-clock="1" value="${M.clockText(s.clock)}" aria-label="Time left, minutes and seconds" size="6"></div></fieldset>
      <fieldset><legend>Ball</legend>${choice('offense', SIDES.map(n => [n, team(s[n].team).name]), s.offense)}</fieldset>
      <fieldset><legend>Score</legend>${pair('score', 'score', 200)}</fieldset>
      <fieldset><legend>Team fouls this period</legend>${pair('team_fouls', 'team fouls', 15)}
        ${s.clock <= 120 ? `<p class="sub">Of those, in the last two minutes</p>${pair('late_team_fouls', 'team fouls in the last two minutes', 15)}` : ''}</fieldset>
      <fieldset><legend>Last possession</legend><label class="stack">Ended with <select data-select="prev_end">${M.ENDINGS.map(([v, label]) => `<option value="${v}"${v === s.prev_end ? ' selected' : ''}>${label}</option>`).join('')}</select></label>
        <label class="check"><input type="checkbox" data-check="after_timeout"${s.after_timeout ? ' checked' : ''}> A timeout came after it</label></fieldset>
      <fieldset class="wide"><legend>Officials</legend><div class="crew">${crew.map((id, i) => `<select data-select="official" data-slot="${i}" aria-label="Official ${i + 1}"><option value="">Not named</option>${refs.map(([rid, r]) => `<option value="${rid}"${String(rid) === String(id) ? ' selected' : ''}>${esc(r.name)}</option>`).join('')}</select>`).join('')}</div></fieldset>
      <details class="wide" id="more"${moreOpen ? ' open' : ''}><summary>Game so far, rest and playoffs</summary><div class="more">
        <fieldset><legend>Defensive fouls called this game</legend>${pair('counted_fouls', 'defensive fouls called this game', 60)}</fieldset>
        <fieldset><legend>Possessions so far ${guessed('possessions_so_far')}</legend>${stepper('possessions_so_far', 'possessions so far', s.possessions_so_far, 320)}</fieldset>
        <fieldset><legend>Days since last game</legend><div class="pair">${SIDES.map(n => `<div><span>${esc(s[n].team)}</span>${stepper(`${n}.rest_days`, `${s[n].team} days since last game`, s[n].rest_days || (s[n].season_opener ? 7 : 2), 7)}</div>`).join('')}</div></fieldset>
        <fieldset><legend>Playoffs</legend><label class="check"><input type="checkbox" data-check="playoff"${s.playoff ? ' checked' : ''}> Playoff game</label>
          ${s.playoff ? choice('playoff_game_number', [1, 2, 3, 4, 5, 6, 7].map(n => [n, String(n)]), s.playoff_game_number) : ''}</fieldset></div></details>`;
    form.querySelector('#more').ontoggle = event => { moreOpen = event.target.open; };
    if (keep) { const again = form.querySelector(keep); if (again) again.focus(); }
  }

  function setPath(key, value) {
    const [first, second] = key.split('.');
    touch(key, m => { if (second) m[first][second] = value; else m[first] = value; });
  }
  const getPath = key => { const [a, b] = key.split('.'); return b ? state.s[a][b] ?? 2 : state.s[a]; };

  function wireControls() {
    const form = $('controls');
    form.addEventListener('focusin', () => { if (state.timer) { stopPlaying(); renderSoon(); } });
    form.addEventListener('focusout', event => { if (behind && !form.contains(event.relatedTarget)) renderSoon(); });
    form.addEventListener('click', event => {
      const step = event.target.closest('[data-step]'), pick = event.target.closest('[data-choice]');
      if (step) {
        const key = step.dataset.step, low = key.endsWith('rest_days') ? 1 : 0, max = Number(step.parentElement.querySelector('input').dataset.max);
        setPath(key, Math.max(low, Math.min(max, getPath(key) + Number(step.dataset.by))));
      }
      if (pick) {
        const value = pick.dataset.value;
        edit(m => {
          if (pick.dataset.choice === 'offense') m.offense = value;
          else m[pick.dataset.choice] = Number(value);
          if (pick.dataset.choice === 'period' && (m.prev_end === 'period_start' || m.clock > M.periodLength(m.period))) M.setEnding(m, 'period_start');
        });
      }
    });
    form.addEventListener('input', event => {
      const el = event.target;
      if (el.dataset.range) { sliding = true; edit(m => M.setClock(m, M.periodLength(m.period) - Number(el.value))); }
      if (el.dataset.number || el.dataset.clock) el.dataset.dirty = '1';
    });
    const commit = el => {
      if (!el.dataset.dirty) return;
      delete el.dataset.dirty;
      if (el.dataset.clock) {
        const clock = M.parseClock(el.value, state.s.period);
        if (clock !== null) edit(m => M.setClock(m, clock)); else renderSoon();
      } else if (/^\d+$/.test(el.value.trim())) {
        setPath(el.dataset.number, Math.max(el.dataset.number.endsWith('rest_days') ? 1 : 0, Math.min(Number(el.dataset.max), Number(el.value))));
      } else renderSoon();
    };
    form.addEventListener('change', event => {
      const el = event.target;
      if (el.dataset.number || el.dataset.clock) commit(el);
      if (el.dataset.range) { sliding = false; renderSoon(); }
      if (el.dataset.select === 'prev_end') edit(m => M.setEnding(m, el.value));
      if (el.dataset.select === 'official') edit(m => {
        m.officials = [...form.querySelectorAll('[data-select="official"]')].map(x => x.value).filter((v, i, all) => v && all.indexOf(v) === i).map(Number);
      });
      if (el.dataset.check) edit(m => { m[el.dataset.check] = el.checked ? 1 : 0; if (el.dataset.check === 'playoff') m.playoff_game_number = el.checked ? 1 : null; });
    });
    form.addEventListener('keydown', event => { if (event.key === 'Enter' && event.target.matches('input')) { event.preventDefault(); commit(event.target); } });
  }

  // ---- players ----
  function openPlayer(side, slot) {
    stopPlaying();
    const dialog = $('player-dialog'), t = state.s[side], role = state.s.offense === side ? 'off' : 'def';
    if (!t.players) edit(m => { m[side].players = M.lineup(priors, t.team); });
    const player = state.s[side].players[slot], taken = new Set(SIDES.flatMap(n => state.s[n].players || []).map(p => String(p.id)));
    const everyone = Object.entries(priors.players).map(([id, p]) => ({ id, ...p })).sort((a, b) => a.name.localeCompare(b.name));
    const row = p => `<li><button type="button" data-id="${p.id}"${taken.has(p.id) ? ' disabled' : ''}><span>${p.jersey ? `<i>${esc(p.jersey)}</i>` : ''}${esc(p.name)}</span>
      <small>${p.effect ? M.points(effect(p.id)[role]) : 'no rating, counts as average'}</small></button></li>`;
    dialog.innerHTML = `<form method="dialog"><h2 id="player-title">${esc(player.name)}</h2>
      <div class="pf"><span>Personal fouls</span><div class="choice" role="group" aria-label="Personal fouls">${[0, 1, 2, 3, 4, 5].map(n => `<button type="button" data-pf="${n}" aria-pressed="${n === (player.pf || 0)}">${n}</button>`).join('')}</div></div>
      <label class="stack">Put someone else in <input type="search" placeholder="Search every player" autocomplete="off"></label>
      <p class="sub">The number is the model’s rating of each player ${role === 'off' ? 'on offense' : 'on defense'}: percentage points added to the chance of a foul on a typical possession, against an average player. The forecast itself usually moves a little less than this, and more when the team behind has to foul at the end. Small differences mean little.</p><ul class="roster"></ul>
      <button class="done">Done</button></form>`;
    const list = dialog.querySelector('.roster'), search = dialog.querySelector('input');
    const fill = () => {
      const words = Live.normalizeName(search.value);
      const found = words ? everyone.filter(p => Live.normalizeName(p.name).includes(words)).slice(0, 40) : everyone.filter(p => p.team === t.team);
      list.innerHTML = found.map(row).join('') || '<li class="none">No player by that name.</li>';
    };
    search.oninput = fill;
    fill();
    dialog.onclick = event => {
      const swap = event.target.closest('[data-id]'), pf = event.target.closest('[data-pf]');
      if (event.target === dialog) dialog.close();
      if (swap) { edit(m => { m[side].players[slot] = { ...M.person(priors, swap.dataset.id), pf: 0 }; }); dialog.close(); }
      if (pf) {
        touch(`${side}.pf`, m => { m[side].players[slot].pf = Number(pf.dataset.pf); });
        dialog.querySelectorAll('[data-pf]').forEach(b => b.setAttribute('aria-pressed', b === pf));
      }
    };
    dialog.onclose = () => { const chip = $('court').querySelector(`[data-side="${side}"][data-slot="${slot}"]`); if (chip) chip.focus();
      if (state.game && state.game.follow && !state.edited) goTo(state.game.rows.length - 1, true); else renderSoon(); };   // plays may have come in meanwhile
    dialog.showModal();
  }

  // ---- games ----
  function drawGameLine(now) {
    const g = state.game;
    $('game-line').hidden = !g;
    if (!g) return;
    const row = g.rows[g.index];
    Charts.timeline($('timeline'), g.rows, g.index, now.average, i => goTo(i));
    $('timeline-key').textContent = `Each bar is one possession and its height is the forecast.${g.rows.some(r => r.foul !== null) ? ' Orange means a defensive foul was called.' : ''} The dashed line is the average possession.`;
    $('step-back').disabled = g.index === 0;
    $('step-on').disabled = g.index === g.rows.length - 1;
    $('play').textContent = state.timer ? 'Pause' : 'Play';
    const live = g.live && !(g.follow && !state.edited);
    $('follow').hidden = !live && !state.edited;
    $('follow').textContent = g.live ? 'Back to live' : 'Back to the game';
    $('game-note').textContent = state.edited ? 'You changed this moment.' : g.live && g.follow ? `Following ESPN’s play-by-play, last checked ${g.updated}. It runs behind the broadcast.${g.started ? ' This possession has begun; the forecast is from its first moment.' : ''}` : `Possession ${g.index + 1} of ${g.rows.length}`;
    // A changed replay is forecast by the current model, which has seen that season: say so, and what it gave before the change.
    const note = state.edited && row.stored ? `The page’s current model now makes this forecast. It was trained on this season too, and gives the unchanged moment ${M.percent(engine.predict(row.situation).p, 1)}; the replay’s own forecast was ${M.percent(row.p, 1)}.` : g.note;
    const done = !state.edited && row.foul !== null && row.foul !== undefined;
    $('called').hidden = !done && !note;
    const seen = g.rows.slice(0, g.index + 1);
    $('called').innerHTML = (done ? `<b>${row.foul ? esc(row.call || 'Defensive foul called.') : 'No defensive foul called.'}</b> So far the forecasts add up to ${seen.reduce((a, r) => a + r.p, 0).toFixed(1)} possessions with a foul; ${seen.filter(r => r.foul).length} had one. ` : '') + (note ? `<span>${esc(note)}</span>` : '');
  }

  function goTo(index, keepFollowing) {
    const g = state.game;
    if (!g) return;
    g.index = Math.max(0, Math.min(g.rows.length - 1, index));
    if (!keepFollowing) g.follow = g.live && g.index === g.rows.length - 1;
    state.edited = false;
    state.auto = new Set();
    state.s = M.copy(g.rows[g.index].situation);
    renderSoon();
  }

  function stopPlaying() { clearInterval(state.timer); state.timer = null; }
  function togglePlay() {
    if (state.timer) stopPlaying();
    else {
      if (state.game.index >= state.game.rows.length - 1) goTo(0);
      else if (state.edited) goTo(state.game.index);
      state.timer = setInterval(() => { if (state.game.index >= state.game.rows.length - 1) { stopPlaying(); renderSoon(); } else goTo(state.game.index + 1); }, 850);
    }
    renderSoon();
  }

  const rowText = s => `${M.periodText(s.period)} ${M.clockText(s.clock)}, ${s[s.offense].team} ball`;

  function leaveGame() {
    stopPlaying();
    clearTimeout(state.poll);
    Object.assign(state, { game: null, edited: false, event: null, open: state.open + 1 });
    $('game-line').hidden = true;
    $('game-status').textContent = '';
    document.querySelectorAll('.game[aria-pressed="true"]').forEach(b => b.setAttribute('aria-pressed', false));
  }

  /* The day's games. Today's list is read again every minute while the tab is open. */
  let board = null;
  async function drawDay(date, again) {
    const status = $('live-status'), box = $('live-games');
    clearTimeout(board);
    if (date === today()) board = setTimeout(() => { if (state.mode === 'live' && $('live-date').value === date) drawDay(date, true); }, BOARD_SECONDS * 1000);
    if (again && document.hidden) return;
    if (!again) { status.textContent = 'Loading games.'; box.innerHTML = ''; }
    let games;
    try { games = await gamesOn(date); } catch (error) {
      if (!again && date === $('live-date').value) status.textContent = 'ESPN’s scoreboard did not load. Check your connection and pick the date again, or build a moment instead.';
      return;
    }
    if (date !== $('live-date').value) return;                  // another day was picked meanwhile
    const playing = games.filter(g => g.state === 'in').length, focused = box.contains(document.activeElement) ? document.activeElement.dataset.event : null;
    status.textContent = games.length ? '' : 'No NBA games on this date.';
    if (date === today()) { $('live-count').hidden = !playing; $('live-count').textContent = `${playing} on now`; }
    box.innerHTML = games.map(g => `<button type="button" class="game" data-event="${esc(g.event_id)}" aria-pressed="${g.event_id === state.event}" ${g.state === 'pre' ? 'disabled' : ''}>
      <span><b>${esc(g.away.tricode)}</b> ${g.state === 'pre' ? '' : g.away.score ?? ''}</span><span><b>${esc(g.home.tricode)}</b> ${g.state === 'pre' ? '' : g.home.score ?? ''}</span><small>${esc(g.detail)}</small></button>`).join('');
    if (focused) { const tile = [...box.children].find(b => b.dataset.event === focused); if (tile) tile.focus(); }
  }

  // ESPN is asked only after the viewer opens the Live tab, never on page load.
  const gamesOn = async date => Live.parseScoreboard(await Live.fetchScoreboard(date));
  const easternDay = shift => new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York' }).format(new Date(Date.now() - shift * 864e5));
  const today = () => easternDay(new Date().getUTCHours() < 10 ? 0.25 : 0);          // past-midnight games belong to the evening before

  /* Days since each team last played, from the six previous days' schedules; 7 stands for a week or more, as in training. */
  async function restDays(date, codes) {
    const day = new Date(`${date}T12:00:00Z`);
    const boards = await Promise.all([1, 2, 3, 4, 5, 6].map(n => gamesOn(new Date(day - n * 864e5).toISOString().slice(0, 10)).catch(() => null)));
    if (boards.includes(null)) return {};
    return Object.fromEntries(codes.map(code => { const n = boards.findIndex(b => b.some(g => !/postponed|cancel/i.test(g.detail) && (g.home.tricode === code || g.away.tricode === code))); return [code, n < 0 ? 7 : n + 1]; }));
  }

  /* What is missing or assumed in ESPN's feed of this game, in the visitor's terms. */
  function feedNotes(game) {
    const has = pattern => game.warnings.some(w => pattern.test(w)), strangers = game.unresolved.players, out = [];
    if (game.current_status === 'offense_unknown') out.push(`A jump ball decides who gets the ball next. ${team(game.home.tricode).city} is assumed until ESPN shows it.`);
    if (strangers.length) out.push(`${strangers.join(', ')} ${strangers.length === 1 ? 'is' : 'are'} not in the player list and count${strangers.length === 1 ? 's' : ''} as average.`);
    if (game.unresolved.officials.length) out.push(`${game.unresolved.officials.join(', ')} ${game.unresolved.officials.length === 1 ? 'is' : 'are'} not in the officials list and count${game.unresolved.officials.length === 1 ? 's' : ''} as average.`);
    if (has(/four officials/)) out.push('ESPN lists four officials without marking the alternate, so one of the three used may be wrong.');
    if (has(/points missing|score differs|personal fouls differ|substitution|starters missing/)) out.push('ESPN’s play-by-play has gaps in this game, so some lineups or foul counts may be off.');
    return out;
  }

  async function openGame(eventId) {
    leaveGame();
    const token = state.open, status = $('game-status');
    state.event = eventId;
    document.querySelectorAll('#live-games .game').forEach(b => b.setAttribute('aria-pressed', b.dataset.event === eventId));
    status.textContent = 'Loading the game.';
    const load = async first => {
      let game;
      try { game = Live.parseSummary(await Live.fetchSummary(eventId), directory); } catch (error) {
        if (token !== state.open) return;
        status.textContent = first ? 'This game’s play-by-play did not load. Try it again in a moment.' : 'Lost the feed for a moment. Trying again.';
        if (!first) state.poll = setTimeout(() => load(false), POLL_SECONDS * 1000);
        return;
      }
      if (token !== state.open) return;
      const situations = game.possessions.map(p => p.situation);
      if (game.current && game.current_status !== 'in_progress') situations.push(game.current);   // else it is the last row already
      if (!situations.length) { status.textContent = game.state === 'post' ? 'ESPN has no play-by-play for this game.' : 'No possessions yet. The forecast starts with the opening tip.'; if (game.state === 'in') state.poll = setTimeout(() => load(true), POLL_SECONDS * 1000); return; }
      const previous = state.game;
      const rest = previous ? previous.rest : await restDays(game.date, [game.home.tricode, game.away.tricode]);
      if (token !== state.open) return;
      const past = game.date < UNSEEN_FROM;
      const rows = situations.map((s, i) => {
        for (const name of SIDES) if (!s[name].rest_days) s[name].rest_days = s[name].season_opener ? 7 : rest[s[name].team] || null;
        s.date = game.date;
        const next = situations[i + 1], result = !past ? null : next && next.history ? next.history[i] : game.state === 'post' ? { counted: game.possessions[i].calls.length } : null;
        return { situation: s, p: engine.predict(s).p, period: s.period, text: rowText(s), foul: result ? Number(result.counted > 0) : null,
          call: result && result.counted ? Live.callText(game.possessions[i].calls) : '' };
      });
      const live = game.state === 'in';
      state.game = { rows, index: previous ? Math.min(previous.index, rows.length - 1) : live ? rows.length - 1 : 0, live, follow: previous ? previous.follow : live, rest,
        started: game.current_status === 'in_progress',
        updated: new Date().toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', second: '2-digit' }),
        note: [...(game.date <= priors.last_game_date ? [`The model and the player ratings already include games through ${M.dateText(priors.last_game_date)}, so a past game shows how the forecast behaves, not how accurate it is.`] : []), ...feedNotes(game)].join(' ') };
      status.textContent = '';
      state.polled = !first;
      if (first) $('player-dialog').close();                 // it was opened on the moment before this game
      if (first || (!state.edited && !$('player-dialog').open)) goTo(state.game.follow ? rows.length - 1 : state.game.index, state.game.follow); else renderSoon();
      if (live) state.poll = setTimeout(() => load(false), POLL_SECONDS * 1000);
    };
    await load(true);
  }

  // ---- replays ----
  async function drawReplays() {
    const box = $('replay-games');
    if (box.childElementCount) return;
    let index;
    try { index = await fetchJson('data/replays/index.json'); } catch (error) { box.innerHTML = '<p>The replays did not load. Reload the page to try again.</p>'; return; }
    box.innerHTML = index.map(g => `<button type="button" class="game" data-replay="${esc(g.id)}"><span><b>${esc(g.away)}</b> ${g.away_score}</span><span><b>${esc(g.home)}</b> ${g.home_score}</span><small>${esc(g.title)}</small></button>`).join('');
  }

  async function openReplay(id) {
    leaveGame();
    const token = state.open;
    document.querySelectorAll('#replay-games .game').forEach(b => b.setAttribute('aria-pressed', b.dataset.replay === id));
    let data;
    try { data = await fetchJson(`data/replays/${encodeURIComponent(id)}.json`); } catch (error) {
      if (token !== state.open) return;
      leaveGame();
      $('replay-status').textContent = 'That replay did not load. Try it again in a moment.';
      return;
    }
    if (token !== state.open) return;
    $('replay-status').textContent = '';
    const rows = data.possessions.map(r => {
      const s = r.situation;
      for (const name of SIDES) if (s[name].players) s[name].players = s[name].players.map(([pid, pf]) => ({ ...M.person(priors, pid), pf, jersey: data.jerseys[pid] }));
      return { situation: { ...s, history: [] }, p: r.p, period: s.period, text: rowText(s), foul: r.foul, call: r.call,
        stored: { p: r.p, average: data.average, groups: Object.fromEntries(data.groups.map((g, i) => [g, r.groups[i]])), shooting: r.shooting, shares: r.shares, lead: r.lead } };
    });
    state.game = { rows, index: 0, live: false, follow: false, rest: {}, note: data.note || '' };
    $('player-dialog').close();
    goTo(data.start || 0);
  }

  // ---- modes ----
  function setMode(mode) {
    if (mode !== state.mode) { leaveGame(); renderSoon(); }          // also drops a game still loading
    state.mode = mode;
    for (const name of ['build', 'live', 'replay']) {
      const tab = $(`tab-${name}`), on = name === mode;
      tab.setAttribute('aria-selected', on);
      tab.tabIndex = on ? 0 : -1;
      $(`panel-${name}`).hidden = !on;
    }
    if (mode === 'build' && state.s) {               // the moment on the stage goes on as a built one, under today's rules
      leaveGame();
      delete state.s.date;
      for (const side of SIDES) if (priors.teams[state.s[side].team]) $(`team-${side}`).value = state.s[side].team;
      renderSoon();
    }
    if (mode === 'live') drawDay($('live-date').value, $('live-games').childElementCount > 0);
    if (mode === 'replay') drawReplays();
  }

  function buildFrom(preset) {
    leaveGame();
    state.auto = new Set(M.AUTO);
    state.s = M.autofill(M.fromPreset(priors, preset, $('team-away').value, $('team-home').value), state.auto, rates);
    renderSoon();
  }

  function wireModes() {
    const names = ['build', 'live', 'replay'];
    for (const name of names) $(`tab-${name}`).onclick = () => setMode(name);
    document.querySelector('.modes').onkeydown = event => {
      const move = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
      if (!move) return;
      const next = names[(names.indexOf(state.mode) + move + names.length) % names.length];
      setMode(next);
      $(`tab-${next}`).focus();
    };
    const options = Object.entries(priors.teams).sort((a, b) => a[1].city.localeCompare(b[1].city) || a[1].name.localeCompare(b[1].name));
    for (const [id, code] of [['team-away', 'NYK'], ['team-home', 'BOS']]) {
      $(id).innerHTML = options.map(([key, t]) => `<option value="${key}">${esc(t.city)} ${esc(t.name)}</option>`).join('');
      $(id).value = code;
      $(id).onchange = () => {
        const side = id.slice(5), value = $(id).value;
        if ($('team-away').value === $('team-home').value) { const swap = $(side === 'home' ? 'team-away' : 'team-home'); swap.value = state.s[side].team; replaceTeam(M.other(side), swap.value); }
        replaceTeam(side, value);
      };
    }
    $('presets').innerHTML = M.PRESETS.map((p, i) => `<button type="button" data-preset="${i}">${esc(p.name)}</button>`).join('');
    $('presets').onclick = event => { const b = event.target.closest('[data-preset]'); if (b) buildFrom(M.PRESETS[b.dataset.preset]); };
    $('live-date').value = today();
    $('live-date').max = today();
    $('live-date').onchange = () => { if ($('live-date').value) drawDay($('live-date').value); };
    $('live-today').onclick = () => { $('live-date').value = today(); drawDay(today()); };
    $('live-games').onclick = event => { const b = event.target.closest('[data-event]'); if (b) openGame(b.dataset.event); };
    $('replay-games').onclick = event => { const b = event.target.closest('[data-replay]'); if (b) openReplay(b.dataset.replay); };
    $('step-back').onclick = () => { stopPlaying(); if (state.game) goTo(state.game.index - 1); };
    $('step-on').onclick = () => { stopPlaying(); if (state.game) goTo(state.game.index + 1); };
    $('play').onclick = togglePlay;
    $('follow').onclick = () => { stopPlaying(); goTo(state.game.live ? state.game.rows.length - 1 : state.game.index); };
    $('share').onclick = async () => {
      const link = `${location.origin}${location.pathname}#m=${M.encode(state.s, state.auto)}`;
      history.replaceState(null, '', link);
      const which = stored() ? ' It opens with the page’s current model, so the number will differ.' : '';
      try { await navigator.clipboard.writeText(link); $('share-status').textContent = `Link copied.${which}`; } catch (error) { $('share-status').textContent = `The link is in the address bar.${which}`; }
      setTimeout(() => { $('share-status').textContent = ''; }, which ? 9000 : 4000);
    };
  }

  function replaceTeam(side, code) {
    edit(m => { m[side].team = code; m[side].players = M.lineup(priors, code); state.auto.add(`${side}.pf`); });
  }

  function openLink() {
    const match = /^#m=([\w-]+)$/.exec(location.hash);
    if (!match) return !location.hash.startsWith('#m=') ? false : badLink();
    try {
      const { situation, auto } = M.decode(match[1], priors, ForecastEngine.PREV_END);
      leaveGame();
      setMode('build');
      state.s = situation;
      state.auto = auto;
      $('team-away').value = situation.away.team;
      $('team-home').value = situation.home.team;
      renderSoon();
      return true;
    } catch (error) { return badLink(); }
  }
  const badLink = () => { $('share-status').textContent = `That link could not be read${state.s ? '' : ', so this is an example moment'}.`; return false; };

  // ---- track record ----
  function drawRecord() {
    if (!record) { $('record').hidden = true; return; }
    $('record-body').innerHTML = `<div class="record-grid"><div class="record-text">${record.statements.map(t => `<p>${esc(t)}</p>`).join('')}
      <p>This forecast grew out of an earlier study, which tested a different model. <a href="../predictor/">See that study’s results</a></p></div><figure><figcaption>Forecast against what happened</figcaption><div class="legend">${record.calibration.map((g, k) => `<span class="s${k}">${esc(g.name)}</span>`).join('')}</div><div id="calibration"></div></figure></div>
      <details><summary>The numbers behind the chart</summary><div class="scroll"><table><thead><tr><th>Season</th><th>Possessions</th><th>Average forecast</th><th>Foul called</th></tr></thead><tbody>${record.calibration.flatMap(g => g.bins.map(b => `<tr><td>${esc(g.name)}</td><td>${b.n.toLocaleString('en-US')}</td><td>${M.percent(b.p, 1)}</td><td>${M.percent(b.y, 1)}</td></tr>`)).join('')}</tbody></table></div></details>`;
    Charts.calibration($('calibration'), record.calibration, record.axis_max);
  }

  async function start() {
    try {
      const [model, rateFile, history] = await Promise.all([fetchJson('data/model.json'), fetchJson('data/priors.json'), fetchJson('data/record.json').catch(() => null)]);
      priors = rateFile;
      record = history;
      engine = ForecastEngine.create(model, priors);
    } catch (error) {
      $('stage').innerHTML = '<p class="failed">The forecast model did not load. Reload the page to try again.</p>';
      throw error;
    }
    directory = { players: priors.players, officials: Object.fromEntries(Object.entries(priors.officials).map(([id, r]) => [id, r.name])) };
    Court.mount($('court'), openPlayer);
    // The small readout follows the visitor through the controls and the charts, and leaves before the track record.
    const inView = {}, watch = new IntersectionObserver(entries => {
      for (const entry of entries) inView[entry.target.id] = entry.isIntersecting;
      $('mini').hidden = inView.court || inView.record || $('court').getBoundingClientRect().top > 0;
    });
    for (const id of ['court', 'record']) watch.observe($(id));
    wireModes();
    wireControls();
    drawRecord();
    if (!openLink()) buildFrom(M.PRESETS[1]);
    window.addEventListener('hashchange', openLink);
    document.body.dataset.ready = 'yes';
  }
  start();
})();
