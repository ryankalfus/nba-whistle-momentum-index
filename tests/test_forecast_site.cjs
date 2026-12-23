/* Offline checks of the foul forecast page: trees, features, explanations, links and page wiring. */
const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const PAGE = path.resolve(__dirname, '..', 'forecast');
const Trees = require('../forecast/trees.js');
const Engine = require('../forecast/engine.js');
const Moment = require('../forecast/moment.js');
const read = name => JSON.parse(fs.readFileSync(path.join(PAGE, 'data', name), 'utf8'));
const model = read('model.json'), priors = read('priors.json');
const engine = Engine.create(model, priors);
const near = (a, b, tolerance, note) => assert.ok(Math.abs(a - b) <= tolerance, `${note || ''} ${a} vs ${b}`);
const pack = (Type, values) => Buffer.from(new Type(values).buffer).toString('base64');

// Two small trees over three inputs; the second sends missing values left.
const TINY = {
  format: 'foul-forecast-trees-v1', features: ['a', 'b', 'c'], boosters: 1, init: 0.25, thresholds: [[0.5, 2], [1], [3]],
  tree_splits: pack(Uint8Array, [2, 2]), feature: pack(Uint8Array, [0, 1, 2, 0]), bin: pack(Uint8Array, [0, 0, 0, 1]),
  left: pack(Int8Array, [~0, ~1, 1, ~0]), right: pack(Int8Array, [1, ~2, ~2, ~1]), flags: pack(Uint8Array, [2, 0, 3, 2]),
  leaf: pack(Float32Array, [-1, 0.5, 2, 0.125, -0.25, 1]), count: pack(Uint32Array, [40, 25, 35, 10, 50, 40]),
};
const splits = [[[0, 0.5], [1, 1]], [[2, 3], [0, 2]]];
function byHand([a, b, c]) {
  const first = a <= 0.5 ? -1 : (Number.isNaN(b) ? 0 : b) <= 1 ? 0.5 : 2;
  const second = Number.isNaN(c) || c <= 3 ? (a <= 2 ? 0.125 : -0.25) : 1;
  return 0.25 + first + second;
}

test('tree scores follow thresholds and missing-value directions', () => {
  const head = Trees.loadHead(TINY);
  for (const x of [[0, 0, 0], [0.5, 9, 3], [0.51, 1, 3.01], [NaN, 5, NaN], [1, NaN, 9], [3, 2, 1]]) near(Trees.score(head, x), byHand(x), 1e-6, x);
});

test('contributions equal brute-force path-dependent Shapley values and add up', () => {
  const head = Trees.loadHead(TINY), leaves = [[-1, 0.5, 2], [0.125, -0.25, 1]], counts = [[40, 25, 35], [10, 50, 40]];
  // Expected value of a tree when only the inputs in `set` are known.
  const value = (tree, x, set) => {
    const [leaf, n] = [leaves[tree], counts[tree]], [root, inner] = splits[tree];
    const innerLeaves = tree === 0 ? [1, 2] : [0, 1], outer = tree === 0 ? 0 : 2, total = n[0] + n[1] + n[2];
    const go = ([f, t]) => (Number.isNaN(x[f]) ? tree === 1 && f === 2 : x[f] <= t);
    const [l, r] = innerLeaves, both = n[l] + n[r];
    const inside = set.has(inner[0]) ? leaf[go(inner) ? l : r] : (leaf[l] * n[l] + leaf[r] * n[r]) / both;
    if (!set.has(root[0])) return (inside * both + leaf[outer] * n[outer]) / total;
    return (tree === 0) === go(root) ? leaf[outer] : inside;
  };
  const game = (x, set) => value(0, x, set) + value(1, x, set), others = { 0: [1, 2], 1: [0, 2], 2: [0, 1] };
  for (const x of [[0, 0, 0], [1, 5, 9], [3, 0, 2], [1, 2, NaN]]) {
    const phi = Trees.shap(head, x);
    for (const i of [0, 1, 2]) {
      const [j, k] = others[i], d = set => game(x, new Set([...set, i])) - game(x, new Set(set));
      near(phi[i], d([]) / 3 + d([j]) / 6 + d([k]) / 6 + d([j, k]) / 3, 1e-6, `input ${i} at ${x}`);
    }
    near(phi[0] + phi[1] + phi[2] + head.expected, Trees.score(head, x), 1e-6);
  }
});

