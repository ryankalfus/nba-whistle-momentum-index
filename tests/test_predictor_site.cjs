const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const {spawnSync} = require('node:child_process');
const ui = require('../predictor/app.js');

const ROOT = path.resolve(__dirname, '..');
const PAGE = path.join(ROOT, 'predictor');
const clone = value => JSON.parse(JSON.stringify(value));

// Fixtures use development-season labels and synthetic-looking ids only; protected seasons (2022-23 to 2025-26)
// carry values only in the committed export, read from predictor/ and the committed results bundle. Bar arithmetic uses fictitious far-future labels injected as the contract.
const CONTRACT_FILE = JSON.parse(fs.readFileSync(path.join(ROOT, 'research', 'foul_predictors_2026_12_11', 'stage6', 'bar_contract.json'), 'utf8'));
const FICTION = {...ui.CONTRACT, test_seasons: ['2098-99', '2099-00'], prospective_season: '2100-01'};
function fixture() {
  return {
    schema_version: 'foul-predictor-explorer-v2', data_kind: 'study',
    study: {spec_id: 'foul-predictor-v1', spec_sha256: 'a'.repeat(64), freeze_tag: 'foul-spec-v1-freeze', status: 'development-seasons'},
    seasons: ['2020-21', '2021-22'],
    models: [{name: '<img src=x onerror=alert(1)>', season: '2020-21', skill: 0.025, auc: 0.6, pr_auc: 0.3, brier_skill: null, rows: 10}],
    importance: [
      {group: 'endgame_pressure', season: '2020-21', delta: 0.004, lo95: 0.003, hi95: 0.005, lo995: 0.002, hi995: 0.006},
      {group: 'referee_crew', season: '2020-21', delta: null, lo95: null, hi95: null, lo995: null, hi995: null}],
    calibration: [{season: '2020-21', bin: 1, mean_pred: 0.1, observed: 0.12, n: 100}, {season: '2020-21', bin: 2, mean_pred: null, observed: null, n: 0}],
    games: [{game_id: '9920000001', date: '2020-12-23', season: '2020-21', home: 'Home <b>side</b>', away: 'Away side', possessions: 4}],
    lock: {method: 'foul_lock', seasons: ['2021-22', '2020-21']},
    input_files: [{path: 'research/example/summary.json', sha256: 'b'.repeat(64), bytes: 10, role: 'summary'}]
  };
}
// The seeded synthetic development sample (exporter --synthetic), kept as a fixture: predictor/ now holds the study export.
const SAMPLE_DIR = path.join(ROOT, 'tests', 'fixtures', 'predictor_sample');
const sample = JSON.parse(fs.readFileSync(path.join(SAMPLE_DIR, 'data.json'), 'utf8'));
const sampleGames = Object.fromEntries(sample.games.map(g => [g.game_id, JSON.parse(fs.readFileSync(path.join(SAMPLE_DIR, 'data', 'games', `${g.game_id}.json`), 'utf8'))]));
function timeline() {
  return {schema_version: 'foul-predictor-game-v1', game_id: '9920000001', season: '2020-21', possessions: [
    {possession_number: 1, period: 1, clock: 720, p_model: 0.1, p_reference: 0.1, foul: 0},
    {possession_number: 2, period: 1, clock: 700.4, p_model: 0.2, p_reference: null, foul: 1},
    {possession_number: 4, period: 2, clock: null, p_model: null, p_reference: 0.15, foul: null},
    {possession_number: 5, period: 2, clock: 650, p_model: 0.3, p_reference: 0.2, foul: 1}]};
}

test('missing values stay missing instead of becoming zero', () => {
  for (const value of [null, undefined, NaN, Infinity, '0', '']) {
    assert.equal(ui.number(value), 'Not available');
    assert.equal(ui.percent(value), 'Not available');
    assert.equal(ui.signed(value), 'Not available');
    assert.equal(ui.clockText(value), 'Not available');
  }
  assert.equal(ui.number(0), '0');
  assert.equal(ui.percent(0), '0.0%');
  assert.equal(ui.signed(0.0123, 3), '+0.012');
  assert.equal(ui.signed(-0.0123, 3), '−0.012');
  assert.equal(ui.signed(-0.00001, 3), '0.000');
  assert.equal(ui.interval(null, 1), 'Not available');
  assert.equal(ui.clockText(0), '0:00');
  assert.equal(ui.clockText(605.9), '10:05');
  assert.equal(ui.periodLabel(4), 'Q4');
  assert.equal(ui.periodLabel(6), 'OT2');
  assert.equal(ui.periodLabel(null), 'Not available');
  assert.equal(ui.outcomeText(1), 'Foul recorded');
  assert.equal(ui.outcomeText(0), 'No foul recorded');
  assert.equal(ui.outcomeText(null), 'Outcome not available');
  assert.equal(ui.readout(timeline().possessions[2]), 'Possession 4 · Q2 Not available · Model Not available · Reference 15.0% · Outcome not available');
});

test('valid study payload is accepted unchanged', () => {
  const data = fixture();
  assert.equal(ui.validate(data), data);
  const game = timeline();
  assert.equal(ui.validateGame(game, data.games[0]), game);
});

test('unknown schemas, impossible probabilities and inconsistent records throw', () => {
  const mutations = {
    'old schema': d => { d.schema_version = 'foul-predictor-explorer-v1'; },
    'unknown data kind': d => { d.data_kind = 'real'; },
    'unknown status': d => { d.study.status = 'published'; },
    'study without spec hash': d => { d.study.spec_sha256 = null; },
    'malformed spec hash': d => { d.study.spec_sha256 = 'A'.repeat(64); },
    'auc above 1': d => { d.models[0].auc = 1.2; },
    'negative pr auc': d => { d.models[0].pr_auc = -0.1; },
    'string metric': d => { d.models[0].skill = '0.03'; },
    'skill above 1': d => { d.models[0].skill = 1.5; },
    'calibration mean above 1': d => { d.calibration[0].mean_pred = 1.2; },
    'calibration observed below 0': d => { d.calibration[0].observed = -0.1; },
    'calibration without n': d => { delete d.calibration[0].n; },
    'reversed interval': d => { d.importance[0].lo95 = 0.006; },
    'half interval': d => { d.importance[0].hi95 = null; },
    'nested intervals violated': d => { d.importance[0].lo995 = 0.0035; },
    'season not declared': d => { d.models[0].season = '2019-20'; },
    'bad game id': d => { d.games[0].game_id = '../../secret'; },
    'duplicate game id': d => { d.games.push(clone(d.games[0])); },
    'bad date': d => { d.games[0].date = 'yesterday'; },
    'unknown model key': d => { d.models[0].extra = 1; },
    'unknown top-level key': d => { d.notes = 'x'; },
    'unknown study key': d => { d.study.notes = 'x'; },
    'unknown game key': d => { d.games[0].extra = 'x'; },
    'bar on development seasons': d => { d.bar = {threshold_mcfadden: 0.02, seasons: [{season: '2020-21', mcfadden: 0.03, delta_logloss: -0.004, delta_logloss_ci95: [-0.005, -0.003]}, {season: '2021-22', mcfadden: 0.03, delta_logloss: -0.003, delta_logloss_ci95: [-0.004, -0.002]}]}; },
    'bar with one season': d => { d.study.status = 'retrospective-held-out-evaluation'; d.bar = {threshold_mcfadden: 0.02, seasons: [{season: '2020-21', mcfadden: 0.03, delta_logloss: -0.004, delta_logloss_ci95: [-0.005, -0.003]}], decision: 'useful'}; },
    'bar on undeclared seasons': d => { d.study.status = 'retrospective-held-out-evaluation'; d.bar = {threshold_mcfadden: 0.02, seasons: [{season: '2020-21'}, {season: '2021-22'}]}; },
    'lock seasons differ': d => { d.lock.seasons = ['2020-21']; },
    'unknown lock method': d => { d.lock.method = 'trust'; },
    'synthetic lock on study data': d => { d.lock.method = 'synthetic'; },
    'no inputs for study': d => { d.input_files = []; },
    'coverage note without its season': d => { d.coverage_notes = {'2025-26': ui.CONTRACT.coverage_notes['2025-26']}; },
    'synthetic with a real season': d => { d.data_kind = 'synthetic'; d.study.status = 'development-sample'; d.generator = {name: 'g', seed: 1}; d.lock.method = 'synthetic'; },
    'synthetic without generator': d => { d.data_kind = 'synthetic'; d.study.status = 'development-sample'; d.seasons = ['Sample']; },
    'importance group outside the eleven main groups': d => { d.importance[0].group = 'history_lags'; },
  };
  for (const [name, mutate] of Object.entries(mutations)) {
    const d = fixture(); mutate(d);
    assert.throws(() => ui.validate(d), /Unsupported or invalid predictor data/, name);
  }
  for (const value of [null, [], 'data', {}]) assert.throws(() => ui.validate(value), /Unsupported or invalid/);
});

