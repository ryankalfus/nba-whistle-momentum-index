/* Moments: sensible defaults for what the viewer leaves out, ready-made examples, share links and wording. */
(function (root) {
  'use strict';
  const SECONDS_PER_POSSESSION = 14.7;            // both teams, 2023-24 average
  const COUNTED_FOULS_PER_SECOND = 0.0064;        // one team's counted defensive fouls, 2023-24 average
  const PREVIOUS_SECONDS = { made_fg: 15, made_ft_last: 12, missed_fg: 15, missed_ft_last: 12, turnover_live: 14,
    turnover_dead: 14, offensive_foul: 11, jump_ball: 11, period_start: null, other: 2 };
  const ENDINGS = [
    ['made_fg', 'Made shot'], ['missed_fg', 'Missed shot, defensive rebound'], ['made_ft_last', 'Made last free throw'],
    ['missed_ft_last', 'Missed last free throw, rebound'], ['turnover_live', 'Live-ball turnover'],
    ['turnover_dead', 'Dead-ball turnover'], ['offensive_foul', 'Offensive foul'], ['jump_ball', 'Jump ball'],
    ['period_start', 'Start of the period'], ['other', 'Something else']];

  const periodLength = period => period <= 4 ? 720 : 300;
  const other = side => side === 'home' ? 'away' : 'home';
  const elapsed = (period, clock) => period <= 4 ? (period - 1) * 720 + 720 - clock
    : 2880 + (period - 5) * 300 + 300 - clock;
  const copy = value => JSON.parse(JSON.stringify(value));

  /* Fill the fields a person rarely knows. `auto` lists the ones still estimated; editing one removes it. */
  function autofill(s, auto, rates) {
    const t = elapsed(s.period, s.clock), inPeriod = periodLength(s.period) - s.clock;
    if (auto.has('possessions_so_far')) s.possessions_so_far = Math.round(t / SECONDS_PER_POSSESSION);
    if (auto.has('prev_possession_seconds')) {
      const usual = PREVIOUS_SECONDS[s.prev_end];
      s.prev_possession_seconds = usual === null ? null : Math.max(0, Math.min(usual, inPeriod));
    }
    for (const side of ['home', 'away']) {
      const team = s[side];
      if (auto.has(`${side}.late_team_fouls`)) team.late_team_fouls = 0;
      if (auto.has(`${side}.counted_fouls`)) {
        const before = Math.round((t - inPeriod) * COUNTED_FOULS_PER_SECOND);
        team.counted_fouls = before + team.team_fouls;
      }
      if (auto.has(`${side}.pf`) && team.players) {
        const possessions = t / SECONDS_PER_POSSESSION / 2 * 0.72;     // a starter's share of defensive possessions
        for (const p of team.players) p.pf = Math.min(5, Math.round((rates ? rates(p.id).commit : 0.034) * possessions));
      }
    }
    return s;
  }

  /* Keep a moment possible after one thing in it changed. */
  function tidy(s) {
    const length = periodLength(s.period);
    s.clock = Math.min(s.clock, length);
    if (s.prev_end === 'period_start' && s.clock < length) {
      s.prev_end = 'made_fg';
      s.prev_possession_seconds = Math.min(PREVIOUS_SECONDS.made_fg, length - s.clock);
    } else if (s.clock === length && s.prev_end !== 'period_start') setEnding(s, 'period_start');
    for (const team of [s.home, s.away]) team.late_team_fouls = s.clock > 120 ? 0 : Math.min(team.late_team_fouls, team.team_fouls);
    return s;
  }

  /* Another ending of the last possession: a period starts with a full clock, and nothing else does. */
  function setEnding(s, ending) {
    const length = periodLength(s.period);
    if (ending === 'period_start') Object.assign(s, { clock: length, prev_possession_seconds: null });
    else if (s.clock === length) Object.assign(s, { clock: length - PREVIOUS_SECONDS[ending], prev_possession_seconds: PREVIOUS_SECONDS[ending] });
    s.prev_end = ending;
    delete s.replaced;
    return s;
  }

  /* Move the clock. A full clock makes it a period start; the ending that replaces comes back when the clock moves on. */
  function setClock(s, clock) {
    const before = [s.prev_end, s.prev_possession_seconds], replaced = s.replaced;
    s.clock = clock;
    if (clock === periodLength(s.period)) {
      if (s.prev_end !== 'period_start') { setEnding(s, 'period_start'); s.replaced = before; }
    } else if (replaced) {
      [s.prev_end, s.prev_possession_seconds] = replaced;
      delete s.replaced;
    }
    return s;
  }

  function lineup(priors, team) {
    const ids = (priors.teams[team] || {}).lineup || [];
    return ids.length === 5 ? ids.map(id => person(priors, id)) : null;
  }

  function person(priors, id) {
    const row = priors.players[id];
    return { id: /^\d+$/.test(String(id)) ? Number(id) : String(id), name: row ? row.name : `Player ${id}`, pf: 0 };
  }

  const AUTO = ['possessions_so_far', 'prev_possession_seconds', 'home.late_team_fouls', 'away.late_team_fouls',
    'home.counted_fouls', 'away.counted_fouls', 'home.pf', 'away.pf'];

  function blank(priors, away, home) {
    const side = team => ({ team, score: 0, team_fouls: 0, late_team_fouls: 0, counted_fouls: 0,
      players: lineup(priors, team), rest_days: 2, season_opener: 0 });
    return { period: 1, clock: 720, offense: 'home', home: side(home), away: side(away), prev_end: 'period_start',
      after_timeout: 0, prev_possession_seconds: null, possessions_so_far: 0, playoff: 0, playoff_game_number: null,
      officials: [], history: [] };
  }

  /* Example moments, named from the offense's side. Scores and fouls are [away, home]. */
  const PRESETS = [
    { name: 'Tied, middle of the third', period: 3, clock: 372, offense: 'home', score: [68, 68], fouls: [2, 3], prev_end: 'missed_fg' },
    { name: 'Up four, 24 seconds left', period: 4, clock: 24, offense: 'home', score: [104, 108], fouls: [4, 4], prev_end: 'made_fg', timeout: 1 },
    { name: 'Down three, nine seconds left', period: 4, clock: 9, offense: 'away', score: [107, 110], fouls: [3, 4], prev_end: 'made_ft_last', timeout: 1 },
    { name: 'In the bonus, second quarter', period: 2, clock: 360, offense: 'away', score: [41, 39], fouls: [3, 5], prev_end: 'turnover_live' },
    { name: 'Opening possession', period: 1, clock: 720, offense: 'home', score: [0, 0], fouls: [0, 0], prev_end: 'period_start' },
    { name: 'Up 25 in the fourth', period: 4, clock: 400, offense: 'home', score: [78, 103], fouls: [2, 1], prev_end: 'made_fg' },
  ];

  function fromPreset(priors, preset, away, home) {
    const s = blank(priors, away, home);
    Object.assign(s, { period: preset.period, clock: preset.clock, offense: preset.offense, prev_end: preset.prev_end,
      after_timeout: preset.timeout || 0 });
    [s.away.score, s.home.score] = preset.score;
    [s.away.team_fouls, s.home.team_fouls] = preset.fouls;
    return s;
  }

  // ---- words ----
  const clockText = clock => {
    if (clock < 60 && clock % 1) return clock.toFixed(1);
    const whole = Math.floor(clock);
    return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
  };
  function parseClock(text, period) {
    const match = /^\s*(?:(\d{1,2}):)?(\d{1,2}(?:\.\d+)?)\s*$/.exec(text);
    if (!match || (match[1] !== undefined && Number(match[2]) >= 60)) return null;
    const value = Number(match[1] || 0) * 60 + Number(match[2]);
    return value <= periodLength(period) ? value : null;
  }
  const periodText = period => period <= 4 ? `Q${period}` : period === 5 ? 'OT' : `${period - 4}OT`;
  const percent = (p, digits = 0) => `${(100 * p).toFixed(digits)}%`;
  const points = v => {
    const size = Math.abs(100 * v).toFixed(1);
    return size === '0.0' ? size : `${v < 0 ? '−' : '+'}${size}`;
  };
  const dateText = iso => new Date(`${iso}T12:00:00Z`).toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
  function oneIn(p) {
    if (p >= 0.95) return 'More than 9 in 10';
    if (p >= 0.275) return `${Math.round(100 * p)} in 100`;
    return `1 in ${Math.round(1 / p)}`;
  }
  const lastName = name => {
    const parts = name.trim().split(/\s+/);
    if (parts.length > 2 && /^(jr\.?|sr\.?|ii|iii|iv|v)$/i.test(parts[parts.length - 1])) parts.pop();
    return parts.length > 1 ? parts.slice(1).join(' ') : parts[0];
  };

  /* Last names, with the first initial where two of these players share one. */
  function shortNames(players) {
    const last = players.map(p => lastName(p.name));
    return p => { const own = lastName(p.name); return last.filter(n => n === own).length > 1 && own !== p.name ? `${p.name[0]}. ${own}` : own; };
  }

  // ---- share links ----
  const toBase64 = text => (typeof btoa === 'function' ? btoa(unescape(encodeURIComponent(text)))
    : Buffer.from(text, 'utf8').toString('base64')).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  const fromBase64 = text => {
    const plain = text.replace(/-/g, '+').replace(/_/g, '/');
    return typeof atob === 'function' ? decodeURIComponent(escape(atob(plain))) : Buffer.from(plain, 'base64').toString('utf8');
  };

  function encode(s, auto) {
    const side = t => [t.team, t.score, t.team_fouls, t.late_team_fouls, t.counted_fouls, t.rest_days, t.season_opener || 0,
      t.players ? t.players.map(p => [p.id === null ? p.name : p.id, p.pf]) : 0];
    return toBase64(JSON.stringify([1, s.period, s.clock, s.offense === 'home' ? 1 : 0, side(s.away), side(s.home), s.prev_end,
      s.after_timeout, s.prev_possession_seconds, s.possessions_so_far, s.playoff, s.playoff_game_number, s.officials,
      [...auto], s.date || null]));
  }

  const whole = (value, low, high) => {
    if (!Number.isInteger(value) || value < low || value > high) throw new Error('bad number');
    return value;
  };
  function decode(text, priors, endings) {
    const [version, period, clock, home, awaySide, homeSide, prevEnd, timeout, seconds, sofar, playoff, number, crew, auto, date] =
      JSON.parse(fromBase64(text));
    if (version !== 1) throw new Error('unknown link version');
    if (typeof clock !== 'number' || !(clock >= 0 && clock <= periodLength(whole(period, 1, 12)))) throw new Error('bad clock');
    if (!endings.includes(prevEnd)) throw new Error('bad ending');
    const side = ([team, score, fouls, late, counted, rest, opener, players]) => {
      if (!Object.hasOwn(priors.teams, team)) throw new Error('unknown team');
      return { team, score: whole(score, 0, 250), team_fouls: whole(fouls, 0, 30), late_team_fouls: whole(late, 0, 30),
        counted_fouls: whole(counted, 0, 80), rest_days: rest === null ? null : whole(rest, 1, 7), season_opener: opener ? 1 : 0,
        players: players === 0 ? null : players.slice(0, 5).map(([id, pf]) => ({
          ...(priors.players[id] ? person(priors, id) : { id: null, name: String(id).slice(0, 40) }), pf: whole(pf, 0, 6) })) };
    };
    const s = { period, clock, offense: home ? 'home' : 'away', away: side(awaySide), home: side(homeSide), prev_end: prevEnd,
      after_timeout: timeout ? 1 : 0, prev_possession_seconds: seconds === null ? null : Number(seconds),
      possessions_so_far: whole(sofar, 0, 400), playoff: playoff ? 1 : 0,
      playoff_game_number: number === null ? null : whole(number, 1, 7),
      officials: crew.filter(id => priors.officials[id]).slice(0, 3), history: [] };
    if (s.home.team === s.away.team) throw new Error('same team twice');
    for (const t of [s.home, s.away]) if (t.players && t.players.length !== 5) throw new Error('bad lineup');
    if (date) {                                              // a dated game keeps the rules of its season
      if (!/^20\d\d-\d\d-\d\d$/.test(date)) throw new Error('bad date');
      s.date = date;
    }
    return { situation: s, auto: new Set(auto.filter(a => AUTO.includes(a))) };
  }

  const api = { autofill, blank, fromPreset, person, lineup, tidy, setEnding, setClock, shortNames, PRESETS, AUTO, ENDINGS, periodLength, elapsed, other, copy, clockText,
    parseClock, periodText, percent, points, dateText, oneIn, lastName, encode, decode };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ForecastMoment = api;
})(typeof self !== 'undefined' ? self : this);