const moment = (change = {}) => ({ ...Moment.fromPreset(priors, Moment.PRESETS[1], 'NYK', 'BOS'), ...change });

test('features follow the written definitions', () => {
  const s = moment();
  Object.assign(s.away, { team_fouls: 3, late_team_fouls: 1, counted_fouls: 17, rest_days: 1 });
  Object.assign(s.home, { counted_fouls: 14 });
  s.possessions_so_far = 200;
  s.away.players.forEach((p, i) => { p.pf = [5, 1, 0, 2, 3][i]; });
  const f = engine.features(s);
  const expected = { period: 4, clock: 24, game_seconds_left: 24, offense_margin: 4, offense_home: 1, clock_squared: 576, margin_squared: 16,
    endgame_window: 1, defense_trailing_late: 1, deficit_possessions: 2, foul_up_3: 0, late_close: 1, defense_team_fouls: 3,
    defense_in_penalty: 1, fouls_to_give_defense: 0, defense_last2min_foul: 1, after_timeout: 1, 'prev_end=made_fg': 1,
    'prev_end=missed_fg': 0, def_max_pf: 5, def_sum_pf: 11, def_in_trouble: 1, game_foul_rate_so_far: 31 / 200,
    def_committed_so_far: 17, foul_differential: 3, def_rest_days: 1, def_b2b: 1, off_b2b: 0, playoff: 0, era_2024b: 1 };
  for (const [name, value] of Object.entries(expected)) near(f[name], value, 1e-12, name);
  near(f.possessions_left_est, 24 / 28, 1e-12);
  assert.ok(Number.isNaN(f.playoff_game_number));
  const early = engine.features(moment({ clock: 400 }));
  assert.ok(Number.isNaN(early.possessions_left_est) && early.endgame_window === 0);
  assert.throws(() => engine.features(moment({ prev_end: 'nonsense' })), /Unknown/);
});

test('the matchup is the sum of ten players, two teams and the officials', () => {
  const s = moment({ officials: Object.keys(priors.officials).slice(0, 2).map(Number) });
  const by = (side, i) => s[side].players.reduce((a, p) => a + (p.id === null ? 0 : priors.players[p.id].effect[i]), 0);
  const { parts, total } = Engine.matchup(s, priors);
  near(parts.attackers, by('home', 1), 1e-12);
  near(parts.defenders, by('away', 0), 1e-12);
  near(parts.teams, priors.teams.BOS.off + priors.teams.NYK.def, 1e-12);
  near(parts.officials, s.officials.reduce((a, id) => a + priors.officials[id].effect, 0), 1e-12);
  near(engine.features(s).matchup_effect, total, 1e-12);
  // Unknown people add nothing; an unknown lineup counts as the team's usual one.
  s.home.players[0] = { id: null, name: 'Somebody', pf: 0 };
  s.away.players = null;
  s.officials = [];
  const other = Engine.matchup(s, priors).parts;
  near(other.attackers, by('home', 1), 1e-12);
  near(other.defenders, priors.teams.NYK.def_usual, 1e-12);
  assert.equal(other.officials, 0);
  assert.ok(Number.isNaN(engine.features(s).def_max_pf) && engine.predict(s).p > 0);
  assert.deepEqual(Engine.playerRates(priors, null), Engine.playerRates(priors, 'e0'));
  assert.deepEqual(Engine.playerRates(priors, null), { commit: priors.league.commit, draw: priors.league.draw });
});

test('a more foul-prone matchup never lowers the forecast', () => {
  for (const preset of Moment.PRESETS) {
    const s = Moment.fromPreset(priors, preset, 'NYK', 'BOS'), id = s.home.players[0].id;
    let last = 0;
    for (let shift = -0.1; shift <= 0.1; shift += 0.005) {
      const changed = { ...priors, players: { ...priors.players, [id]: { ...priors.players[id], effect: [shift, shift] } } };
      const { p } = Engine.create(model, changed).predict(s);
      assert.ok(p >= last - 1e-12, preset.name);
      last = p;
    }
  }
});