test('game timelines reject impossible probabilities, outcomes and ordering', () => {
  const game = fixture().games[0];
  const mutations = {
    'p_model above 1': t => { t.possessions[0].p_model = 1.5; },
    'negative reference': t => { t.possessions[0].p_reference = -0.01; },
    'foul not 0/1': t => { t.possessions[0].foul = 2; },
    'boolean foul': t => { t.possessions[0].foul = true; },
    'possession order': t => { t.possessions[1].possession_number = 1; },
    'period goes back': t => { t.possessions[3].period = 1; },
    'clock beyond a period': t => { t.possessions[0].clock = 900; },
    'wrong game': t => { t.game_id = '9920000002'; },
    'wrong season': t => { t.season = '2021-22'; },
    'unknown schema': t => { t.schema_version = 'other'; },
    'empty': t => { t.possessions = []; },
  };
  for (const [name, mutate] of Object.entries(mutations)) {
    const t = timeline(); mutate(t);
    assert.throws(() => ui.validateGame(t, game), /Unsupported or invalid/, name);
  }
});

test('timelines from runner predictions have no periods: all missing is accepted, a mix is not', () => {
  const game = fixture().games[0];
  const bare = timeline();
  for (const p of bare.possessions) { p.period = null; p.clock = null; p.foul = null; }
  assert.equal(ui.validateGame(bare, game).possessions.length, 4);
  assert.equal(ui.periodLabel(null), 'Not available');
  assert.deepEqual(ui.chartGeometry(bare.possessions).periods, []);
  const mixed = timeline(); mixed.possessions[2].period = null;
  assert.throws(() => ui.validateGame(mixed, game), /Unsupported or invalid/);
});

test('a sample read from a results bundle names its source instead of a seed', async () => {
  const data = clone(sample);
  data.generator = {name: 'synthetic Stage 5 dry-run results bundle', source: 'results-bundle', season_label: 'Sample', note: 'Not results.'};
  ui.validate(data);
  const noSource = clone(data); delete noSource.generator.source;
  assert.throws(() => ui.validate(noSource), /generator\.seed/);
  const r = await rendered(data, sampleGames);
  assert.match(r.text('load-status'), /comes from a synthetic Stage 5 dry-run results bundle: synthetic tables, not NBA data/);
  assert.doesNotMatch(r.text('load-status'), /seed undefined/);
});

test('page contract mirrors bar_contract.json', () => {
  const mirrored = ['decisions', 'withheld_state', 'prospective_states', 'test_seasons', 'prospective_season', 'threshold_mcfadden',
    'bar_row_fields', 'withheld_row_excludes', 'main_groups', 'coverage_notes'];
  for (const key of mirrored) assert.deepEqual(ui.CONTRACT[key], CONTRACT_FILE[key], key);
  assert.deepEqual(Object.keys(ui.CONTRACT).sort(), [...mirrored].sort(), 'the page mirrors exactly these contract keys');
  assert.deepEqual(ui.CONTRACT.test_seasons, ['2024-25', '2025-26']);
  // foul_spec: WITHHELD is not a decision category, but it is a prospective state.
  assert.equal(ui.CONTRACT.withheld_state, 'withheld');
  assert.ok(!ui.CONTRACT.decisions.includes('withheld') && ui.CONTRACT.prospective_states.includes('withheld'));
  assert.ok(ui.CONTRACT.bar_row_fields.includes('withheld'));
});

test('bar decision follows the approved four-way rule over exactly the declared test seasons', () => {
  const bar = (rows, labels = FICTION.test_seasons) => ({threshold_mcfadden: 0.02, seasons: rows.map(([mcfadden, hi], i) => ({season: labels[i], mcfadden, delta_logloss_ci95: [hi - 0.002, hi]}))});
  const retro = 'retrospective-held-out-evaluation';
  assert.equal(ui.barDecision(bar([[0.03, -0.001], [0.02, -0.001]]), retro, FICTION), 'useful');
  assert.equal(ui.barDecision(bar([[0.03, -0.001], [0.019, -0.001]]), retro, FICTION), 'real_but_below_bar');
  assert.equal(ui.barDecision(bar([[0.03, 0.001], [0.03, 0]]), retro, FICTION), 'unsupported');
  assert.equal(ui.barDecision(bar([[0.03, -0.001], [0.03, 0.001]]), retro, FICTION), 'inconclusive');
  assert.equal(ui.barDecision(bar([[0.03, -0.001], [null, -0.001]]), retro, FICTION), null);
  assert.equal(ui.barDecision(bar([[0.03, -0.001]]), retro, FICTION), null, 'one season is not a decision');
  assert.equal(ui.barDecision(bar([[0.03, -0.001], [0.03, -0.001]], ['2020-21', '2021-22']), retro, FICTION), null, 'other seasons are not a decision');
  assert.equal(ui.barDecision(bar([[0.03, -0.001], [0.03, -0.001]]), 'development-seasons', FICTION), null, 'development data never decides');
  const pro = rows => bar(rows, [FICTION.prospective_season]);
  assert.equal(ui.barDecision(pro([[0.03, -0.001]]), 'prospective-evaluation', FICTION), 'prospectively_confirmed');
  assert.equal(ui.barDecision(pro([[0.01, -0.001]]), 'prospective-evaluation', FICTION), 'statistical_only');
  assert.equal(ui.barDecision(pro([[0.03, 0.001]]), 'prospective-evaluation', FICTION), 'not_confirmed');
  // A withheld comparison (row-set difference or reference nonconvergence) makes the result 'withheld', whatever the other season shows.
  const withheld = (b, i) => { b.seasons[i] = {season: b.seasons[i].season, withheld: 'reference nonconvergence'}; return b; };
  assert.equal(ui.barDecision(withheld(bar([[0.03, -0.001], [0.03, -0.001]]), 1), retro, FICTION), 'withheld');
  assert.equal(ui.barDecision(withheld(bar([[null, -0.001], [0.03, -0.001]]), 1), retro, FICTION), 'withheld', 'withheld even when the other season is incomplete');
  assert.equal(ui.barDecision(withheld(bar([[0.03, 0.001], [0.03, 0.001]]), 0), retro, FICTION), 'withheld', 'never a category beside a withheld season');
  assert.equal(ui.barDecision(withheld(pro([[0.03, -0.001]]), 0), 'prospective-evaluation', FICTION), 'withheld');
  const blank = bar([[0.03, -0.001], [0.03, -0.001]]); blank.seasons[1].withheld = '  ';
  assert.equal(ui.barDecision(blank, retro, FICTION), 'useful', 'an empty reason is not a withheld comparison');
});

