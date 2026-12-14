/* Foul-probability explorer. Every external string enters the page through textContent only. */
(function () {
  'use strict';
  const SCHEMA = 'foul-predictor-explorer-v2', GAME_SCHEMA = 'foul-predictor-game-v1';
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const SEASON = /^\d{4}-\d{2}$/, GAME_ID = /^\d{10}$/, SHA256 = /^[0-9a-f]{64}$/, DATE = /^\d{4}-\d{2}-\d{2}$/;
  const SAMPLE_SEASON = 'Sample';
  /* Mirror of research/foul_predictors_2026_12_11/stage6/bar_contract.json (a node test keeps them equal). */
  const CONTRACT = {
    decisions: ['useful', 'real_but_below_bar', 'unsupported', 'inconclusive'],
    withheld_state: 'withheld',
    prospective_states: ['prospectively_confirmed', 'statistical_only', 'not_confirmed', 'withheld'],
    test_seasons: ['2024-25', '2025-26'],
    prospective_season: '2026-27',
    threshold_mcfadden: 0.02,
    bar_row_fields: ['season', 'mcfadden', 'delta_logloss', 'delta_logloss_ci95', 'withheld'],
    withheld_row_excludes: ['delta_logloss', 'delta_logloss_ci95'],
    main_groups: ['game_clock_score', 'endgame_pressure', 'team_fouls_bonus', 'possession_start', 'lineup_player_rates', 'lineup_profiles', 'player_foul_trouble', 'game_flow', 'referee_crew', 'team_prior_rates', 'schedule_setting'],
    coverage_notes: {
      '2025-26': 'Playoffs incomplete: 60 of the 85 games are archived. The archive is cut by date at 2026-05-09, not by outcome: round 1 is complete, round 2 is partial (CLE–DET missing 4 games, MIN–SAS 3, LAL–OKC 1, NYK–PHI 1), and the conference finals (OKC–SAS, CLE–NYK) and the Finals (NYK–SAS) are missing entirely (25 games, 2026-05-10 to 2026-06-13). 31 of the 60 archived games pass the quality filter. The owner accepted this gap on 2026-12-11.'
    }
  };
  const BAR_STATUSES = ['retrospective-held-out-evaluation', 'prospective-evaluation'];
  const KEYS = {
    payload: ['schema_version', 'data_kind', 'study', 'seasons', 'coverage_notes', 'bar', 'models', 'importance', 'calibration', 'games', 'lock', 'input_files', 'generator', 'exporter'],
    study: ['spec_id', 'spec_sha256', 'freeze_tag', 'status'],
    bar: ['threshold_mcfadden', 'seasons', 'decision'],
    model: ['name', 'season', 'skill', 'auc', 'pr_auc', 'brier_skill', 'rows'],
    importance: ['group', 'season', 'delta', 'lo95', 'hi95', 'lo995', 'hi995'],
    calibration: ['season', 'bin', 'mean_pred', 'observed', 'n'],
    game: ['game_id', 'season', 'date', 'home', 'away', 'possessions']
  };
  const STATUSES = {synthetic: ['development-sample'], study: ['development-seasons', 'retrospective-held-out-evaluation', 'prospective-evaluation']};
  const STATUS_TEXT = {
    'development-sample': 'Development sample — not results',
    'development-seasons': 'Development seasons only',
    'retrospective-held-out-evaluation': 'Retrospective held-out evaluation',
    'prospective-evaluation': 'Prospective evaluation'
  };
  const DECISIONS = {
    useful: ['Useful', 'Both conditions hold in both test seasons (2024-25 and 2025-26).'],
    real_but_below_bar: ['Real but below the bar', 'The model beats the reference in both test seasons, but McFadden skill is below 0.02 in at least one.'],
    unsupported: ['Unsupported', 'The statistical condition fails in both test seasons.'],
    inconclusive: ['Inconclusive', 'Any other combination: the statistical condition holds in one test season and fails in the other.'],
    prospectively_confirmed: ['Prospectively confirmed', 'Both conditions hold in the prospective season.'],
    statistical_only: ['Statistical condition only', 'The model beats the reference in the prospective season, but McFadden skill is below 0.02.'],
    not_confirmed: ['Not confirmed', 'The statistical condition fails in the prospective season.'],
    withheld: ['Withheld', 'A season’s comparison with the reference is withheld (a row-set difference or reference nonconvergence). Withheld is not one of the four decision categories; the other season’s conditions are still reported.']
  };
  const CHART = {width: 760, height: 260, left: 48, right: 14, top: 16, bottom: 34};
  const FOREST = {width: 560, left: 170, right: 20, top: 24, row: 26};
  const RELIABILITY = {size: 260, pad: 40};

  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const missing = value => value === null || value === undefined;
  const round = value => Math.round(value * 100) / 100;
  function number(value, digits = 0) {
    return finite(value) ? value.toLocaleString('en-US', {minimumFractionDigits: digits, maximumFractionDigits: digits}) : 'Not available';
  }
  function percent(value, digits = 1) { return finite(value) ? `${number(value * 100, digits)}%` : 'Not available'; }
  function signed(value, digits = 4) {
    if (!finite(value)) return 'Not available';
    const text = number(Math.abs(value), digits);
    return `${value > 0 ? '+' : value < 0 && Number(text) !== 0 ? '−' : ''}${text}`;
  }
  function interval(lo, hi, digits = 4) { return finite(lo) && finite(hi) ? `${signed(lo, digits)} to ${signed(hi, digits)}` : 'Not available'; }
  function clockText(seconds) {
    if (!finite(seconds) || seconds < 0) return 'Not available';
    const whole = Math.floor(seconds);
    return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
  }
  function periodLabel(period) {
    if (!Number.isInteger(period) || period < 1) return 'Not available';
    return period <= 4 ? `Q${period}` : `OT${period - 4}`;
  }
  function outcomeText(foul) { return foul === 1 ? 'Foul recorded' : foul === 0 ? 'No foul recorded' : 'Outcome not available'; }
  function yesNo(value) { return value === true ? 'Yes' : value === false ? 'No' : 'Not available'; }
  function label(key) { return String(key).replaceAll('_', ' '); }
  /* show.clock / show.outcome false: the game carries no period and clock, or no recorded outcome, on any possession. */
  function readout(row, show = {}) {
    const parts = [`Possession ${row.possession_number}`];
    if (show.clock !== false) parts.push(`${periodLabel(row.period)} ${clockText(row.clock)}`);
    parts.push(`Model ${percent(row.p_model)}`, `Reference ${percent(row.p_reference)}`);
    if (show.outcome !== false) parts.push(outcomeText(row.foul));
    return parts.join(' · ');
  }

  /* ---- validation: unknown schemas and impossible values throw ---- */
  function fail(detail) {
    throw new Error(`Unsupported or invalid predictor data (${detail}). Regenerate it with scripts/export_predictor_site.py.`);
  }
  function checkObject(value, where) { if (!value || typeof value !== 'object' || Array.isArray(value)) fail(where); return value; }
  function checkArray(value, where) { if (!Array.isArray(value)) fail(where); return value; }
  function checkText(value, where) { if (typeof value !== 'string' || !value.trim()) fail(where); }
  function checkNumber(value, where, min = -Infinity, max = Infinity) {
    if (!missing(value) && (!finite(value) || value < min || value > max)) fail(where);
  }
  function checkCount(value, where, required = false) {
    if (missing(value) ? required : !Number.isInteger(value) || value < 0) fail(where);
  }
  function checkInterval(lo, hi, where, min = -Infinity) {
    checkNumber(lo, where, min); checkNumber(hi, where, min);
    if (missing(lo) !== missing(hi) || (!missing(lo) && lo > hi)) fail(where);
  }
  function checkSeason(value, seasons, where) { if (typeof value !== 'string' || !seasons.includes(value)) fail(where); }

  function checkKeys(value, allowed, where) {
    const extra = Object.keys(value).filter(key => !allowed.includes(key));
    if (extra.length) fail(`${where}: unknown keys ${extra.join(', ')}`);
  }
  function barSeasons(status, contract = CONTRACT) { return status === 'prospective-evaluation' ? [contract.prospective_season] : contract.test_seasons; }
  function withheldReason(row) { return row && typeof row.withheld === 'string' && row.withheld.trim() ? row.withheld : null; }
  /* foul_spec.decision_category / prospective_state: any withheld season makes the result 'withheld' (not a category). */
  function barDecision(bar, status = 'retrospective-held-out-evaluation', contract = CONTRACT) {
    const rows = bar && bar.seasons, expected = barSeasons(status, contract);
    if (!BAR_STATUSES.includes(status) || !Array.isArray(rows) || !finite(bar.threshold_mcfadden)) return null;
    if (rows.length !== expected.length || rows.some((row, i) => !row || row.season !== expected[i])) return null;
    if (rows.some(withheldReason)) return contract.withheld_state;
    if (rows.some(row => !finite(row.mcfadden) || !Array.isArray(row.delta_logloss_ci95) || !finite(row.delta_logloss_ci95[0]) || !finite(row.delta_logloss_ci95[1]))) return null;
    const statistical = rows.map(row => row.delta_logloss_ci95[1] < 0), practical = rows.map(row => row.mcfadden >= bar.threshold_mcfadden);
    if (status === 'prospective-evaluation') return statistical[0] ? (practical[0] ? 'prospectively_confirmed' : 'statistical_only') : 'not_confirmed';
    if (statistical.every(Boolean)) return practical.every(Boolean) ? 'useful' : 'real_but_below_bar';
    if (statistical.every(holds => !holds)) return 'unsupported';
    return 'inconclusive';
  }
  function validateBar(bar, seasons, status) {
    checkObject(bar, 'bar'); checkKeys(bar, KEYS.bar, 'bar');
    if (!BAR_STATUSES.includes(status)) fail('bar: only a retrospective held-out or prospective evaluation carries a bar decision');
    if (bar.threshold_mcfadden !== CONTRACT.threshold_mcfadden) fail('bar.threshold_mcfadden');
    const rows = checkArray(bar.seasons, 'bar.seasons'), expected = barSeasons(status);
    if (rows.length !== expected.length || rows.some((row, i) => !row || row.season !== expected[i])) fail(`bar.seasons must be exactly ${expected.join(', ')}, in order`);
    rows.forEach((row, i) => {
      const at = `bar.seasons[${i}]`; checkObject(row, at); checkKeys(row, CONTRACT.bar_row_fields, at); checkSeason(row.season, seasons, `${at}.season`);
      if (!missing(row.withheld)) {
        checkText(row.withheld, `${at}.withheld: a withheld comparison needs its reason`);
        const given = CONTRACT.withheld_row_excludes.filter(key => !missing(row[key]));
        if (given.length) fail(`${at}: a withheld comparison carries no comparison numbers (${given.join(', ')})`);
      }
      checkNumber(row.mcfadden, `${at}.mcfadden`, -Infinity, 1); checkNumber(row.delta_logloss, `${at}.delta_logloss`);
      const ci = row.delta_logloss_ci95;
      if (!missing(ci)) { if (!Array.isArray(ci) || ci.length !== 2) fail(`${at}.delta_logloss_ci95`); checkInterval(ci[0], ci[1], `${at}.delta_logloss_ci95`); }
    });
    const allowed = status === 'prospective-evaluation' ? CONTRACT.prospective_states : [...CONTRACT.decisions, CONTRACT.withheld_state];
    if (!missing(bar.decision) && !allowed.includes(bar.decision)) fail('bar.decision');
    if (!missing(bar.decision) && bar.decision !== barDecision(bar, status)) fail('bar.decision does not follow from the per-season values');
    return bar;
  }
  function coverageFor(seasons) { return seasons.filter(s => Object.hasOwn(CONTRACT.coverage_notes, s)).map(s => [s, CONTRACT.coverage_notes[s]]); }
  function validate(data) {
    checkObject(data, 'payload');
    if (data.schema_version !== SCHEMA) fail('schema_version');
    checkKeys(data, KEYS.payload, 'payload');
    if (!Object.hasOwn(STATUSES, data.data_kind)) fail('data_kind');
    const synthetic = data.data_kind === 'synthetic';
    const study = checkObject(data.study, 'study'); checkKeys(study, KEYS.study, 'study');
    checkText(study.spec_id, 'study.spec_id');
    if (!STATUSES[data.data_kind].includes(study.status)) fail('study.status');
    if (missing(study.spec_sha256) ? !synthetic : typeof study.spec_sha256 !== 'string' || !SHA256.test(study.spec_sha256)) fail('study.spec_sha256');
    if (!missing(study.freeze_tag)) checkText(study.freeze_tag, 'study.freeze_tag');
    if (synthetic) { const g = checkObject(data.generator, 'generator'); checkText(g.name, 'generator.name'); if (!Number.isInteger(g.seed) && g.source !== 'results-bundle') fail('generator.seed'); }
    const seasons = checkArray(data.seasons, 'seasons');
    if (!seasons.length || new Set(seasons).size !== seasons.length) fail('seasons');
    if (synthetic ? seasons.length !== 1 || seasons[0] !== SAMPLE_SEASON : seasons.some(s => typeof s !== 'string' || !SEASON.test(s))) fail(synthetic ? `seasons: a synthetic sample is labelled '${SAMPLE_SEASON}', never with a real season` : 'seasons');
    const lock = checkObject(data.lock, 'lock');
    const methods = synthetic ? ['synthetic'] : ['foul_lock', 'allowlist'];
    if (!methods.includes(lock.method) || !Array.isArray(lock.seasons) || [...lock.seasons].sort().join() !== [...seasons].sort().join()) fail('lock');
    const notes = missing(data.coverage_notes) ? {} : checkObject(data.coverage_notes, 'coverage_notes'), required = coverageFor(seasons);
    checkKeys(notes, required.map(([s]) => s), 'coverage_notes');
    for (const [season, note] of required) if (notes[season] !== note) fail(`coverage_notes.${season}: the declared ${season} coverage note is required`);
    if (!missing(data.bar)) {
      if (synthetic) fail('bar: a synthetic sample never carries a bar decision');
      validateBar(data.bar, seasons, study.status);
    }
    checkArray(data.models, 'models').forEach((m, i) => {
      const at = `models[${i}]`; checkObject(m, at); checkKeys(m, KEYS.model, at); checkText(m.name, `${at}.name`); checkSeason(m.season, seasons, `${at}.season`);
      checkNumber(m.skill, `${at}.skill`, -Infinity, 1); checkNumber(m.auc, `${at}.auc`, 0, 1);
      checkNumber(m.pr_auc, `${at}.pr_auc`, 0, 1); checkNumber(m.brier_skill, `${at}.brier_skill`, -Infinity, 1); checkCount(m.rows, `${at}.rows`);
    });
    checkArray(data.importance, 'importance').forEach((r, i) => {
      const at = `importance[${i}]`; checkObject(r, at); checkKeys(r, KEYS.importance, at); checkSeason(r.season, seasons, `${at}.season`);
      if (!CONTRACT.main_groups.includes(r.group)) fail(`${at}.group: not one of the eleven main feature groups`);
      checkNumber(r.delta, `${at}.delta`); checkInterval(r.lo95, r.hi95, `${at}.95`); checkInterval(r.lo995, r.hi995, `${at}.99.5`);
      if (finite(r.lo95) && finite(r.lo995) && (r.lo995 > r.lo95 || r.hi995 < r.hi95)) fail(`${at}: the 99.5% interval must contain the 95% interval`);
    });
    checkArray(data.calibration, 'calibration').forEach((r, i) => {
      const at = `calibration[${i}]`; checkObject(r, at); checkKeys(r, KEYS.calibration, at); checkSeason(r.season, seasons, `${at}.season`); checkCount(r.bin, `${at}.bin`, true);
      checkNumber(r.mean_pred, `${at}.mean_pred`, 0, 1); checkNumber(r.observed, `${at}.observed`, 0, 1); checkCount(r.n, `${at}.n`, true);
    });
    const ids = new Set();
    checkArray(data.games, 'games').forEach((g, i) => {
      const at = `games[${i}]`; checkObject(g, at); checkKeys(g, KEYS.game, at);
      if (typeof g.game_id !== 'string' || !GAME_ID.test(g.game_id) || ids.has(g.game_id)) fail(`${at}.game_id`); ids.add(g.game_id);
      checkSeason(g.season, seasons, `${at}.season`);
      if (synthetic && !missing(g.date)) fail(`${at}.date: synthetic games carry no date`);
      if (!missing(g.date) && (typeof g.date !== 'string' || !DATE.test(g.date))) fail(`${at}.date`);
      checkText(g.home, `${at}.home`); checkText(g.away, `${at}.away`); checkCount(g.possessions, `${at}.possessions`);
    });
    checkArray(data.input_files, 'input_files').forEach((f, i) => {
      const at = `input_files[${i}]`; checkObject(f, at); checkText(f.path, `${at}.path`); checkText(f.role, `${at}.role`);
      if (typeof f.sha256 !== 'string' || !SHA256.test(f.sha256)) fail(`${at}.sha256`); checkCount(f.bytes, `${at}.bytes`, true);
    });
    if (!synthetic && !data.input_files.length) fail('input_files: study data must name its hashed inputs');
    return data;
  }
  function validateGame(timeline, game) {
    checkObject(timeline, 'game file');
    if (timeline.schema_version !== GAME_SCHEMA) fail('game schema_version');
    if (!game || timeline.game_id !== game.game_id || timeline.season !== game.season) fail('game identity');
    const rows = checkArray(timeline.possessions, 'possessions');
    if (!rows.length) fail('possessions');
    // Runner predictions carry no period: a game's periods are all integers (never decreasing) or all missing.
    const noPeriods = rows.every(p => p && missing(p.period));
    let previous = 0, period = 1;
    rows.forEach((p, i) => {
      const at = `possessions[${i}]`; checkObject(p, at);
      if (!Number.isInteger(p.possession_number) || p.possession_number <= previous) fail(`${at}.possession_number`);
      if (!noPeriods && (!Number.isInteger(p.period) || p.period < period)) fail(`${at}.period`);
      previous = p.possession_number; if (!noPeriods) period = p.period;
      checkNumber(p.clock, `${at}.clock`, 0, 720);
      checkNumber(p.p_model, `${at}.p_model`, 0, 1); checkNumber(p.p_reference, `${at}.p_reference`, 0, 1);
      if (!missing(p.foul) && p.foul !== 0 && p.foul !== 1) fail(`${at}.foul`);
    });
    return timeline;
  }

  /* ---- geometry: pure functions, tested in node ---- */
  function niceMax(values) {
    const top = Math.max(0, ...values.filter(finite));
    return [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1].find(step => step >= top) ?? 1;
  }
  /* About five round tick values from `low` to `high` (possession numbers, or a forest plot's log-loss axis). */
  function niceTicks(low, high, count = 4, integer = false) {
    if (!(high > low)) return [low];
    const raw = (high - low) / count, magnitude = 10 ** Math.floor(Math.log10(raw));
    let step = [1, 2, 5, 10].map(m => m * magnitude).find(s => s >= raw);
    if (integer) step = Math.max(1, Math.round(step));
    const out = [];
    for (let i = Math.ceil(low / step); i * step <= high + step * 1e-9; i += 1) out.push(Number((i * step).toPrecision(12)));
    return out;
  }
  function chartGeometry(possessions, size = CHART) {
    if (!Array.isArray(possessions) || !possessions.length) return null;
    const plotWidth = size.width - size.left - size.right, plotHeight = size.height - size.top - size.bottom;
    const first = possessions[0].possession_number, last = possessions[possessions.length - 1].possession_number;
    const x = n => last === first ? size.left + plotWidth / 2 : size.left + (n - first) * plotWidth / (last - first);
    const yMax = niceMax(possessions.flatMap(p => [p.p_model, p.p_reference]));
    const y = p => size.top + plotHeight - p / yMax * plotHeight;
    const path = key => {
      const parts = []; let open = false;
      for (const p of possessions) {
        if (finite(p[key])) { parts.push(`${open ? 'L' : 'M'}${round(x(p.possession_number))} ${round(y(p[key]))}`); open = true; } else open = false;
      }
      return parts.join(' ');
    };
    const periods = [];   // none when the game carries no periods (runner predictions): no "Not available" label
    if (possessions.some(p => !missing(p.period))) possessions.forEach((p, i) => {
      if (i === 0 || p.period !== possessions[i - 1].period) periods.push({period: p.period, label: periodLabel(p.period), x: i === 0 ? size.left : round((x(possessions[i - 1].possession_number) + x(p.possession_number)) / 2)});
    });
    return {
      xs: possessions.map(p => round(x(p.possession_number))),
      model: path('p_model'), reference: path('p_reference'),
      fouls: possessions.filter(p => p.foul === 1).map(p => ({possession_number: p.possession_number, x: round(x(p.possession_number)), y: finite(p.p_model) ? round(y(p.p_model)) : null})),
      periods, yMax, ticks: [0, yMax / 2, yMax].map(value => ({value, y: round(y(value))})),
      xTicks: niceTicks(first, last, 4, true).map(value => ({value, x: round(x(value))})), width: size.width, height: size.height,
      left: size.left, right: size.width - size.right, top: size.top, bottom: size.top + plotHeight
    };
  }
  function nearestIndex(xs, x) {
    let best = -1, distance = Infinity;
    xs.forEach((value, i) => { const d = Math.abs(value - x); if (d < distance) { best = i; distance = d; } });
    return best;
  }
  function forestGeometry(rows, size = FOREST) {
    const values = rows.flatMap(r => [r.delta, r.lo95, r.hi95, r.lo995, r.hi995]).filter(finite);
    let min = Math.min(0, ...values), max = Math.max(0, ...values);
    if (max === min) { min -= 1e-3; max += 1e-3; }
    const pad = (max - min) * 0.05; min -= pad; max += pad;
    const x = v => finite(v) ? round(size.left + (v - min) * (size.width - size.left - size.right) / (max - min)) : null;
    return {
      zero: x(0), min, max, height: size.top + rows.length * size.row + 8, width: size.width, left: size.left,
      ticks: niceTicks(min, max, 3).map(value => ({value, x: x(value)})),
      rows: rows.map((r, i) => ({group: r.group, y: size.top + i * size.row + size.row / 2, delta: x(r.delta), lo95: x(r.lo95), hi95: x(r.hi95), lo995: x(r.lo995), hi995: x(r.hi995)}))
    };
  }
  function calibrationGeometry(rows, size = RELIABILITY) {
    const top = niceMax(rows.flatMap(r => [r.mean_pred, r.observed]));
    const span = size.size - 2 * size.pad;
    const x = v => round(size.pad + v / top * span), y = v => round(size.size - size.pad - v / top * span);
    return {
      top, diagonal: {x1: x(0), y1: y(0), x2: x(top), y2: y(top)},
      points: rows.filter(r => finite(r.mean_pred) && finite(r.observed)).map(r => ({bin: r.bin, x: x(r.mean_pred), y: y(r.observed)}))
    };
  }

  /* ---- DOM (textContent only) ---- */
  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = String(text);
    if (className) node.className = className;
    return node;
  }
  function svg(tag, attributes = {}, text) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, String(value));
    if (text !== undefined) node.textContent = String(text);
    return node;
  }
  function target(id) { return document.getElementById(id); }
  /* The drawing width in CSS pixels, so SVG text keeps its size on narrow screens (the default when unmeasured). */
  function fitWidth(node, max, min) {
    const width = node && typeof node.getBoundingClientRect === 'function' ? node.getBoundingClientRect().width : 0;
    return finite(width) && width > 0 ? Math.round(Math.max(min, Math.min(max, width))) : max;
  }
  function appendStat(dl, name, value) { const row = element('div'); row.append(element('dt', name), element('dd', value)); dl.append(row); }
  function table(caption, headers, rows) {
    const wrap = element('div', undefined, 'table-wrap'), t = element('table'), head = element('thead'), tr = element('tr'), body = element('tbody');
    t.append(element('caption', caption));
    for (const h of headers) { const th = element('th', h); th.scope = 'col'; tr.append(th); }
    head.append(tr);
    for (const cells of rows) {
      const row = element('tr'), th = element('th', cells[0]); th.scope = 'row'; row.append(th);
      for (const cell of cells.slice(1)) row.append(element('td', cell));
      body.append(row);
    }
    t.append(head, body); wrap.append(t); return wrap;
  }
  function bySeason(rows, season) { return rows.filter(r => r.season === season); }

  const state = {data: null, games: [], chart: null, current: null, request: 0, cache: new Map(), notice: '', resize: null};

  function renderStatus(data) {
    const status = target('load-status'), study = data.study;
    status.className = data.data_kind === 'synthetic' ? 'status' : 'status study';
    const lines = [element('strong', STATUS_TEXT[study.status])];
    if (data.data_kind === 'synthetic') {
      lines.push(element('p', data.generator.source === 'results-bundle'
        ? `Every number and curve on this page comes from a ${data.generator.name}: synthetic tables, not NBA data. No NBA outcome was read. Use it to check the page, not to learn about fouls.`
        : `Every number and curve on this page comes from the seeded generator ${data.generator.name} (seed ${data.generator.seed}). No NBA outcome was read. Use it to check the page, not to learn about fouls.`));
    } else {
      lines.push(element('p', `Specification ${study.spec_id}, sha256 ${study.spec_sha256}. Freeze tag: ${study.freeze_tag || 'not recorded'}.`));
    }
    status.replaceChildren(...lines);
    target('study-meta').replaceChildren();
    const meta = target('study-meta');
    appendStat(meta, 'Specification', study.spec_id); appendStat(meta, 'Status', STATUS_TEXT[study.status]);
    appendStat(meta, 'Seasons in this export', data.seasons.join(', '));
    appendStat(meta, 'Games with timelines', number(data.games.length));
  }
  function renderBar(data) {
    const box = target('bar-content'); box.replaceChildren();
    const bar = data.bar;
    if (missing(bar)) {
      box.append(element('p', data.data_kind === 'synthetic'
        ? 'A synthetic sample never carries a bar decision. The bar is applied once, to the frozen model’s held-out test-season predictions.'
        : 'No bar result is included in this export. The bar is applied once, to the frozen model’s held-out test-season predictions.', 'empty'));
      return;
    }
    const decision = DECISIONS[bar.decision];
    const head = element('div', undefined, bar.decision === CONTRACT.withheld_state ? 'decision withheld' : 'decision');
    head.append(element('strong', decision ? `Decision: ${decision[0]}` : 'Decision: not available'), element('p', decision ? decision[1] : 'Every per-season value is needed before the decision rule can be applied.'));
    for (const r of bar.seasons) {
      const reason = withheldReason(r);
      if (reason) { const p = element('p', undefined, 'withheld-reason'); p.append(element('strong', `${r.season} comparison withheld. `), element('span', reason)); head.append(p); }
    }
    box.append(head);
    const threshold = bar.threshold_mcfadden, prospective = data.study.status === 'prospective-evaluation';
    box.append(table(`${prospective ? 'Prospective season' : 'Per test season'}. Pass needs McFadden skill ≥ ${number(threshold, 2)} and a 95% whole-game bootstrap interval of the log-loss difference entirely below 0. A withheld comparison shows “Withheld”, never a number.`,
      ['Season', 'McFadden skill', `Skill ≥ ${number(threshold, 2)}`, 'Δ log loss (model − reference)', '95% interval', 'Interval below 0'],
      bar.seasons.map(r => {
        if (withheldReason(r)) return [r.season, number(r.mcfadden, 4), 'Withheld', 'Withheld', 'Withheld', 'Withheld'];
        const ci = r.delta_logloss_ci95, hasInterval = Array.isArray(ci) && finite(ci[1]);
        return [r.season, number(r.mcfadden, 4), yesNo(finite(r.mcfadden) ? r.mcfadden >= threshold : null), signed(r.delta_logloss, 5), hasInterval ? interval(ci[0], ci[1], 5) : 'Not available', yesNo(hasInterval ? ci[1] < 0 : null)];
      })));
  }
  function renderCoverage(data) {
    const notes = coverageFor(data.seasons);
    for (const id of ['bar-coverage', 'models-coverage', 'games-coverage']) {
      const box = target(id); box.replaceChildren(); box.hidden = !notes.length;
      for (const [season, note] of notes) { const p = element('p'); p.append(element('strong', `${season} coverage. `), element('span', note)); box.append(p); }
    }
  }
  function renderModels(data) {
    const body = target('model-rows'); body.replaceChildren();
    if (!data.models.length) { const tr = element('tr'), td = element('td', 'No model metrics in this export.'); td.colSpan = 6; tr.append(td); body.append(tr); return; }
    for (const m of data.models) {
      const tr = element('tr'), th = element('th', m.name); th.scope = 'row'; tr.append(th);
      for (const text of [m.season, number(m.skill, 4), number(m.auc, 3), number(m.pr_auc, 3), number(m.brier_skill, 4)]) tr.append(element('td', text));
      body.append(tr);
    }
  }
  function drawForest(rows, season, size = FOREST) {
    const g = forestGeometry(rows, size), chart = svg('svg', {viewBox: `0 0 ${size.width} ${g.height}`, role: 'img', class: 'forest'});
    chart.append(svg('title', {}, `Log-loss increase when each feature group is dropped, ${season}, with 95% and 99.5% intervals`));
    const step = g.ticks.length > 1 ? g.ticks[1].value - g.ticks[0].value : 1, digits = Math.max(0, -Math.floor(Math.log10(step)));
    for (const t of g.ticks) {
      chart.append(svg('line', {x1: t.x, x2: t.x, y1: size.top - 10, y2: g.height - 4, class: t.value === 0 ? 'zero' : 'grid'}));
      chart.append(svg('text', {x: t.x, y: 12, 'text-anchor': 'middle'}, t.value === 0 ? '0' : signed(t.value, digits)));
    }
    for (const r of g.rows) {
      chart.append(svg('text', {x: size.left - 10, y: r.y + 4, 'text-anchor': 'end'}, label(r.group)));
      if (r.lo995 !== null) chart.append(svg('line', {x1: r.lo995, x2: r.hi995, y1: r.y, y2: r.y, class: 'whisker-wide'}));
      if (r.lo95 !== null) chart.append(svg('line', {x1: r.lo95, x2: r.hi95, y1: r.y, y2: r.y, class: 'whisker'}));
      if (r.delta !== null) chart.append(svg('circle', {cx: r.delta, cy: r.y, r: 4.5, class: 'estimate'}));
    }
    return chart;
  }
  function renderImportance(data) {
    const box = target('importance-content'); box.replaceChildren();
    if (!data.importance.length) { box.append(element('p', 'No feature-group importance in this export.', 'empty')); return; }
    const width = fitWidth(box, FOREST.width, 340), size = {...FOREST, width, left: Math.min(FOREST.left, Math.round(width * 0.42))};
    for (const season of data.seasons) {
      const rows = bySeason(data.importance, season).slice().sort((a, b) => (finite(b.delta) ? b.delta : -Infinity) - (finite(a.delta) ? a.delta : -Infinity));
      if (!rows.length) continue;
      const block = element('div', undefined, 'season-block');
      block.append(element('h3', season), drawForest(rows, season, size),
        element('p', 'Dot: estimate. Thick line: 95% interval. Thin line: 99.5% interval. Right of 0: the group carried information.', 'forest-key'), table(`Drop-group refit, ${season}: increase in mean log loss when the group is removed (positive means the group carried information)`,
        ['Feature group', 'Δ log loss (dropped − full)', '95% interval', '99.5% interval'],
        rows.map(r => [label(r.group), signed(r.delta, 5), interval(r.lo95, r.hi95, 5), interval(r.lo995, r.hi995, 5)])));
      box.append(block);
    }
  }
  function drawReliability(rows, season) {
    const g = calibrationGeometry(rows), s = RELIABILITY.size, chart = svg('svg', {viewBox: `0 0 ${s} ${s}`, role: 'img', class: 'reliability'});
    chart.append(svg('title', {}, `Observed foul rate against mean predicted probability, by bin, ${season}`));
    chart.append(svg('path', {d: `M${RELIABILITY.pad} ${RELIABILITY.pad}V${s - RELIABILITY.pad}H${s - RELIABILITY.pad}`, class: 'axis'}));
    chart.append(svg('line', {...g.diagonal, class: 'diagonal'}));
    chart.append(svg('text', {x: RELIABILITY.pad, y: s - 14, 'text-anchor': 'middle'}, '0'), svg('text', {x: s - RELIABILITY.pad, y: s - 14, 'text-anchor': 'middle'}, percent(g.top, 0)));
    chart.append(svg('text', {x: RELIABILITY.pad - 6, y: RELIABILITY.pad + 4, 'text-anchor': 'end'}, percent(g.top, 0)));
    chart.append(svg('text', {x: s / 2, y: s - 2, 'text-anchor': 'middle'}, 'Mean predicted'), svg('text', {x: 4, y: 14}, 'Observed'));
    for (const p of g.points) chart.append(svg('circle', {cx: p.x, cy: p.y, r: 4.5, class: 'estimate'}));
    return chart;
  }
  function renderCalibration(data) {
    const box = target('calibration-content'); box.replaceChildren();
    if (!data.calibration.length) { box.append(element('p', 'No reliability table in this export.', 'empty')); return; }
    for (const season of data.seasons) {
      const rows = bySeason(data.calibration, season).slice().sort((a, b) => a.bin - b.bin);
      if (!rows.length) continue;
      const block = element('div', undefined, 'season-block reliability-block');
      block.append(element('h3', season), drawReliability(rows, season), table(`Reliability, ${season}: equal-count bins of the main model’s probability`,
        ['Bin', 'Mean predicted', 'Observed rate', 'Possessions'], rows.map(r => [number(r.bin), percent(r.mean_pred), percent(r.observed), number(r.n)])));
      box.append(block);
    }
  }
  function renderProvenance(data) {
    const box = target('provenance-content'); box.replaceChildren();
    const sections = {'Study': data.study, 'Outcome-lock check at export': data.lock, 'Input byte hashes': data.input_files};
    if (data.generator) sections['Synthetic generator'] = data.generator;
    if (data.exporter) sections['Exporter'] = data.exporter;
    for (const [name, value] of Object.entries(sections)) { const d = element('details'); d.append(element('summary', name), element('pre', JSON.stringify(value, null, 2))); box.append(d); }
  }

  function gameLabel(game) { return `${game.date || (game.season === SAMPLE_SEASON ? 'Synthetic, no date' : 'Date not available')} · ${game.away} at ${game.home} · ${game.game_id}`; }
  function fillGames(preferred) {
    const season = target('season-select').value, select = target('game-select');
    state.games = state.data.games.filter(g => !season || g.season === season);
    select.replaceChildren(...state.games.map(g => { const o = element('option', gameLabel(g)); o.value = g.game_id; return o; }));
    const game = state.games.includes(preferred) ? preferred : state.games[0];
    if (game) { select.value = game.game_id; loadGame(game); }
  }
  // `#game=<game_id>` selects a game on load and whenever the hash changes; other hashes (section links) are ignored.
  function linkedGame() {
    const hash = typeof location !== 'undefined' ? location.hash || '' : '';
    if (!hash.startsWith('#game=')) return null;
    const id = hash.slice('#game='.length);
    return {id, game: state.data.games.find(g => g.game_id === id) || null};
  }
  function followLink(link, reveal = false) {
    state.notice = link && !link.game ? `The link asks for game ${link.id}, which is not in this export. Showing the first listed game instead.` : '';
    if (link && !state.games.includes(link.game)) target('season-select').value = '';
    fillGames(link && link.game);
    if (reveal && link) revealGames();
  }
  // A followed #game= link brings the game explorer into view (the hash names no element, so the browser does not).
  function revealGames() {
    const section = target('games');
    if (!section || typeof section.scrollIntoView !== 'function') return;
    const reduce = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
    section.scrollIntoView({behavior: reduce ? 'auto' : 'smooth', block: 'start'});
  }
  function rememberGame(game) {
    if (typeof history !== 'undefined' && history && typeof history.replaceState === 'function') history.replaceState(null, '', `#game=${game.game_id}`);
  }
  function renderGames(data) {
    const seasonSelect = target('season-select'), gameSelect = target('game-select');
    if (!data.games.length) { target('game-status').textContent = 'No game timelines are included in this export.'; target('game-controls').hidden = true; return; }
    const all = element('option', 'All seasons'); all.value = '';
    seasonSelect.replaceChildren(all, ...data.seasons.map(s => { const o = element('option', s); o.value = s; return o; }));
    seasonSelect.addEventListener('change', () => { state.notice = ''; fillGames(); });
    gameSelect.addEventListener('change', () => { const g = state.games.find(game => game.game_id === gameSelect.value); if (g) { state.notice = ''; rememberGame(g); loadGame(g); } });
    const chart = target('game-chart');
    chart.addEventListener('pointermove', event => {
      if (!state.chart || typeof chart.getBoundingClientRect !== 'function') return;
      const box = chart.getBoundingClientRect(); if (!box.width) return;
      showPossession(nearestIndex(state.chart.geometry.xs, (event.clientX - box.left) * state.chart.geometry.width / box.width));
    });
    chart.addEventListener('keydown', event => {
      if (!state.chart) return;
      const last = state.chart.rows.length - 1, now = state.chart.index ?? -1;
      const next = {ArrowRight: now + 1, ArrowLeft: now - 1, Home: 0, End: last}[event.key];
      if (next === undefined) return;
      event.preventDefault(); showPossession(Math.max(0, Math.min(last, next)));
    });
    seasonSelect.value = '';
    followLink(linkedGame(), true);
    if (typeof addEventListener === 'function') {
      addEventListener('hashchange', () => { const link = linkedGame(); if (link) followLink(link, true); });
      // Redraw at the new width, so chart text keeps its size.
      addEventListener('resize', () => {
        clearTimeout(state.resize);
        state.resize = setTimeout(() => { renderImportance(state.data); if (state.current) renderGame(state.current.game, state.current.timeline); }, 150);
      });
    }
  }
  function loadGame(game) {
    const request = ++state.request, status = target('game-status');
    status.className = 'game-status'; status.textContent = `Loading ${gameLabel(game)}…`;
    const cached = state.cache.get(game.game_id);
    const pending = cached ? Promise.resolve(cached) : fetch(`data/games/${game.game_id}.json`).then(response => {
      if (!response.ok) throw new Error(`Game request failed (${response.status}).`);
      return response.json();
    }).then(timeline => { validateGame(timeline, game); state.cache.set(game.game_id, timeline); return timeline; });
    return pending.then(timeline => { if (request === state.request) renderGame(game, timeline); }).catch(error => {
      if (request !== state.request) return;
      target('game-panel').hidden = true; state.chart = null;
      status.className = 'game-status error'; status.textContent = `This game could not load. ${error.message}`;
    });
  }
  function drawChart(chart, geometry) {
    chart.setAttribute('viewBox', `0 0 ${geometry.width} ${geometry.height}`);
    const nodes = [svg('title', {id: 'game-chart-title'}, 'Foul probability at each possession start'), svg('desc', {id: 'game-chart-desc'})];
    for (const t of geometry.ticks) nodes.push(svg('line', {x1: geometry.left, x2: geometry.right, y1: t.y, y2: t.y, class: t.value === 0 ? 'baseline' : 'grid'}), svg('text', {x: geometry.left - 8, y: t.y + 4, 'text-anchor': 'end'}, percent(t.value, 0)));
    for (const p of geometry.periods) {
      if (p.x > geometry.left) nodes.push(svg('line', {x1: p.x, x2: p.x, y1: geometry.top, y2: geometry.bottom, class: 'period'}));
      nodes.push(svg('text', {x: p.x + 5, y: geometry.bottom + 20}, p.label));
    }
    if (!geometry.periods.length) {   // no period labels: possession-number ticks instead
      for (const t of geometry.xTicks) nodes.push(svg('line', {x1: t.x, x2: t.x, y1: geometry.bottom, y2: geometry.bottom + 4, class: 'axis'}), svg('text', {x: t.x, y: geometry.bottom + 16, 'text-anchor': 'middle'}, number(t.value)));
    }
    nodes.push(svg('text', {x: (geometry.left + geometry.right) / 2, y: geometry.height - 2, 'text-anchor': 'middle', class: 'axis-title'}, 'Possession number'));
    nodes.push(svg('path', {d: geometry.reference, class: 'line-reference'}), svg('path', {d: geometry.model, class: 'line-model'}));
    for (const f of geometry.fouls) {
      nodes.push(svg('line', {x1: f.x, x2: f.x, y1: geometry.bottom, y2: geometry.bottom - 8, class: 'foul-rug'}));
      if (f.y !== null) nodes.push(svg('circle', {cx: f.x, cy: f.y, r: 4, class: 'foul-dot'}));
    }
    const cross = svg('line', {x1: geometry.left, x2: geometry.left, y1: geometry.top, y2: geometry.bottom, class: 'crosshair', visibility: 'hidden'});
    nodes.push(cross);
    chart.replaceChildren(...nodes);
    return {cross, desc: nodes[1]};
  }
  function showPossession(index) {
    const c = state.chart; if (!c || index < 0) return;
    c.index = index;
    c.cross.setAttribute('x1', c.geometry.xs[index]); c.cross.setAttribute('x2', c.geometry.xs[index]); c.cross.setAttribute('visibility', 'visible');
    target('chart-readout').textContent = readout(c.rows[index], c.show);
  }
  function renderGame(game, timeline) {
    state.current = {game, timeline};
    target('game-panel').hidden = false;   // visible before the chart is measured
    const rows = timeline.possessions, synthetic = state.data.data_kind === 'synthetic';
    const geometry = chartGeometry(rows, {...CHART, width: fitWidth(target('game-chart'), CHART.width, 320)});
    const show = {clock: rows.some(r => !missing(r.period) || !missing(r.clock)), outcome: rows.some(r => !missing(r.foul))};
    target('game-title').textContent = `${game.away} at ${game.home}`;
    target('game-meta').textContent = `${game.season} · ${game.date || (synthetic ? 'Synthetic, no date' : 'Date not available')} · game ${game.game_id} · ${number(rows.length)} possessions`;
    const badge = target('game-badge'); badge.hidden = !synthetic; badge.textContent = synthetic ? 'Synthetic game — generated data, not an NBA result' : '';
    const fouls = rows.filter(r => r.foul === 1).length, unknown = rows.filter(r => missing(r.foul)).length;
    const {cross, desc} = drawChart(target('game-chart'), geometry);
    const outcomes = show.outcome ? `; ${fouls} recorded fouls marked${unknown ? `; ${unknown} possessions with unknown outcome` : ''}` : '. Recorded outcomes are not included in this export';
    desc.textContent = `Model and reference foul probability for ${rows.length} possessions${outcomes}. Horizontal axis: possession number. Vertical scale 0 to ${percent(geometry.yMax, 0)}.`;
    state.chart = {geometry, rows, cross, index: null, show};
    target('chart-readout').textContent = 'Point at the chart, or focus it and use the arrow keys, to read one possession.';
    target('foul-key-dot').hidden = !show.outcome;
    target('foul-count').textContent = show.outcome ? `${number(fouls)} recorded fouls${unknown ? ` · ${number(unknown)} unknown outcomes` : ''}` : 'Recorded outcomes are not included in this export';
    const headers = ['Possession', ...(show.clock ? ['Period', 'Clock'] : []), 'Main model', 'Reference', ...(show.outcome ? ['Outcome'] : [])];
    target('possession-head').replaceChildren(...headers.map(h => { const th = element('th', h); th.scope = 'col'; return th; }));
    const body = target('possession-rows'); body.replaceChildren();
    for (const p of rows) {
      const tr = element('tr'), th = element('th', number(p.possession_number)); th.scope = 'row'; tr.append(th);
      const cells = [...(show.clock ? [periodLabel(p.period), clockText(p.clock)] : []), percent(p.p_model), percent(p.p_reference), ...(show.outcome ? [outcomeText(p.foul)] : [])];
      for (const text of cells) tr.append(element('td', text));
      body.append(tr);
    }
    const status = target('game-status'); status.className = 'game-status'; status.textContent = state.notice;
  }
  function render(data) {
    validate(data); state.data = data;
    target('explorer').hidden = false;   // visible before the charts are measured; a failure below hides it again
    renderStatus(data); renderCoverage(data); renderBar(data); renderModels(data); renderImportance(data); renderCalibration(data); renderProvenance(data);
    renderGames(data);
  }

  const api = {
    SCHEMA, GAME_SCHEMA, CONTRACT, SAMPLE_SEASON, CHART, number, percent, signed, interval, clockText, periodLabel, outcomeText, readout, niceTicks,
    validate, validateGame, barDecision, niceMax, chartGeometry, nearestIndex, forestGeometry, calibrationGeometry
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (typeof document !== 'undefined') {
    fetch('data.json').then(response => {
      if (!response.ok) throw new Error(`Data request failed (${response.status}).`);
      return response.json();
    }).then(render).catch(error => {
      target('explorer').hidden = true;
      const status = target('load-status'); status.className = 'status error';
      status.replaceChildren(element('strong', 'The predictor data could not load'), element('p', `${error.message} Serve the repository over HTTP and check predictor/data.json.`));
    });
  }
})();