test('forecasts are probabilities, react to the endgame, and their reasons add up', () => {
  const late = moment(), mid = Moment.fromPreset(priors, Moment.PRESETS[0], 'NYK', 'BOS');
  for (const s of [late, mid]) {
    const { p, shooting_given_foul: q } = engine.predict(s), why = engine.explain(s);
    assert.ok(p > 0.03 && p < 0.97 && q > 0 && q < 1);
    near(why.p, p, 1e-9);
    near(why.average + Object.values(why.groups).reduce((a, b) => a + b, 0), p, 1e-9, 'groups');
    assert.deepEqual(Object.keys(why.groups).sort(), [...Object.keys(Engine.GROUPS), ...Engine.PARTS].sort());
    const { defense, offense } = engine.shares(s);
    near(defense.reduce((a, b) => a + b, 0), 1, 1e-9);
    near(offense.reduce((a, b) => a + b, 0), 1, 1e-9);
  }
  assert.ok(engine.predict(late).p > 2 * engine.predict(mid).p, 'a trailing defense fouls on purpose late');
});

test('every preset, team and official in the data works', () => {
  assert.equal(Object.keys(priors.teams).length, 30);
  for (const code of Object.keys(priors.teams)) {
    const team = priors.teams[code];
    assert.equal(new Set(team.lineup).size, 5, code);
    for (const id of team.lineup) assert.equal(priors.players[id].team, code);
    assert.match(team.color, /^#[0-9a-f]{6}$/);
  }
  for (const preset of Moment.PRESETS) {
    const s = Moment.autofill(Moment.fromPreset(priors, preset, 'LAL', 'DEN'), new Set(Moment.AUTO), id => Engine.playerRates(priors, id));
    assert.ok(engine.predict(s).p > 0);
    for (const side of ['home', 'away']) assert.ok(s[side].counted_fouls >= s[side].team_fouls && s[side].players.every(p => p.pf >= 0 && p.pf <= 5));
  }
  for (const [id, official] of Object.entries(priors.officials)) assert.ok(/^\d+$/.test(id) && official.name && Math.abs(official.effect) < 0.03);
});

test('share links survive a round trip and refuse damaged input', () => {
  const s = moment({ clock: 24.7, officials: Object.keys(priors.officials).slice(0, 3).map(Number) });
  s.home.players[2].pf = 4;
  const auto = new Set(['home.pf', 'possessions_so_far']);
  const back = Moment.decode(Moment.encode(s, auto), priors, Engine.PREV_END);
  assert.deepEqual(back.situation, { ...s, history: [] });
  assert.deepEqual([...back.auto], [...auto]);
  // A dated game keeps the rules of its season; links from before dates were added still open.
  const dated = { ...s, date: '2021-01-15' };
  const open = Moment.decode(Moment.encode(dated, auto), priors, Engine.PREV_END).situation;
  assert.deepEqual(open, { ...dated, history: [] });
  near(engine.predict(open).p, engine.predict(dated).p, 1e-12);
  assert.equal(engine.features(open).era_2022, 0);
  const damage = change => { const raw = JSON.parse(Buffer.from(Moment.encode(s, auto).replace(/-/g, '+').replace(/_/g, '/'), 'base64').toString()); change(raw); return Buffer.from(JSON.stringify(raw)).toString('base64url'); };
  assert.deepEqual(Moment.decode(damage(r => { r.length = 14; }), priors, Engine.PREV_END).situation, { ...s, history: [] });
  for (const change of [r => { r[0] = 9; }, r => { r[4][0] = 'constructor'; }, r => { r[14] = '<b>'; }, r => { r[1] = 99; }, r => { r[2] = 721; }, r => { r[4][0] = '<img>'; }, r => { r[6] = 'x'; }, r => { r[5][0] = r[4][0]; }, r => { r[4][1] = '7<b>'; }, r => { r[4][7].pop(); }]) {
    assert.throws(() => Moment.decode(damage(change), priors, Engine.PREV_END));
  }
  assert.throws(() => Moment.decode('%%%', priors, Engine.PREV_END));
});

test('clock text, clock entry and odds wording', () => {
  assert.equal(Moment.clockText(605), '10:05');
  assert.equal(Moment.clockText(24.7), '24.7');
  assert.equal(Moment.clockText(720), '12:00');
  assert.equal(Moment.parseClock('1:12', 4), 72);
  assert.equal(Moment.parseClock('9.4', 4), 9.4);
  for (const bad of ['', '13:00', '1:75', 'abc', '-5']) assert.equal(Moment.parseClock(bad, 4), null, bad);
  assert.equal(Moment.parseClock('6:00', 5), null);
  for (const [p, words] of [[0.05, '1 in 20'], [0.17, '1 in 6'], [0.25, '1 in 4'], [0.274, '1 in 4'], [0.4, '40 in 100'], [0.747, '75 in 100'], [0.94, '94 in 100'], [0.96, 'More than 9 in 10']]) assert.equal(Moment.oneIn(p), words);
  assert.deepEqual([0.0123, -0.0123, 0.0004, -0.0004].map(Moment.points), ['+1.2', '−1.2', '0.0', '0.0']);
  assert.equal(Moment.lastName('Jaren Jackson Jr.'), 'Jackson');
  assert.equal(Moment.lastName('Shai Gilgeous-Alexander'), 'Gilgeous-Alexander');
  const five = ['Jaren Jackson Jr.', 'GG Jackson', 'Ja Morant', 'Nene'].map(name => ({ name })), short = Moment.shortNames(five);
  assert.deepEqual(five.map(short), ['J. Jackson', 'G. Jackson', 'Morant', 'Nene']);
});

test('edits keep a moment possible', () => {
  const start = Moment.fromPreset(priors, Moment.PRESETS[4], 'NYK', 'BOS');
  const later = Moment.tidy({ ...Moment.copy(start), clock: 360 });
  assert.deepEqual([later.prev_end, later.prev_possession_seconds], ['made_fg', 15]);
  assert.deepEqual([Moment.tidy(Moment.copy(start)).prev_end, start.clock], ['period_start', 720]);
  const back = Moment.tidy(moment({ clock: 720, prev_end: 'missed_fg', prev_possession_seconds: 15 }));
  assert.deepEqual([back.prev_end, back.prev_possession_seconds], ['period_start', null]);
  const swept = moment({ clock: 372, prev_end: 'missed_fg', prev_possession_seconds: 11 });
  const ending = clock => { const s = Moment.tidy(Moment.setClock(swept, clock)); return [s.clock, s.prev_end, s.prev_possession_seconds]; };
  assert.deepEqual([720, 720, 372].map(ending), [[720, 'period_start', null], [720, 'period_start', null], [372, 'missed_fg', 11]]);
  Moment.setEnding(Moment.setClock(swept, 720), 'made_fg');                 // an ending chosen meanwhile stays
  assert.equal(ending(300)[1], 'made_fg');
  const made = Moment.setEnding(Moment.copy(start), 'missed_fg');
  assert.deepEqual([made.clock, made.prev_end, made.prev_possession_seconds], [705, 'missed_fg', 15]);
  const reset = Moment.setEnding(moment(), 'period_start');
  assert.deepEqual([reset.clock, reset.prev_possession_seconds], [720, null]);
  const s = moment({ clock: 90 });
  Object.assign(s.home, { team_fouls: 2, late_team_fouls: 3 });
  assert.equal(Moment.tidy(s).home.late_team_fouls, 2);
  assert.equal(Moment.tidy({ ...s, clock: 500 }).home.late_team_fouls, 0);
  assert.equal(Moment.tidy({ ...moment(), period: 5, clock: 700 }).clock, 300);
});

test('the player who moves the forecast most is the one named', () => {
  const { players } = moment().home, [i, value] = Engine.leading(priors, players, 'off');
  const effects = players.map(p => priors.players[p.id].effect[1]);
  assert.equal(Math.abs(effects[i]), Math.max(...effects.map(Math.abs)));
  near(value, effects[i], 1e-5);
  assert.equal(Engine.leading(priors, null, 'def'), null);
});

test('the page loads only its own files, never asks ESPN on load, and keeps the unseen season untallied', () => {
  const html = fs.readFileSync(path.join(PAGE, 'index.html'), 'utf8'), app = fs.readFileSync(path.join(PAGE, 'app.js'), 'utf8');
  const scripts = [...html.matchAll(/<script src="([^"]+)"/g)].map(m => m[1]);
  assert.deepEqual(scripts, ['trees.js', 'engine.js', 'live.js', 'moment.js', 'court.js', 'charts.js', 'app.js']);
  for (const file of [...scripts, 'styles.css']) assert.ok(fs.existsSync(path.join(PAGE, file)), file);
  assert.match(app, /const UNSEEN_FROM = '2026-10-01';/);
  assert.match(app, /past = game\.date < UNSEEN_FROM/);
  assert.match(app, /foul: result \? Number\(result\.counted > 0\) : null/);
  const start = app.slice(app.indexOf('async function start()'));
  assert.ok(!/fetchScoreboard|gamesOn|drawDay|fetchSummary/.test(start), 'nothing in start() reads a game');
  const ids = [...app.matchAll(/\$\('([\w-]+)'\)/g)].map(m => m[1]).filter(id => id !== 'calibration');
  for (const id of new Set(ids)) assert.ok(html.includes(`id="${id}"`), `#${id} exists`);
});

test('the model and the ratings are the ones recorded in the specification, and hold no 2026-27 game', () => {
  const spec = fs.readFileSync(path.resolve(PAGE, '../docs/FOUL_FORECAST.md'), 'utf8');
  for (const name of ['model.json', 'priors.json']) {
    const digest = crypto.createHash('sha256').update(fs.readFileSync(path.join(PAGE, 'data', name))).digest('hex');
    assert.ok(spec.includes(digest), `${name} (${digest}) is not the recorded file`);
  }
  assert.ok(priors.last_game_date < '2026-10-01');
  assert.equal(model.trained_on, '2020-21 to 2025-26');
});

test('the track record holds two seasons of ten groups', () => {
  const record = read('record.json');
  assert.ok(record.statements.length >= 3 && record.statements.every(t => typeof t === 'string' && !/NaN|undefined/.test(t)));
  assert.deepEqual(record.calibration.map(g => [g.name, g.bins.length]), [['2024–25', 10], ['2025–26', 10]]);
  for (const { bins } of record.calibration) for (const b of bins) assert.ok(b.p > 0 && b.y > 0 && Math.max(b.p, b.y) <= record.axis_max && b.n > 1000);
});

test('replays are complete, from past games, and their stored reasons add up', () => {
  const index = read('replays/index.json');
  assert.ok(index.length >= 5);
  for (const { id, home_score: homeScore } of index) {
    const game = read(`replays/${id}.json`);
    assert.ok(game.date < '2026-10-01' && game.possessions.length > 150 && homeScore > 0, id);
    for (const { situation: s, p, groups, shares, foul, lead } of game.possessions) {
      near(game.average + groups.reduce((a, b) => a + b, 0), p, 2e-4, id);
      assert.ok(foul === 0 || foul === 1);
      for (const [side, name] of [['offense', s.offense], ['defense', s.offense === 'home' ? 'away' : 'home']]) {
        assert.equal(Boolean(shares[side]), Boolean(s[name].players), id);
        const top = lead[side === 'offense' ? 0 : 1];
        assert.ok(s[name].players ? top[0] >= 0 && top[0] < 5 && Math.abs(top[1]) < 0.1 : top === null, id);
        if (s[name].players) {
          for (const [key] of s[name].players) assert.ok(key === null || priors.players[key], `${id}: ${key}`);
          assert.equal(new Set(s[name].players.map(([key]) => game.jerseys[key])).size, 5, `${id}: teammates share a number`);
        }
      }
    }
  }
  // The league's archive names these crews; ESPN listed the alternate before the third official.
  const crew = id => [...read(`replays/${id}.json`).possessions[0].situation.officials].sort((a, b) => a - b).map(key => priors.officials[key].name);
  assert.deepEqual(crew('401871154'), ['Tony Brothers', 'Tyler Ford', 'Jacyn Goble']);
  assert.deepEqual(crew('401871161'), ['Marc Davis', 'Josh Tiven', 'Ray Acosta']);
});