test('withheld comparisons: reason required, no comparison numbers, and the decision must be withheld', () => {
  // Retrospective seasons appear as labels and reasons only: no protected-season value.
  const retro = () => {
    const d = fixture();
    d.study.status = 'retrospective-held-out-evaluation'; d.seasons = ['2024-25', '2025-26']; d.lock.seasons = ['2024-25', '2025-26'];
    d.coverage_notes = {'2025-26': ui.CONTRACT.coverage_notes['2025-26']};
    d.models = []; d.importance = []; d.calibration = []; d.games = [];
    d.bar = {threshold_mcfadden: 0.02, decision: 'withheld', seasons: [{season: '2024-25', withheld: 'row-set difference'}, {season: '2025-26', withheld: 'reference nonconvergence'}]};
    return d;
  };
  assert.equal(ui.validate(retro()).bar.decision, 'withheld');
  const bad = {
    'a category beside a withheld season': d => { d.bar.decision = 'unsupported'; },
    'no decision category is "withheld"-like text': d => { d.bar.decision = 'Withheld'; },
    'empty reason': d => { d.bar.seasons[0].withheld = ''; },
    'reason not text': d => { d.bar.seasons[0].withheld = 1; },
    'withheld comparison with a difference': d => { d.bar.seasons[0].delta_logloss = -0.001; },
    'withheld comparison with an interval': d => { d.bar.seasons[0].delta_logloss_ci95 = [-0.002, -0.001]; },
  };
  for (const [name, mutate] of Object.entries(bad)) {
    const d = retro(); mutate(d);
    assert.throws(() => ui.validate(d), /Unsupported or invalid predictor data/, name);
  }
  // 2026-27 is not yet played: made-up values only.
  const pro = (row, decision) => {
    const d = fixture();
    d.study.status = 'prospective-evaluation'; d.seasons = ['2026-27']; d.lock.seasons = ['2026-27'];
    d.models = []; d.importance = []; d.calibration = []; d.games = [];
    d.bar = {threshold_mcfadden: 0.02, decision, seasons: [{season: '2026-27', ...row}]};
    return d;
  };
  assert.throws(() => ui.validate(pro({mcfadden: 0.03, delta_logloss: -0.003, delta_logloss_ci95: [-0.004, -0.002]}, 'withheld')), /does not follow/, 'withheld without a withheld season');
  assert.throws(() => ui.validate(pro({withheld: 'row-set difference'}, 'not_confirmed')), /does not follow/, 'a state beside a withheld season');
  assert.equal(ui.validate(pro({mcfadden: 0.012, withheld: 'row-set difference'}, 'withheld')).bar.decision, 'withheld');
});

test('chart geometry uses actual values, breaks lines at missing values and marks recorded fouls', () => {
  const g = ui.chartGeometry(timeline().possessions);
  assert.deepEqual(g.xs, [48, 222.5, 571.5, 746]);
  assert.equal(g.yMax, 0.3);
  assert.equal(g.model, 'M48 156 L222.5 86 M746 16');
  assert.equal(g.reference, 'M48 156 M571.5 121 L746 86');
  assert.deepEqual(g.fouls, [{possession_number: 2, x: 222.5, y: 86}, {possession_number: 5, x: 746, y: 16}]);
  assert.deepEqual(g.periods, [{period: 1, label: 'Q1', x: 48}, {period: 2, label: 'Q2', x: 397}]);
  assert.deepEqual(g.ticks, [{value: 0, y: 226}, {value: 0.15, y: 121}, {value: 0.3, y: 16}]);
  assert.deepEqual([g.left, g.right, g.top, g.bottom], [48, 746, 16, 226]);
  assert.equal(ui.nearestIndex(g.xs, 400), 2);
  assert.equal(ui.nearestIndex(g.xs, -50), 0);
  assert.equal(ui.chartGeometry([]), null);
  const one = ui.chartGeometry([{possession_number: 7, period: 1, clock: 1, p_model: 0, p_reference: null, foul: null}]);
  assert.deepEqual(one.xs, [397]);
  assert.equal(one.yMax, 0.1);
  assert.equal(one.reference, '');
  assert.deepEqual(one.fouls, []);
  const unknownModel = ui.chartGeometry([{possession_number: 1, period: 1, clock: 1, p_model: null, p_reference: 0.5, foul: 1}]);
  assert.deepEqual(unknownModel.fouls, [{possession_number: 1, x: 397, y: null}]);
  assert.equal(ui.niceMax([0.31]), 0.4);
  assert.equal(ui.niceMax([0.95]), 1);
});

test('forest and reliability geometry stay on scale and omit missing marks', () => {
  const forest = ui.forestGeometry(fixture().importance);
  assert.ok(forest.rows[0].lo995 < forest.rows[0].lo95 && forest.rows[0].lo95 < forest.rows[0].delta && forest.rows[0].delta < forest.rows[0].hi95);
  assert.ok(forest.zero < forest.rows[0].lo995);
  assert.equal(forest.rows[1].delta, null);
  const reliability = ui.calibrationGeometry(fixture().calibration);
  assert.equal(reliability.top, 0.2);
  assert.equal(reliability.points.length, 1);
  assert.deepEqual(reliability.diagonal, {x1: 40, y1: 220, x2: 220, y2: 40});
  assert.deepEqual(reliability.points[0], {bin: 1, x: 130, y: 112});
});

/* ---- rendering in a fake DOM whose innerHTML setter throws ---- */
async function rendered(data, games = {}, hash) {
  const nodes = new Map();
  function node(tagName, namespace) {
    return {
      tagName, namespace, children: [], attributes: {}, listeners: {}, textContent: '', hidden: undefined,
      append(...items) { this.children.push(...items); },
      replaceChildren(...items) { this.children = items; },
      setAttribute(name, value) { this.attributes[name] = String(value); },
      getAttribute(name) { return this.attributes[name]; },
      addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
      scrollIntoView(options) { this.scrolledInto = options; },
      get firstChild() { return this.children[0]; },
      set innerHTML(value) { throw new Error(`Unsafe HTML insertion: ${value}`); },
      set outerHTML(value) { throw new Error(`Unsafe HTML insertion: ${value}`); },
      insertAdjacentHTML(_, value) { throw new Error(`Unsafe HTML insertion: ${value}`); },
    };
  }
  const document = {
    createElement: tag => node(tag),
    createElementNS: (namespace, tag) => node(tag, namespace),
    getElementById(id) { if (!nodes.has(id)) nodes.set(id, node('div')); return nodes.get(id); },
  };
  const requests = [];
  const fetch = async url => {
    requests.push(url);
    if (url === 'data.json') return {ok: true, json: async () => clone(data)};
    const match = /^data\/games\/(\d{10})\.json$/.exec(url);
    if (match && games[match[1]]) return {ok: true, json: async () => clone(games[match[1]])};
    return {ok: false, status: 404, json: async () => ({})};
  };
  // A hash argument gives the page a location and window listeners, as a browser tab has.
  const context = {document, fetch}, windowListeners = {};
  if (hash !== undefined) {
    context.location = {hash};
    context.addEventListener = (type, handler) => { (windowListeners[type] ||= []).push(handler); };
  }
  const settle = async () => { for (let i = 0; i < 20; i += 1) await new Promise(resolve => setImmediate(resolve)); };
  vm.runInNewContext(fs.readFileSync(path.join(PAGE, 'app.js'), 'utf8'), context);
  await settle();
  const text = n => [n.textContent, ...n.children.map(text)].join(' ');
  const find = (n, predicate, found = []) => { if (predicate(n)) found.push(n); n.children.forEach(c => find(c, predicate, found)); return found; };
  return {
    nodes, text: id => text(nodes.get(id)), find: (id, predicate) => find(nodes.get(id), predicate), requests,
    // Same-document navigation: the hash changes and only `hashchange` fires; the page is not reloaded.
    async navigate(next) { context.location.hash = next; for (const handler of windowListeners.hashchange || []) handler(); await settle(); },
    async choose(id, value) { const n = nodes.get(id); n.value = value; for (const handler of n.listeners.change || []) handler(); await settle(); }
  };
}

