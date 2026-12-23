/* Foul forecast engine: a possession-start situation in, a foul probability with its reasons out.
   The situation object is described in research/foul_simulator_2026_12_23/CONTRACT.md. Feature definitions are those
   of docs/FOUL_FEATURES.md; tests compare them with the study's own table. Works in browsers and in Node. */
(function (root) {
  'use strict';
  const Trees = typeof module === 'object' && module.exports ? require('./trees.js') : root.ForecastTrees;

  const PREV_END = ['made_fg', 'made_ft_last', 'missed_fg', 'missed_ft_last', 'turnover_live', 'turnover_dead',
    'offensive_foul', 'jump_ball', 'period_start', 'other'];
  const FOUL_TROUBLE = { 1: 2, 2: 3, 3: 4 };                 // personal fouls that count as trouble, by period; then 5
  const LATE = 120, ENDGAME = 180, FOUL_UP_3 = 24, OWN_POSSESSION = 28;
  const TYPICAL_REST = 2, REST_CAP = 7;
  const SPAN = 0.03;                                         // half-width for the matchup slope, foul probability
  const RATES = ['commit', 'draw'];                          // fouls per possession, for who is likely involved
  const PARTS = ['defenders', 'attackers', 'teams', 'officials'];

  const GROUPS = {
    clock_score: ['period', 'clock', 'game_seconds_left', 'is_overtime', 'offense_margin', 'offense_home',
      'clock_squared', 'margin_squared', 'endgame_window', 'defense_trailing_late', 'deficit_possessions',
      'possessions_left_est', 'deficit_vs_time', 'foul_up_3', 'late_close'],
    team_fouls: ['defense_team_fouls', 'offense_team_fouls', 'defense_in_penalty', 'offense_in_penalty',
      'fouls_to_give_defense', 'defense_last2min_foul'],
    start: ['prev_end', 'after_timeout', 'prev_possession_seconds'],
    foul_trouble: ['def_max_pf', 'def_sum_pf', 'def_in_trouble', 'off_max_pf', 'off_in_trouble'],
    game_flow: ['game_possessions_so_far', 'game_foul_rate_so_far', 'def_committed_so_far', 'off_committed_so_far',
      'foul_differential'],
    setting: ['off_rest_days', 'def_rest_days', 'off_season_opener', 'def_season_opener', 'off_b2b', 'def_b2b',
      'playoff', 'playoff_game_number', 'era_2021', 'era_2022', 'era_2024b'],
  };
  const MATCHUP = 'matchup_effect';                          // explained in four parts: PARTS

  const quota = period => period <= 4 ? 4 : 3;
  const sum = list => list.reduce((a, b) => a + b, 0);
  const mean = list => sum(list) / list.length;
  const known = value => value !== null && value !== undefined && !Number.isNaN(value);
  const flag = value => value ? 1 : 0;

  function inPenalty(total, late, clock, period) {
    return flag(total >= quota(period) || (clock <= LATE && late >= 1));
  }

  const row = (table, id) => (known(id) ? table[id] : undefined);

  /* Fouls committed and drawn per possession. Someone without NBA history gets the league average, as in training. */
  function playerRates(priors, id) {
    const rates = (row(priors.players, id) || {}).rates;
    return Object.fromEntries(RATES.map((name, i) => [name, rates ? rates[i] : priors.league[name]]));
  }

  /* What a player adds to the chance of a foul per possession, against an average player: { def, off }. */
  function playerEffect(priors, id) {
    const effect = (row(priors.players, id) || {}).effect;
    return effect ? { def: effect[0], off: effect[1] } : { def: 0, off: 0 };
  }

  /* The player of a five who moves the forecast most: [index, effect], or null for an unknown five. */
  function leading(priors, players, side) {
    if (!players) return null;
    const effects = players.map(p => playerEffect(priors, p.id)[side]);
    const top = effects.reduce((best, v, i) => Math.abs(v) > Math.abs(effects[best]) ? i : best, 0);
    return [top, Number(effects[top].toFixed(5))];
  }

  /* The matchup effect and its parts: both lineups, both teams and the officials. Unknown people add nothing; an unknown
     lineup counts as the team's usual one. */
  function matchup(s, priors) {
    const off = s.offense === 'home' ? s.home : s.away, def = s.offense === 'home' ? s.away : s.home;
    const team = t => priors.teams[t.team] || { def: 0, off: 0, def_usual: 0, off_usual: 0 };
    const lineup = (t, side) => t.players ? sum(t.players.map(p => playerEffect(priors, p.id)[side])) : team(t)[`${side}_usual`];
    const crew = (s.officials || []).map(id => (row(priors.officials, id) || { effect: 0 }).effect);
    const parts = { defenders: lineup(def, 'def'), attackers: lineup(off, 'off'), teams: team(def).def + team(off).off, officials: sum(crew) };
    return { parts, total: sum(PARTS.map(name => parts[name])) };
  }

  function features(s, priors) {
    const offenseHome = s.offense === 'home';
    const off = offenseHome ? s.home : s.away, def = offenseHome ? s.away : s.home;
    const { period, clock } = s;
    const margin = off.score - def.score;
    const window = period >= 4 && clock <= ENDGAME;
    const deficit = Math.ceil(Math.max(margin, 0) / 3);
    const left = window ? clock / OWN_POSSESSION : NaN;
    const defPenalty = inPenalty(def.team_fouls, def.late_team_fouls, clock, period);
    const f = {
      period, clock, game_seconds_left: period <= 4 ? (4 - period) * 720 + clock : clock, is_overtime: flag(period > 4),
      offense_margin: margin, offense_home: flag(offenseHome), clock_squared: clock * clock,
      margin_squared: margin * margin, endgame_window: flag(window), defense_trailing_late: flag(window && margin > 0),
      deficit_possessions: deficit, possessions_left_est: left, deficit_vs_time: deficit - left,
      foul_up_3: flag(period >= 4 && clock <= FOUL_UP_3 && margin === -3),
      late_close: flag(period >= 4 && clock <= LATE && Math.abs(margin) <= 10),
      defense_team_fouls: def.team_fouls, offense_team_fouls: off.team_fouls, defense_in_penalty: defPenalty,
      offense_in_penalty: inPenalty(off.team_fouls, off.late_team_fouls, clock, period),
      fouls_to_give_defense: defPenalty ? 0 : clock <= LATE ? 1 : quota(period) - def.team_fouls,
      defense_last2min_foul: flag(def.late_team_fouls >= 1),
      after_timeout: flag(s.after_timeout),
      prev_possession_seconds: known(s.prev_possession_seconds) ? s.prev_possession_seconds : NaN,
    };
    if (!PREV_END.includes(s.prev_end)) throw new Error(`Unknown previous-possession ending: ${s.prev_end}`);
    PREV_END.forEach(c => { f[`prev_end=${c}`] = flag(c === s.prev_end); });

    const limit = FOUL_TROUBLE[period] || 5;
    for (const [side, team] of [['off', off], ['def', def]]) {
      const players = team.players;
      const max = list => Math.max(...list);
      if (side === 'def') f.def_sum_pf = players ? sum(players.map(p => p.pf || 0)) : NaN;
      f[`${side}_max_pf`] = players ? max(players.map(p => p.pf || 0)) : NaN;
      f[`${side}_in_trouble`] = players ? players.filter(p => (p.pf || 0) >= limit).length : NaN;
      const rest = known(team.rest_days) ? Math.min(team.rest_days, REST_CAP) : team.season_opener ? REST_CAP : TYPICAL_REST;
      f[`${side}_rest_days`] = rest;
      f[`${side}_season_opener`] = flag(team.season_opener);
      f[`${side}_b2b`] = flag(rest === 1);
    }
    const soFar = s.possessions_so_far;
    f.game_possessions_so_far = soFar;
    f.game_foul_rate_so_far = soFar ? (def.counted_fouls + off.counted_fouls) / soFar : NaN;
    f.def_committed_so_far = def.counted_fouls;
    f.off_committed_so_far = off.counted_fouls;
    f.foul_differential = def.counted_fouls - off.counted_fouls;

    f[MATCHUP] = matchup(s, priors).total;
    f.playoff = flag(s.playoff);
    f.playoff_game_number = s.playoff && known(s.playoff_game_number) ? s.playoff_game_number : NaN;
    const date = s.date || '9999';                           // no date = now, after every rule-era change in the study
    f.era_2021 = flag(date >= '2021-10');
    f.era_2022 = flag(date >= '2022-10');
    f.era_2024b = flag(date >= '2024-02-01');
    return f;
  }

  const groupOf = (() => {
    const map = {};
    for (const [group, names] of Object.entries(GROUPS)) for (const name of names) map[name] = group;
    return name => map[name.split('=')[0]];
  })();

  function create(modelJson, priors) {
    const heads = {};
    for (const [name, json] of Object.entries(modelJson.heads)) heads[name] = Trees.loadHead(json);
    const vector = (head, f) => Float64Array.from(head.features, name => {
      if (!(name in f)) throw new Error(`The engine does not compute the model input ${name}`);
      return f[name];
    });
    const probability = (name, f) => Trees.sigmoid(Trees.score(heads[name], vector(heads[name], f)));

    /* Probability of at least one called defensive foul, and of each kind. */
    function predict(s) {
      const f = features(s, priors);
      const out = { p: probability('any', f) };
      for (const name of Object.keys(heads)) if (name !== 'any') out[name] = probability(name, f);
      return out;
    }

    /* Percentage-point contributions by group. They add up exactly to p - average. */
    function explain(s) {
      const f = features(s, priors), head = heads.any, x = vector(head, f);
      const phi = Trees.shap(head, x);
      const z = head.expected + sum(Array.from(phi));
      const p = Trees.sigmoid(z), average = Trees.sigmoid(head.expected);
      const slope = Math.abs(z - head.expected) < 1e-9 ? p * (1 - p) : (p - average) / (z - head.expected);
      const groups = {}, inputs = {};
      head.features.forEach((name, i) => {
        if (name === MATCHUP) { Object.assign(groups, splitMatchup(s, head, x, i, phi[i] * slope)); return; }
        const group = groupOf(name);
        if (!group) throw new Error(`No explanation group for ${name}`);
        groups[group] = (groups[group] || 0) + phi[i] * slope;
        inputs[name] = phi[i] * slope;
      });
      return { p, average, groups, inputs, features: f };
    }

    /* The matchup effect is a sum, so its contribution divides by part: each part's distance from the average possession,
       at the forecast's local slope, with the small remainder shared in proportion. */
    function splitMatchup(s, head, x, index, contribution) {
      const { parts } = matchup(s, priors), average = modelJson.average_parts, middle = sum(PARTS.map(name => average[name]));
      const at = value => { const v = Float64Array.from(x); v[index] = value; return Trees.sigmoid(Trees.score(head, v)); };
      const slope = (at(middle + SPAN) - at(middle - SPAN)) / (2 * SPAN);
      const share = PARTS.map(name => (parts[name] - average[name]) * slope);
      const size = sum(share.map(Math.abs)), rest = contribution - sum(share);
      return Object.fromEntries(PARTS.map((name, i) => [name, share[i] + rest * (size > 0 ? Math.abs(share[i]) / size : 1 / PARTS.length)]));
    }

    /* If a foul is called: each defender's share of committing it, each attacker's share of drawing it. */
    function shares(s) {
      const offense = s.offense === 'home' ? s.home : s.away, defense = s.offense === 'home' ? s.away : s.home;
      const softmax = (players, rate, w) => {
        if (!players || !w) return null;
        const u = players.map(p => {
          const pf = Math.min(p.pf || 0, 5);
          return w.log_rate * Math.log(playerRates(priors, p.id)[rate]) + (w.pf ? w.pf[pf] : 0);
        });
        const e = u.map(v => Math.exp(v - Math.max(...u))), total = sum(e);
        return e.map(v => v / total);
      };
      return { defense: softmax(defense.players, 'commit', modelJson.shares && modelJson.shares.commit),
        offense: softmax(offense.players, 'draw', modelJson.shares && modelJson.shares.draw) };
    }

    return { predict, explain, shares, features: s => features(s, priors), heads, priors, model: modelJson };
  }

  const api = { create, features, matchup, inPenalty, quota, playerRates, playerEffect, leading, PREV_END, GROUPS, PARTS, RATES, FOUL_TROUBLE };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ForecastEngine = api;
})(typeof self !== 'undefined' ? self : this);