test('study payload renders as text only, keeps missing values missing and draws the game chart', async () => {
  const r = await rendered(fixture(), {'9920000001': timeline()});
  assert.equal(r.nodes.get('explorer').hidden, false);
  assert.match(r.text('load-status'), /Development seasons only/);
  assert.match(r.text('model-rows'), /<img src=x onerror=alert\(1\)>/);
  assert.match(r.text('model-rows'), /Not available/);
  assert.match(r.text('bar-content'), /No bar result is included in this export/);
  assert.equal(r.nodes.get('bar-coverage').hidden, true);
  assert.match(r.text('importance-content'), /referee crew −?\s*Not available Not available Not available/);
  assert.match(r.text('calibration-content'), /2 Not available Not available 0/);
  assert.match(r.text('game-select'), /2020-12-23 · Away side at Home <b>side<\/b> · 9920000001/);
  assert.deepEqual(r.requests, ['data.json', 'data/games/9920000001.json']);
  assert.equal(r.nodes.get('game-panel').hidden, false);
  assert.equal(r.nodes.get('game-badge').hidden, true);
  const paths = r.find('game-chart', n => n.tagName === 'path');
  const geometry = ui.chartGeometry(timeline().possessions);
  assert.deepEqual(paths.map(p => p.attributes.d), [geometry.reference, geometry.model]);
  assert.deepEqual(paths.map(p => p.attributes.class), ['line-reference', 'line-model']);
  assert.equal(r.find('game-chart', n => n.attributes.class === 'foul-dot').length, 2);
  assert.equal(r.find('game-chart', n => n.attributes.class === 'foul-rug').length, 2);
  assert.match(r.text('game-chart'), /2 recorded fouls marked; 1 possessions with unknown outcome/);
  assert.match(r.text('possession-rows'), /4 Q2 Not available Not available 15\.0% Outcome not available/);
  assert.match(r.text('provenance-content'), /research\/example\/summary\.json/);
});

test('a malformed payload shows the error state and renders no metrics', async () => {
  const data = fixture(); data.calibration[0].observed = 1.2;
  const r = await rendered(data);
  assert.equal(r.nodes.get('explorer').hidden, true);
  assert.match(r.text('load-status'), /could not load/);
  assert.match(r.text('load-status'), /calibration\[0\]\.observed/);
  assert.equal(r.nodes.has('model-rows'), false);
  assert.deepEqual(r.requests, ['data.json']);
});

test('a missing or invalid game file shows a game error and hides the chart', async () => {
  const missing = await rendered(fixture());
  assert.equal(missing.nodes.get('game-panel').hidden, true);
  assert.match(missing.text('game-status'), /could not load\. Game request failed \(404\)/);
  const bad = timeline(); bad.possessions[1].p_model = 1.01;
  const invalid = await rendered(fixture(), {'9920000001': bad});
  assert.equal(invalid.nodes.get('game-panel').hidden, true);
  assert.match(invalid.text('game-status'), /possessions\[1\]\.p_model/);
});

test('a prospective bar renders its state; the 2025-26 coverage note appears wherever 2025-26 does', async () => {
  const d = fixture();
  d.study.status = 'prospective-evaluation'; d.seasons = ['2026-27']; d.lock.seasons = ['2026-27'];
  d.models = []; d.importance = []; d.calibration = []; d.games = [];
  d.bar = {threshold_mcfadden: 0.02, decision: 'statistical_only', seasons: [{season: '2026-27', mcfadden: 0.012, delta_logloss: -0.003, delta_logloss_ci95: [-0.004, -0.002]}]};
  const r = await rendered(d);
  assert.match(r.text('bar-content'), /Decision: Statistical condition only/);
  assert.match(r.text('bar-content'), /2026-27 0\.0120 No −0\.00300 −0\.00400 to −0\.00200 Yes/);
  // Labels only: this payload carries no values for 2025-26.
  const c = fixture(); c.seasons = ['2025-26']; c.lock.seasons = ['2025-26']; c.models = []; c.importance = []; c.calibration = []; c.games = [];
  assert.throws(() => ui.validate(clone(c)), /coverage note is required/);
  c.coverage_notes = {'2025-26': 'something else'};
  assert.throws(() => ui.validate(clone(c)), /coverage note is required/);
  c.coverage_notes = {'2025-26': ui.CONTRACT.coverage_notes['2025-26']};
  const shown = await rendered(c);
  for (const id of ['bar-coverage', 'models-coverage', 'games-coverage']) {
    assert.equal(shown.nodes.get(id).hidden, false, id);
    assert.match(shown.text(id), /2025-26 coverage\.\s+Playoffs incomplete: 60 of the 85 games are archived/);
    assert.match(shown.text(id), /31 of the 60 archived games/);
  }
});

test('a withheld decision renders with its reasons and never as a number', async () => {
  const d = fixture();
  d.study.status = 'retrospective-held-out-evaluation'; d.seasons = ['2024-25', '2025-26']; d.lock.seasons = ['2024-25', '2025-26'];
  d.coverage_notes = {'2025-26': ui.CONTRACT.coverage_notes['2025-26']};
  d.models = []; d.importance = []; d.calibration = []; d.games = [];
  d.bar = {threshold_mcfadden: 0.02, decision: 'withheld', seasons: [{season: '2024-25', withheld: 'row-set <b>difference</b>'}, {season: '2025-26', withheld: 'reference nonconvergence'}]};
  const r = await rendered(d);
  const text = r.text('bar-content');
  assert.match(text, /Decision: Withheld/);
  assert.match(text, /not one of the four decision categories/);
  assert.match(text, /2024-25 comparison withheld\.\s+row-set <b>difference<\/b>/);
  assert.match(text, /2025-26 comparison withheld\.\s+reference nonconvergence/);
  assert.match(text, /2024-25 Not available Withheld Withheld Withheld Withheld/);
  assert.doesNotMatch(text, /2025-26 0[.,]/);
  assert.equal(r.find('bar-content', n => n.className === 'decision withheld').length, 1);
  const p = fixture();
  p.study.status = 'prospective-evaluation'; p.seasons = ['2026-27']; p.lock.seasons = ['2026-27'];
  p.models = []; p.importance = []; p.calibration = []; p.games = [];
  p.bar = {threshold_mcfadden: 0.02, decision: 'withheld', seasons: [{season: '2026-27', mcfadden: 0.012, withheld: 'reference nonconvergence'}]};
  const q = await rendered(p);
  assert.match(q.text('bar-content'), /Decision: Withheld/);
  assert.match(q.text('bar-content'), /2026-27 0\.0120 Withheld Withheld Withheld Withheld/);
});

test('no games and no bar have honest empty states', async () => {
  const data = fixture(); data.games = []; delete data.bar;
  const r = await rendered(data);
  assert.match(r.text('game-status'), /No game timelines are included/);
  assert.match(r.text('bar-content'), /No bar result is included in this export/);
});

test('#game= deep links select the linked game on load and on a later hash change', async () => {
  const d = fixture();
  d.games.push({game_id: '9920000002', date: '2021-12-23', season: '2021-22', home: 'Second home', away: 'Second away', possessions: 4});
  const second = {...timeline(), game_id: '9920000002', season: '2021-22'};
  const games = {'9920000001': timeline(), '9920000002': second};
  const shown = r => [r.nodes.get('game-select').value, r.text('game-meta').match(/game (\d{10})/)[1]];

  const linked = await rendered(d, games, '#game=9920000002');
  assert.deepEqual(shown(linked), ['9920000002', '9920000002']);
  assert.deepEqual(linked.requests, ['data.json', 'data/games/9920000002.json'], 'only the linked game is fetched');
  assert.equal(linked.text('game-status').trim(), '');

  // Regression: changing the hash on an open page used to leave the previous game on screen.
  const open = await rendered(d, games, '');
  assert.deepEqual(shown(open), ['9920000001', '9920000001']);
  await open.navigate('#game=9920000002');
  assert.deepEqual(shown(open), ['9920000002', '9920000002']);
  await open.navigate('#games');
  assert.deepEqual(shown(open), ['9920000002', '9920000002'], 'section links leave the game alone');
  await open.choose('season-select', '2021-22');
  await open.navigate('#game=9920000001');
  assert.equal(open.nodes.get('season-select').value, '', 'a linked game outside the season filter clears the filter');
  assert.deepEqual(shown(open), ['9920000001', '9920000001']);

  // An id that is not in the export falls back to the first game and says so; choosing a game clears the notice.
  const unknown = await rendered(d, games, '#game=0022400002');
  assert.deepEqual(shown(unknown), ['9920000001', '9920000001']);
  assert.match(unknown.text('game-status'), /The link asks for game 0022400002, which is not in this export\. Showing the first listed game instead\./);
  await unknown.choose('game-select', '9920000002');
  assert.deepEqual(shown(unknown), ['9920000002', '9920000002']);
  assert.equal(unknown.text('game-status').trim(), '');
  await unknown.navigate('#game=<b>x</b>');
  assert.deepEqual(shown(unknown), ['9920000001', '9920000001']);
  assert.match(unknown.text('game-status'), /game <b>x<\/b>, which is not in this export/);
});

test('a followed #game= link scrolls the game explorer into view; a plain load does not', async () => {
  const d = fixture();
  const linked = await rendered(d, {'9920000001': timeline()}, '#game=9920000001');
  assert.equal(JSON.stringify(linked.nodes.get('games').scrolledInto), '{"behavior":"smooth","block":"start"}');
  const plain = await rendered(d, {'9920000001': timeline()}, '');
  assert.equal(plain.nodes.get('games'), undefined, 'no game link: the page stays where the reader is');
  await plain.navigate('#game=9920000001');
  assert.equal(JSON.stringify(plain.nodes.get('games').scrolledInto), '{"behavior":"smooth","block":"start"}');
});

test('readout and ticks: missing columns are left out per game; tick values are round', () => {
  const row = {possession_number: 9, period: null, clock: null, p_model: 0.25, p_reference: 0.2, foul: null};
  assert.equal(ui.readout(row, {clock: false, outcome: false}), 'Possession 9 · Model 25.0% · Reference 20.0%');
  assert.equal(ui.readout(row), 'Possession 9 · Not available Not available · Model 25.0% · Reference 20.0% · Outcome not available');
  assert.deepEqual(ui.niceTicks(1, 185, 4, true), [50, 100, 150]);
  assert.deepEqual(ui.niceTicks(-0.0003, 0.0009, 3), [0, 0.0005]);
  assert.deepEqual(ui.niceTicks(7, 7), [7]);
});

/* ---- synthetic development sample (fixture) ---- */
test('synthetic sample fixture is synthetic, labelled, valid and complete', () => {
  assert.equal(ui.validate(sample), sample);
  assert.equal(sample.data_kind, 'synthetic');
  assert.equal(sample.study.status, 'development-sample');
  assert.equal(sample.bar, undefined);
  assert.deepEqual(sample.seasons, ['Sample']);
  assert.doesNotMatch(JSON.stringify(sample), /(?<![\d-])\d{4}-\d{2}(?![\d-])/, 'the synthetic sample carries no real season label');
  for (const game of sample.games) { assert.match(game.game_id, /^99/); assert.equal(game.date, undefined); ui.validateGame(sampleGames[game.game_id], game); }
  const files = fs.readdirSync(path.join(SAMPLE_DIR, 'data', 'games')).sort();
  assert.deepEqual(files, sample.games.map(g => `${g.game_id}.json`).sort());
});

test('synthetic sample renders the development-sample warning everywhere it matters', async () => {
  const r = await rendered(sample, sampleGames);
  assert.match(r.text('load-status'), /Development sample — not results/);
  assert.match(r.text('load-status'), /No NBA outcome was read/);
  assert.match(r.text('bar-content'), /A synthetic sample never carries a bar decision/);
  assert.equal(r.nodes.get('game-badge').hidden, false);
  assert.match(r.text('game-badge'), /Synthetic game — generated data, not an NBA result/);
  assert.match(r.text('game-select'), /Synthetic, no date · Synthetic away 1 at Synthetic home 1/);
});

/* ---- committed study export (the verified Stage 5 results bundle) ---- */
// predictor/data.json and predictor/data/games/ are the export of the committed results bundle and the runner's
// predictions (docs/EXPLORER_PREDICTOR.md). The checks below read only committed files: the bundle and the export.
const BUNDLE_DIR = path.join(ROOT, 'research', 'foul_predictors_2026_12_11', 'stage6', 'results_bundle');
const bundleBytes = fs.readFileSync(path.join(BUNDLE_DIR, 'results.json'));
const bundle = JSON.parse(bundleBytes.toString('utf8'));
const committed = JSON.parse(fs.readFileSync(path.join(PAGE, 'data.json'), 'utf8'));
const committedGames = Object.fromEntries(committed.games.map(g => [g.game_id, JSON.parse(fs.readFileSync(path.join(PAGE, 'data', 'games', `${g.game_id}.json`), 'utf8'))]));

test('committed export comes from the committed results bundle and is valid and complete', () => {
  assert.equal(ui.validate(committed), committed);
  assert.equal(committed.data_kind, 'study');
  assert.equal(committed.study.status, 'retrospective-held-out-evaluation');
  assert.equal(committed.study.freeze_tag, 'foul-spec-v1-freeze');
  assert.equal(committed.generator, undefined);
  assert.deepEqual(committed.seasons, CONTRACT_FILE.test_seasons);
  assert.deepEqual(committed.lock.seasons, CONTRACT_FILE.test_seasons);
  assert.deepEqual(committed.lock.locked_seasons, []);
  const digest = require('node:crypto').createHash('sha256').update(bundleBytes).digest('hex');
  assert.match(fs.readFileSync(path.join(BUNDLE_DIR, 'SHA256SUMS'), 'utf8'), new RegExp(`^${digest} +results\\.json\\n$`));
  const source = committed.input_files.filter(f => f.role === 'results bundle');
  assert.equal(source.length, 1);
  assert.equal(source[0].sha256, digest, 'predictor/data.json is not the export of the committed results bundle');
  assert.equal(committed.bar.decision, bundle.bar.decision);
  assert.deepEqual(committed.bar.seasons.map(r => r.season), bundle.bar.seasons.map(r => r.season));
  for (const row of committed.bar.seasons) {
    const expected = bundle.bar.seasons.find(r => r.season === row.season);
    assert.equal(row.mcfadden, expected.mcfadden);
    assert.equal(row.delta_logloss, expected.delta_logloss);
    assert.deepEqual(row.delta_logloss_ci95, expected.delta_logloss_ci95);
  }
  const metadata = new Map(bundle.bundle.games.map(g => [g.game_id, g]));
  for (const game of committed.games) {
    const known = metadata.get(game.game_id);
    assert.ok(known, `${game.game_id} is not in the bundle's game list`);
    for (const key of ['season', 'date', 'home', 'away']) assert.equal(game[key], known[key], `${game.game_id} ${key}`);
  }
  const files = fs.readdirSync(path.join(PAGE, 'data', 'games')).sort();
  assert.deepEqual(files, committed.games.map(g => `${g.game_id}.json`).sort());
  const rows = {};
  for (const game of committed.games) {
    const t = committedGames[game.game_id];
    ui.validateGame(t, game);
    assert.ok(t.possessions.every(p => p.foul === null && p.period === null && p.clock === null),
      `${game.game_id}: the runner predictions carry no recorded outcome, period or clock`);
    rows[game.season] = (rows[game.season] || 0) + t.possessions.length;
  }
  for (const season of CONTRACT_FILE.test_seasons) {
    const record = bundle.bundle.predictions[season];
    assert.equal(rows[season], record.rows, `${season}: every runner prediction row is exported once`);
    assert.equal(committed.games.filter(g => g.season === season).length, record.games, `${season}: every scored game is exported`);
    const exported = committed.input_files.filter(f => f.role === `runner predictions (${season})`);
    assert.equal(exported.length, 1);
    assert.equal(exported[0].sha256, record.sha256);
  }
});

test('committed export keeps the bundle table values exactly, so the page rounds once (no double rounding)', () => {
  const ablation = new Map(bundle.ablation.rows.flatMap(r => r.per_season.map(q => [`${r.group} ${q.season}`, q])));
  assert.equal(committed.importance.length, ablation.size);
  for (const row of committed.importance) {
    const q = ablation.get(`${row.group} ${row.season}`);
    assert.deepEqual([row.delta, row.lo95, row.hi95, row.lo995, row.hi995], [q.delta_logloss, ...q.ci95, ...q.ci995], `${row.group} ${row.season}`);
  }
  // The paper and the artifact print 0.00041 (lineup_player_rates, 2024-25); a value rounded to 6 decimals first showed 0.00042.
  const lineup = committed.importance.find(r => r.group === 'lineup_player_rates' && r.season === '2024-25');
  assert.equal(ui.signed(lineup.delta, 5), '+0.00041');
  for (const season of CONTRACT_FILE.test_seasons) {
    const bar = bundle.bar.seasons.find(r => r.season === season);
    const main = committed.models.find(m => m.season === season && m.name === 'Main model');
    assert.deepEqual([main.skill, main.auc, main.pr_auc, main.brier_skill], [bar.mcfadden, bar.auc, bar.pr_auc, bar.brier_skill]);
    const bins = bundle.calibration.reliability.find(r => r.season === season).bins;
    assert.deepEqual(committed.calibration.filter(c => c.season === season).map(c => [c.mean_pred, c.observed, c.n]), bins.map(b => [b.mean_pred, b.observed, b.n]));
  }
});

test('committed export lists the games of each season by date', () => {
  for (const season of CONTRACT_FILE.test_seasons) {
    const keys = committed.games.filter(g => g.season === season).map(g => `${g.date} ${g.game_id}`);
    assert.deepEqual(keys, keys.slice().sort());
  }
  assert.ok(committed.input_files.filter(f => f.role.startsWith('runner predictions')).every(f => /^output\/foul-study\/stage5\/\d{4}-\d{2}\/predictions\.pkl$/.test(f.path)));
});

test('a game without recorded outcomes, periods or clocks says so instead of counting zero fouls', async () => {
  const id = committed.games[0].game_id;
  const r = await rendered(committed, committedGames, `#game=${id}`);
  assert.equal(r.text('foul-count').trim(), 'Recorded outcomes are not included in this export');
  assert.equal(r.nodes.get('foul-key-dot').hidden, true);
  assert.doesNotMatch(r.text('game-chart'), /recorded fouls marked/);
  assert.match(r.text('game-chart'), /Possession number/);
  assert.equal(r.text('possession-head').replace(/\s+/g, ' ').trim(), 'Possession Main model Reference');
  assert.doesNotMatch(r.text('possession-rows'), /Not available|Outcome/);
});

test('committed export renders the decision, the 2025-26 coverage note and a test-season game', async () => {
  const r = await rendered(committed, committedGames);
  assert.match(r.text('load-status'), /Retrospective held-out evaluation/);
  assert.doesNotMatch(r.text('load-status'), /Development sample/);
  assert.match(r.text('bar-content'), /Decision: Real but below the bar/);
  assert.equal(r.nodes.get('bar-coverage').hidden, false);
  assert.match(r.text('bar-coverage'), /2025-26 coverage\.\s+Playoffs incomplete: 60 of the 85 games are archived/);
  assert.equal(r.nodes.get('game-panel').hidden, false);
  assert.equal(r.nodes.get('game-badge').hidden, true);
  assert.deepEqual(r.requests.slice(0, 1), ['data.json']);
});

/* ---- exporter (needs the project Python; fails without it unless PREDICTOR_SKIP_PYTHON=1) ---- */
const PYTHON = process.env.PREDICTOR_PYTHON || path.join(ROOT, '.venv', 'bin', 'python');
const optOut = process.env.PREDICTOR_SKIP_PYTHON === '1';
const hasPython = fs.existsSync(PYTHON);
test('the exporter tests have a Python to run with', {skip: optOut && 'PREDICTOR_SKIP_PYTHON=1'}, () => {
  assert.ok(hasPython, `no Python at ${PYTHON}: set PREDICTOR_PYTHON, or PREDICTOR_SKIP_PYTHON=1 to skip the exporter and lock tests explicitly`);
});
const skipPython = optOut ? 'PREDICTOR_SKIP_PYTHON=1' : !hasPython && 'no project Python (the test above fails)';
const SCRIPT = path.join(ROOT, 'scripts', 'export_predictor_site.py');
function exporter(args) { return spawnSync(PYTHON, [SCRIPT, ...args], {encoding: 'utf8', env: {...process.env, PYTHONPATH: path.join(ROOT, 'src')}}); }
function withTemp(run) { const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'predictor-test-')); try { return run(dir); } finally { fs.rmSync(dir, {recursive: true, force: true}); } }
// The synthetic sample is refit on each run, so the last bits of its full-precision floats follow the platform's
// numeric libraries (macOS and Linux differ by about 1e-16 relative). Against the committed fixture, numbers must agree
// to 1e-12 absolute plus 1e-9 relative; keys, strings, booleans and array lengths must match exactly. A stale fixture
// differs far beyond that. Two runs on one machine are still compared byte for byte.
function assertCloseTo(actual, expected, where = '$') {
  if (typeof expected === 'number') {
    assert.equal(typeof actual, 'number', `${where}: expected a number`);
    assert.ok(Math.abs(actual - expected) <= 1e-12 + 1e-9 * Math.abs(expected), `${where}: ${actual} differs from ${expected}`);
  } else if (Array.isArray(expected)) {
    assert.ok(Array.isArray(actual), `${where}: expected an array`);
    assert.equal(actual.length, expected.length, `${where}: length`);
    expected.forEach((item, i) => assertCloseTo(actual[i], item, `${where}[${i}]`));
  } else if (expected !== null && typeof expected === 'object') {
    assert.ok(actual !== null && typeof actual === 'object' && !Array.isArray(actual), `${where}: expected an object`);
    assert.deepEqual(Object.keys(actual).sort(), Object.keys(expected).sort(), `${where}: keys`);
    for (const key of Object.keys(expected)) assertCloseTo(actual[key], expected[key], `${where}.${key}`);
  } else {
    assert.strictEqual(actual, expected, where);
  }
}

test('exporter regenerates the synthetic sample fixture deterministically and refuses to overwrite', {skip: skipPython}, () => withTemp(dir => {
  const out = path.join(dir, 'sample'), twin = path.join(dir, 'twin');
  const done = exporter(['--synthetic', '--output', out]);
  assert.equal(done.status, 0, done.stderr);
  assert.equal(exporter(['--synthetic', '--output', twin]).status, 0);
  const fresh = JSON.parse(fs.readFileSync(path.join(out, 'data.json'), 'utf8'));
  ui.validate(fresh);
  assert.equal(fresh.data_kind, 'synthetic');
  assert.deepEqual(fresh.seasons, ['Sample']);
  assert.doesNotMatch(JSON.stringify(fresh), /(?<![\d-])\d{4}-\d{2}(?![\d-])/, 'the synthetic sample carries no real season label');
  const strip = d => { const {exporter: _e, lock: _l, ...rest} = d; return rest; };
  assert.deepEqual(strip(JSON.parse(fs.readFileSync(path.join(twin, 'data.json'), 'utf8'))), strip(fresh));
  // A stale fixture fails here; regenerate it as docs/EXPLORER_PREDICTOR.md describes.
  assertCloseTo(strip(fresh), strip(sample), 'predictor_sample/data.json');
  for (const game of fresh.games) {
    assert.match(game.game_id, /^99/); assert.equal(game.date, undefined);
    const body = fs.readFileSync(path.join(out, 'data', 'games', `${game.game_id}.json`), 'utf8');
    ui.validateGame(JSON.parse(body), game);
    assert.equal(fs.readFileSync(path.join(twin, 'data', 'games', `${game.game_id}.json`), 'utf8'), body);
    assertCloseTo(JSON.parse(body), JSON.parse(fs.readFileSync(path.join(SAMPLE_DIR, 'data', 'games', `${game.game_id}.json`), 'utf8')), `predictor_sample/data/games/${game.game_id}.json`);
  }
  const again = exporter(['--synthetic', '--output', out]);
  assert.equal(again.status, 2);
  assert.match(again.stderr, /already exists/);
}));

test('exporter writes study data that the page accepts and refuses locked or unlisted seasons', {skip: skipPython}, () => withTemp(dir => {
  const data = fixture();
  const summary = {study: data.study, models: data.models, importance: data.importance, calibration: data.calibration, games: data.games};
  fs.writeFileSync(path.join(dir, 'summary.json'), JSON.stringify(summary));
  const csv = ['game_id,season,possession_number,period,clock,p_model,p_reference,foul',
    ...timeline().possessions.map(p => ['9920000001', '2020-21', p.possession_number, p.period, p.clock ?? '', p.p_model ?? '', p.p_reference ?? '', p.foul ?? ''].join(','))].join('\n');
  fs.writeFileSync(path.join(dir, 'possessions.csv'), csv);
  const args = out => ['--summary', path.join(dir, 'summary.json'), '--possessions', path.join(dir, 'possessions.csv'), '--output', path.join(dir, out)];
  const refused = exporter(args('default'));
  assert.equal(refused.status, 2);
  assert.match(refused.stderr, /not in the allowlist \['2021-22'\]/);
  assert.equal(fs.existsSync(path.join(dir, 'default')), false);
  const ok = exporter([...args('study'), '--allow-season', '2020-21', '--allow-season', '2021-22', '--bundle']);
  assert.equal(ok.status, 0, ok.stderr);
  const written = JSON.parse(fs.readFileSync(path.join(dir, 'study', 'data.json'), 'utf8'));
  ui.validate(written);
  assert.equal(written.input_files.length, 2);
  assert.match(written.input_files[0].sha256, /^[0-9a-f]{64}$/);
  const game = JSON.parse(fs.readFileSync(path.join(dir, 'study', 'data', 'games', '9920000001.json'), 'utf8'));
  assert.deepEqual(ui.validateGame(game, written.games[0]).possessions, timeline().possessions);
  for (const name of ['index.html', 'app.js', 'styles.css']) assert.ok(fs.existsSync(path.join(dir, 'study', name)));
  const bundled = fs.readFileSync(path.join(dir, 'study', 'index.html'), 'utf8');
  for (const ref of bundled.matchAll(/(?:href|src)="([^"#]+)"/g)) assert.ok(fs.existsSync(path.join(dir, 'study', ref[1])), `bundle link ${ref[1]} does not resolve`);
  assert.doesNotMatch(bundled, /(?:href|src)="\.\.\//);
  const refuse = (name, mutate, pattern) => {
    const bad = clone(summary); mutate(bad);
    fs.writeFileSync(path.join(dir, `${name}.json`), JSON.stringify(bad));
    const run = exporter(['--summary', path.join(dir, `${name}.json`), '--possessions', path.join(dir, 'possessions.csv'), '--output', path.join(dir, name), '--allow-season', '2020-21', '--allow-season', '2021-22']);
    assert.equal(run.status, 2, name); assert.match(run.stderr, pattern, name); assert.equal(fs.existsSync(path.join(dir, name)), false, name);
  };
  // A protected label hidden in an extra key or a free-text value is found and refused by the lock.
  refuse('hidden_key', s => { s.games[0].note = 'see 2024-25'; }, /\['2024-25'\] are not in the allowlist/);
  refuse('hidden_name', s => { s.models[0].name = 'Main model 2024-25'; }, /\['2024-25'\] are not in the allowlist/);
  refuse('unknown_key', s => { s.games[0].note = 'x'; }, /unknown keys \['note'\]/);
  refuse('unknown_model_key', s => { s.models[0].extra = 1; }, /unknown keys \['extra'\]/);
  refuse('dev_bar', s => { s.bar = {threshold_mcfadden: 0.02, seasons: []}; }, /only a retrospective held-out or prospective evaluation carries a bar/);
  fs.writeFileSync(path.join(dir, 'nan.csv'), csv.replace('0.3', 'nan'));
  const nan = exporter(['--summary', path.join(dir, 'summary.json'), '--possessions', path.join(dir, 'nan.csv'), '--output', path.join(dir, 'nan'), '--allow-season', '2020-21', '--allow-season', '2021-22']);
  assert.equal(nan.status, 2);
  assert.match(nan.stderr, /not finite/);
  // A protected season is refused before any value is read; this summary carries no outcome values at all.
  fs.writeFileSync(path.join(dir, 'locked.json'), JSON.stringify({study: data.study, models: [], importance: [], calibration: [], games: [{game_id: '9924000001', season: '2024-25', home: 'A', away: 'B'}]}));
  fs.writeFileSync(path.join(dir, 'empty.csv'), 'game_id,season,possession_number,period,clock,p_model,p_reference,foul\n');
  const locked = exporter(['--summary', path.join(dir, 'locked.json'), '--possessions', path.join(dir, 'empty.csv'), '--output', path.join(dir, 'locked')]);
  assert.equal(locked.status, 2);
  assert.match(locked.stderr, /\['2024-25'\] are not in the allowlist/);
}));

test('exporter reads a verified results bundle and the runner predictions, and refuses tampering', {skip: skipPython}, () => withTemp(dir => {
  // A synthetic sample bundle sealed from the synthetic Stage 5 fixture (fictitious seasons, relabelled Test A/B).
  const made = spawnSync(PYTHON, [path.join(ROOT, 'tests', 'v2', 'foul_results_fixture.py'), '--sample-bundle', path.join(dir, 'fx')], {encoding: 'utf8', env: {...process.env, PYTHONPATH: path.join(ROOT, 'src')}});
  assert.equal(made.status, 0, made.stderr);
  const fx = JSON.parse(made.stdout);
  const out = path.join(dir, 'site');
  const ok = exporter(['--results-bundle', fx.bundle, '--predictions', `Test A=${fx.predictions['Test A']}`, '--output', out, '--bundle']);
  assert.equal(ok.status, 0, ok.stderr);
  const written = JSON.parse(fs.readFileSync(path.join(out, 'data.json'), 'utf8'));
  ui.validate(written);
  assert.equal(written.data_kind, 'synthetic');
  assert.deepEqual(written.seasons, ['Sample']);
  assert.equal(written.bar, undefined);
  assert.deepEqual(written.games.map(g => g.game_id), fx.game_ids);
  assert.deepEqual(written.input_files.map(f => f.role).sort(), ['results bundle', 'results bundle checksums', 'runner predictions (Test A)']);
  const game = JSON.parse(fs.readFileSync(path.join(out, 'data', 'games', `${fx.game_ids[0]}.json`), 'utf8'));
  const rows = ui.validateGame(game, written.games[0]).possessions;
  assert.ok(rows.every(p => p.period === null && p.clock === null && p.foul === null && p.p_model > 0 && p.p_model < 1));
  // Predictions whose sha256 differs from the bundle's record, and a bundle whose results.json was edited, are refused.
  const wrong = exporter(['--results-bundle', fx.bundle, '--predictions', `Test A=${fx.predictions['Test B']}`, '--output', path.join(dir, 'wrong')]);
  assert.equal(wrong.status, 2); assert.match(wrong.stderr, /differs from the bundle's record/);
  const results = path.join(fx.bundle, 'results.json');
  fs.writeFileSync(results, fs.readFileSync(results, 'utf8').replace('"useful"', '"unsupported"'));
  const tampered = exporter(['--results-bundle', fx.bundle, '--predictions', `Test A=${fx.predictions['Test A']}`, '--output', path.join(dir, 'tampered')]);
  assert.equal(tampered.status, 2); assert.match(tampered.stderr, /does not match SHA256SUMS/);
  assert.equal(fs.existsSync(path.join(dir, 'tampered')), false);
}));

test('exporter bar rules mirror the page: withheld seasons, reasons and decisions', {skip: skipPython}, () => {
  const code = `
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("exporter", sys.argv[1]); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
study = {"spec_id": "foul-predictor-v1", "spec_sha256": "a" * 64, "freeze_tag": None, "status": "prospective-evaluation"}
def run(row, decision):
    summary = {"study": study, "bar": {"threshold_mcfadden": 0.02, "decision": decision, "seasons": [{"season": "2026-27", **row}]},
               "models": [], "importance": [], "calibration": [], "games": []}
    try:
        m.validate_summary(summary, ["2026-27"], "study"); return "ok"
    except m.ExportRefused as exc:
        return "refused: " + str(exc)
out = {
  "withheld": run({"mcfadden": 0.012, "withheld": "row-set difference"}, "withheld"),
  "state_beside_withheld": run({"withheld": "row-set difference"}, "not_confirmed"),
  "withheld_without_reason": run({"withheld": " "}, "withheld"),
  "withheld_with_numbers": run({"withheld": "x", "delta_logloss_ci95": [-0.002, -0.001]}, "withheld"),
  "withheld_without_withheld_season": run({"mcfadden": 0.03, "delta_logloss": -0.003, "delta_logloss_ci95": [-0.004, -0.002]}, "withheld"),
  "confirmed": run({"mcfadden": 0.03, "delta_logloss": -0.003, "delta_logloss_ci95": [-0.004, -0.002]}, "prospectively_confirmed"),
  "decision": m.bar_decision({"threshold_mcfadden": 0.02, "seasons": [{"season": "2024-25", "withheld": "r"}, {"season": "2025-26"}]}),
  "groups": list(m.GROUPS),
}
print(json.dumps(out))`;
  const run = spawnSync(PYTHON, ['-c', code, SCRIPT], {encoding: 'utf8'});
  assert.equal(run.status, 0, run.stderr);
  const out = JSON.parse(run.stdout);
  assert.equal(out.withheld, 'ok');
  assert.equal(out.confirmed, 'ok');
  assert.match(out.state_beside_withheld, /^refused: .*does not follow/);
  assert.match(out.withheld_without_reason, /^refused: .*withheld/);
  assert.match(out.withheld_with_numbers, /^refused: .*carries no comparison numbers/);
  assert.match(out.withheld_without_withheld_season, /^refused: .*does not follow/);
  assert.equal(out.decision, 'withheld');
  assert.deepEqual(out.groups, ui.CONTRACT.main_groups);
});

test('lock check: allowlist first, foul_lock when present, protected seasons refused without it', {skip: skipPython}, () => {
  const code = `
import importlib.util, json, sys, types
spec = importlib.util.spec_from_file_location("exporter", sys.argv[1]); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
out = {}
def attempt(name, *args, **kw):
    try: out[name] = m.check_lock(*args, **kw)
    except m.ExportRefused as exc: out[name] = "refused: " + str(exc)
attempt("fallback_dev", ["2021-22"], ["2021-22"], lock_module=None)
attempt("fallback_protected", ["2024-25"], ["2024-25"], lock_module=None)
attempt("not_listed", ["2020-21"], ["2021-22"], lock_module=None)
class Locked(Exception): pass
def refuse(seasons): raise Locked("phase 1: locked")
attempt("lock_refuses", ["2023-24"], ["2023-24"], lock_module=types.SimpleNamespace(summarize_guard=refuse))
attempt("lock_allows", ["2024-25"], ["2024-25"], lock_module=types.SimpleNamespace(summarize_guard=lambda s: types.SimpleNamespace(state={"lock_version": "foul-outcome-lock-v1", "phase_in_force": None, "locked_seasons": []})))
print(json.dumps(out))`;
  const run = spawnSync(PYTHON, ['-c', code, SCRIPT], {encoding: 'utf8'});
  assert.equal(run.status, 0, run.stderr);
  const out = JSON.parse(run.stdout);
  assert.equal(out.fallback_dev.method, 'allowlist');
  assert.match(out.fallback_protected, /^refused: .*foul_lock is not importable/);
  assert.match(out.not_listed, /^refused: .*not in the allowlist/);
  assert.match(out.lock_refuses, /^refused: outcome lock refused \['2023-24'\]: phase 1: locked/);
  assert.equal(out.lock_allows.method, 'foul_lock');
  assert.deepEqual(out.lock_allows.locked_seasons, []);
});
