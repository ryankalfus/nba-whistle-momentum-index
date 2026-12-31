const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const live = require('../forecast/live.js');

// Two 2023-24 games trimmed by research/foul_simulator_2026_12_23/validate_live.py --fixtures.
const read = (name) => JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures', 'forecast', name), 'utf8'));
const DIRECTORY = read('directory.json');
const OVERTIME = read('double_overtime_401585278.json');
const PLAYOFF = read('playoff_401655122.json');
const cut = (json, plays) => {
  const copy = structuredClone({ ...json, plays: [] });
  copy.header.competitions[0].status.type.state = 'in';
  return { ...copy, plays: json.plays.slice(0, plays) };
};
const after = (json, text, period) => json.plays.findIndex((p) => p.text === text && p.period.number === period) + 1;
const fouls = (players) => Object.fromEntries(players.map((p) => [p.name, p.pf]));

/** A small game of BOS (home, id 1) and WSH (away, id 2): [clock, team, type, text, extra fields]; `at` = seconds of wall clock. */
function game(rows, state = 'in') {
  const five = (team) => ({ team: { id: team }, statistics: [{ names: ['PF'], athletes: [1, 2, 3, 4, 5].map((n) => (
    { athlete: { id: `${team}${n}`, displayName: `Player ${team}${n}` }, starter: true, stats: [] })) }] });
  const plays = rows.map(([clock, team, type, text = type, extra = {}], i) => {
    const { people = [`${team}1`], at, ...fields } = extra;
    return { id: String(i + 1), type: { text: type }, text, team: team && { id: team }, period: { number: 1 },
      clock: { displayValue: clock }, wallclock: at === undefined ? undefined : new Date(at * 1000).toISOString(), shootingPlay: /Shot|Free Throw/.test(type), scoringPlay: / makes /.test(text),
      scoreValue: /Free Throw/.test(type) ? 1 : 2, participants: people.map((id) => ({ athlete: { id } })), ...fields };
  });
  return { header: { id: '9', season: { type: 2 }, competitions: [{ date: '2024-01-02T01:00Z', status: { type: { state } },
    competitors: [['home', '1', 'BOS'], ['away', '2', 'WSH']].map(([homeAway, id, abbreviation]) => (
      { homeAway, team: { id, abbreviation }, record: [{ type: 'total', summary: '3-2' }] })) }] },
  boxscore: { players: [five('1'), five('2')] }, plays };
}
const TIP = ['12:00', '1', 'Jumpball'];
const parse = (rows) => live.parseSummary(game(rows), {});
/** [clock, offense, how the previous possession ended] of every possession. */
const outline = (parsed) => parsed.possessions.map(({ situation: s }) => [s.clock, s.offense, s.prev_end]);

test('the prefix check strips final scores and active flags, preserves its input and refuses invalid probabilities', () => {
  const { replay } = require('../research/foul_simulator_2026_12_23/recheck_prefixes.cjs');
  const fixture = game([TIP, ['11:42', '1', 'Layup Shot', 'A makes layup']], 'post');
  fixture.header.competitions[0].competitors[0].score = '114';
  for (const athlete of fixture.boxscore.players[0].statistics[0].athletes) {
    athlete.active = true;
    athlete.stats = ['5'];
    athlete.starter = false;
  }
  const original = structuredClone(fixture), result = { plays: 0, candidates: 0, status: {}, revised: [] };
  const seen = [];
  replay(fixture, {}, { predict(s) { seen.push(s); return { p: 0.2 }; } }, result);
  assert.equal(result.plays, 2);
  assert.equal(result.candidates, 2);
  assert.equal(seen[0].home.players, null);
  assert.deepEqual(seen.map(s => s.home.score), [0, 2]);
  assert.deepEqual(fixture, original);
  assert.throws(() => replay(fixture, {}, { predict: () => ({ p: NaN }) }, result), assert.AssertionError);
});

test('calendar dates require a valid timestamp and use the Eastern day across the cutoff', () => {
  for (const stamp of [undefined, null, 0, '', 'yesterday', '2024-01-02', '2024-02-31T12:00Z', '2024-01-02T07:00']) {
    assert.equal(live.easternDate(stamp), null);
  }
  assert.equal(live.easternDate('2026-10-01T03:59:59Z'), '2026-09-30');
  assert.equal(live.easternDate('2026-10-01T04:00:00Z'), '2026-10-01');
  assert.equal(live.easternDate('2024-02-29T23:59:00-05:00'), '2024-02-29');
});

test('names match across accents, punctuation, suffixes and hyphens', () => {
  const same = [['Luka Dončić', 'Luka Doncic'], ['P.J. Washington Jr.', 'PJ Washington'], ["De'Aaron  Fox", 'DeAaron Fox'],
    ['Shai Gilgeous-Alexander', 'shai gilgeous alexander'], ['Robert Williams III', 'Robert Williams']];
  for (const [a, b] of same) assert.equal(live.normalizeName(a), live.normalizeName(b));
  assert.notEqual(live.normalizeName('Jalen Williams'), live.normalizeName('Jaylin Williams'));
  assert.equal(live.normalizeName(null), '');
});

test('people are found by ESPN id, then by name and team; unknown ones are reported', () => {
  const directory = { players: { 71: { name: 'Someone Else', team: 'BOS', espn_id: '11' },
    72: { name: 'Player 12', team: 'NYK' }, 73: { name: 'Player 12 Jr.', team: 'BOS' }, 74: { name: 'Player 13', team: null } },
  officials: { 1155: 'JB DeRosa', 203799: 'JB DeRosa', 5: 'Dannica Mosher', 7: 'Same Name', 6: 'Same Name' } };
  const json = game([TIP]);
  json.gameInfo = { officials: ['J.B. DeRosa', 'Dannica Baroody', 'Same Name'].map((fullName) => ({ fullName })) };
  const parsed = live.parseSummary(json, directory);
  assert.deepEqual(parsed.possessions[0].situation.home.players.map((p) => p.id), [71, 73, 74, null, null]);
  assert.deepEqual(parsed.possessions[0].situation.officials, [1155, 5, 7]);
  directory.players.e9 = { name: 'New Player', team: 'BOS', espn_id: '15' };
  assert.equal(live.parseSummary(json, { ...directory }).possessions[0].situation.home.players[4].id, 'e9');
  assert.deepEqual(parsed.unresolved.players.slice(0, 2), ['Player 14', 'Player 15']);
  // Players the archive names only as "C. Jones" are found by initial and last name, on their own team only.
  directory.players[75] = { name: 'P. 14', last_team: 'BOS' };
  directory.players[76] = { name: 'P. 15', last_team: 'NYK' };
  assert.deepEqual(live.parseSummary(json, { ...directory }).possessions[0].situation.home.players.map((p) => p.id), [71, 73, 74, 75, 'e9']);
  json.gameInfo.officials = [{ fullName: 'New Official' }];
  assert.deepEqual(live.parseSummary(json, directory).unresolved.officials, ['New Official']);
});

test('clocks', () => {
  assert.deepEqual(['12:00', '1:05', '58.1', '0.0', ':30', '', null].map(live.clockSeconds), [720, 65, 58.1, 0, null, null, null]);
  const starts = live.parseSummary(OVERTIME, DIRECTORY).possessions.map((p) => p.situation);
  for (const period of [1, 2, 3, 4, 5, 6]) {
    const clocks = starts.filter((s) => s.period === period).map((s) => s.clock);
    assert.equal(clocks[0], period <= 4 ? 720 : 300);
    assert.deepEqual(clocks, [...clocks].sort((a, b) => b - a));
  }
  assert.ok(starts.filter((s) => s.prev_end === 'period_start').every((s) => s.home.team_fouls + s.away.team_fouls === 0));
});

test('free-throw trips', () => {
  const trip = (...rows) => outline(parse([TIP, ['11:40', '2', 'Shooting Foul'], ...rows]));
  const first = [720, 'home', 'period_start'];
  const one = ['11:40', '1', 'Free Throw - 1 of 2', 'A makes free throw 1 of 2'];
  assert.deepEqual(trip(one), [first]);
  assert.deepEqual(trip(one, ['11:40', '1', 'Free Throw - 2 of 2', 'A makes free throw 2 of 2'], ['11:30', '2', 'Jump Shot', 'B misses']),
    [first, [700, 'away', 'made_ft_last']]);
  assert.deepEqual(trip(one, ['11:40', '1', 'Free Throw - 2 of 2', 'A misses free throw 2 of 2'], ['11:38', '1', 'Offensive Rebound'],
    ['11:30', '1', 'Jump Shot', 'A makes layup'], ['11:20', '2', 'Jump Shot', 'B misses']), [first, [690, 'away', 'made_fg']]);
  // An and-one stays in the possession of the shot; a technical free throw leaves the ball where it was.
  const layup = [TIP, ['11:40', '1', 'Layup Shot', 'A makes layup'], ['11:40', '2', 'Shooting Foul']];
  const andOne = parse([...layup, ['11:40', '1', 'Free Throw - 1 of 1', 'A makes free throw 1 of 1'],
    ['11:30', '2', 'Jump Shot', 'B misses']]);
  assert.equal(parse(layup).current_status, 'in_progress');
  assert.deepEqual(outline(andOne), [first, [700, 'away', 'made_ft_last']]);
  assert.deepEqual([andOne.possessions[1].situation.home.score, andOne.possessions[1].situation.history[0].shooting], [3, 1]);
  assert.deepEqual(outline(parse([TIP, ['11:40', '1', 'Technical Foul'],
    ['11:40', '2', 'Free Throw - Technical', 'B makes technical free throw'], ['11:30', '1', 'Jump Shot', 'A misses']])), [first]);
});

test('which fouls count', () => {
  const parsed = parse([TIP, ['11:50', '2', 'Personal Foul'], ['11:45', '2', 'Loose Ball Foul'], ['11:40', '1', 'Offensive Foul'],
    ['11:40', '1', 'Offensive Foul Turnover'], ['11:40', '2', 'Technical Foul'], ['11:20', '1', 'Personal Take Foul']]);
  assert.deepEqual(outline(parsed), [[720, 'home', 'period_start'], [700, 'away', 'offensive_foul']]);
  const { home, away, history } = parse([TIP, ['11:50', '2', 'Personal Foul'], ['11:45', '2', 'Loose Ball Foul'],
    ['11:40', '1', 'Offensive Foul']]).current;
  assert.deepEqual([home.team_fouls, home.counted_fouls, away.team_fouls, away.counted_fouls], [0, 0, 2, 2]);
  assert.deepEqual([fouls(home.players)['Player 11'], fouls(away.players)['Player 21']], [1, 2]);
  assert.deepEqual([history[0].counted, history[0].nonshooting, history[0].shooting], [2, 2, 0]);
  // Fouls at 2:00 and later are last-two-minutes fouls; the foul that starts a possession is not in its own state.
  const late = parse([TIP, ['2:01', '2', 'Personal Foul'], ['2:00', '2', 'Personal Foul'], ['1:50', '1', 'Traveling'], ['1:40', '1', 'Personal Foul']]);
  const last = late.possessions.at(-1).situation;
  assert.deepEqual([last.away.team_fouls, last.away.late_team_fouls], [2, 1]);
  assert.deepEqual([last.offense, last.home.team_fouls, last.home.counted_fouls, last.home.players[0].pf], ['away', 0, 0, 0]);
});

test('a steal starts the next possession on the same play', () => {
  const parsed = parse([TIP, ['11:40', '1', 'Bad Pass\nTurnover', 'A bad pass (B steals)', { people: ['11', '21'] }]]);
  assert.deepEqual(outline(parsed), [[720, 'home', 'period_start'], [700, 'away', 'turnover_live']]);
  assert.equal(parsed.current_status, 'in_progress');
});

test('a reviewed offensive goaltend can leave the earlier rebound a second after the turnover', () => {
  // Reduced from the overtime review in the 2023-24 validation sample. The two clocks disagree.
  const prefix = [TIP, ['25.1', null, 'Ref-Initiated Review (Stands)', 'Review', { at: 51 }],
    ['25.1', '1', 'Offensive Goaltending Turnover', 'A offensive goaltending turnover', { at: 31 }]];
  const rebound = (at, people = ['11']) => ['24.1', '1', 'Offensive Rebound', 'A offensive rebound', { people, at }];
  const expected = parse(prefix);
  assert.equal(expected.current.offense, 'away');
  const reviewed = parse([...prefix, rebound(12)]);
  assert.deepEqual(reviewed.current, expected.current);
  assert.equal(reviewed.possessions.length, 1);
  assert.deepEqual(outline(parse([...prefix, rebound(12), ['11.1', '1', 'Shooting Foul']])),
    [[720, 'home', 'period_start'], [25.1, 'away', 'turnover_dead']]);
  for (const later of [rebound(32), rebound(30), rebound(undefined), rebound(12, ['12'])]) {
    assert.equal(parse([...prefix, later]).possessions.length, 2);
  }
});

test('an in-bounds bad pass or lost ball is a live turnover even without a credited steal', () => {
  const ending = (type) => parse([TIP, ['11:40', '1', type, 'A turnover'], ['11:30', '2', 'Jump Shot', 'B misses']]).possessions.at(-1).situation.prev_end;
  for (const type of ['Bad Pass\nTurnover', 'Lost Ball Turnover']) assert.equal(ending(type), 'turnover_live', type);
  for (const type of ['Out of Bounds - Bad Pass Turnover', 'Out of Bounds - Lost Ball Turnover', 'Traveling']) assert.equal(ending(type), 'turnover_dead', type);
  assert.equal(ending('Offensive Foul Turnover'), 'offensive_foul');
});

test('each possession lists the calls against its defense', () => {
  const calls = parse([TIP, ['11:50', '2', 'Personal Foul', 'B personal foul'], ['11:45', '2', 'Shooting Foul', 'C shooting foul'],
    ['11:40', '1', 'Offensive Foul', 'A charge'], ['11:20', '1', 'Personal Foul', 'D personal foul']]).possessions.map((p) => p.calls);
  assert.deepEqual(calls, [['B personal foul', 'C shooting foul'], ['D personal foul']]);
});

const FREE = (clock, team, trip, extra) => [clock, team, `Free Throw - ${trip}`, `A makes free throw ${trip}`, extra];
const five = (side) => side.players && side.players.map((p) => p.name.slice(-2)).sort().join(' ');

test('a play edited after a review goes back to its own time', () => {
  const parsed = parse([TIP, ['11:50', '1', 'Jump Shot', 'A makes layup', { at: 0 }], ['11:40', '1', 'Full Timeout', 'Timeout', { at: 40 }],
    ['11:40', '2', 'Substitution', 'C enters the game for B', { people: ['26', '21'], at: 41 }],
    ['11:40', '2', 'Jump Shot', 'B misses', { at: 10 }], ['11:40', '1', 'Defensive Rebound', 'Defensive Rebound', { at: 11 }]]);
  assert.deepEqual(outline(parsed), [[720, 'home', 'period_start'], [710, 'away', 'made_fg'], [700, 'home', 'missed_fg']]);
  assert.deepEqual(parsed.possessions.map((p) => p.situation.after_timeout), [0, 0, 0]);
  assert.equal(five(parsed.possessions[2].situation.away), '21 22 23 24 25');
  // A second or two is noise: this turnover follows its rebound.
  assert.deepEqual(outline(parse([TIP, ['11:40', '1', 'Jump Shot', 'A misses', { at: 0 }], ['11:38', '2', 'Defensive Rebound', '', { at: 3 }],
    ['11:38', '2', 'Bad Pass\nTurnover', 'B bad pass (A steals)', { people: ['21', '11'], at: 1 }]])),
  [[720, 'home', 'period_start'], [700, 'away', 'missed_fg'], [698, 'home', 'turnover_live']]);
  // A turnover whose time falls between two free throws did not split the trip.
  assert.deepEqual(outline(parse([TIP, ['11:40', '2', 'Shooting Foul', '', { at: 0 }], FREE('11:40', '1', '1 of 2', { at: 24 }),
    ['11:40', '2', 'Substitution', 'C enters the game for B', { people: ['26', '22'], at: 40 }], FREE('11:40', '1', '2 of 2', { at: 49 }),
    ['11:40', '2', 'Bad Pass\nTurnover', 'B bad pass (A steals)', { people: ['21', '11'], at: 25 }]])),
  [[720, 'home', 'period_start'], [700, 'away', 'made_ft_last'], [700, 'home', 'turnover_live']]);
});

test('an and-one foul listed after its free throw, with an earlier foul in the possession', () => {
  const { possessions, current } = parse([TIP, ['11:50', '2', 'Personal Foul'], ['11:40', '1', 'Layup Shot', 'A makes layup'],
    FREE('11:40', '1', '1 of 1'), ['11:40', '2', 'Shooting Foul']]);
  assert.equal(possessions.length, 1);
  assert.deepEqual([current.offense, current.away.team_fouls, current.history[0].counted, current.history[0].shooting], ['away', 2, 2, 1]);
});

test('a flagrant by the offense ends its possession once and leaves the ball with the other side', () => {
  const rows = [TIP, ['11:40', '1', 'Flagrant Foul Type 1'], ['11:40', '1', 'Offensive Foul Turnover']];
  const { current, current_status: status } = parse(rows);
  assert.deepEqual([status, current.offense, current.prev_end], ['next', 'away', 'offensive_foul']);
  assert.deepEqual([current.home.team_fouls, current.home.counted_fouls, current.home.players[0].pf], [1, 0, 1]);
  const after = parse([...rows, FREE('11:40', '2', 'Flagrant 1 of 2'), FREE('11:40', '2', 'Flagrant 2 of 2')]);
  assert.deepEqual(outline(after), [[720, 'home', 'period_start'], [700, 'away', 'offensive_foul']]);
  assert.deepEqual([after.current_status, after.current.home.team_fouls], ['in_progress', 1]);
});

test('technical free throws labelled as a trip of their own do not end the possession', () => {
  const parsed = parse([TIP, ['11:40', '2', 'Shooting Foul'], FREE('11:40', '1', '1 of 1'), FREE('11:40', '1', '1 of 2'), FREE('11:40', '1', '2 of 2')]);
  assert.deepEqual([parsed.possessions.length, parsed.current.offense, parsed.current.home.score], [1, 'away', 3]);
});

test('a basket ESPN never listed is added when the scoreboard and the last play agree on it', () => {
  // Boston's three at 11:20 is not in the plays; the running score [home, away] of the later plays has it.
  const rows = [['12:00', '1', 'Jumpball', 'Jumpball', [0, 0]], ['11:40', '2', 'Jump Shot', 'B makes jumper', [0, 2]],
    ['11:00', '2', 'Jump Shot', 'B misses', [3, 2]], ['10:58', '1', 'Defensive Rebound', 'A rebound', [3, 2]],
    ['10:40', '1', 'Jump Shot', 'A makes jumper', [5, 2]]];
  const read = (homeScore, awayScore, change = {}) => {
    const json = game(rows.map(([clock, team, type, text, [home, away]], i) => (
      [clock, team, type, text, { homeScore: home, awayScore: away, ...change[i] }])));
    json.header.competitions[0].competitors.forEach((c, i) => { c.score = String([homeScore, awayScore][i]); });
    const { possessions, current, warnings } = live.parseSummary(json, {});
    return { scores: [...possessions.map((p) => p.situation), current].map((s) => [s.home.score, s.away.score]),
      warnings: warnings.filter((w) => /points|score/.test(w)) };
  };
  // The state at 11:00 already holds the points.
  assert.deepEqual(read(5, 2), { scores: [[0, 0], [0, 0], [3, 2], [3, 2], [5, 2]],
    warnings: ['home points missing from the plays: 3 added before "B misses"'] });
  // A stale running score alone changes nothing, nor does a scoreboard that is ahead of the plays.
  assert.deepEqual(read(2, 2), { scores: [[0, 0], [0, 0], [0, 2], [0, 2], [2, 2]], warnings: [] });
  assert.deepEqual(read(7, 2), { scores: [[0, 0], [0, 0], [0, 2], [0, 2], [2, 2]], warnings: ['home score differs from the scoreboard'] });
  assert.deepEqual(read(5, 2, { 4: { homeScore: 2 } }).scores.at(-1), [2, 2]);
});

test('a held ball and the turnover that caused it are one change of possession', () => {
  const jump = ['11:40', '2', 'Jumpball', 'A vs. B (C gains possession)', { people: ['11', '21', '22'] }];
  const lost = (clock, player) => [clock, '1', 'Lost Ball Turnover', 'A lost ball turnover (B steals)', { people: [player, '21'] }];
  assert.deepEqual(outline(parse([TIP, jump, lost('11:39', '11')])), [[720, 'home', 'period_start'], [720, 'away', 'jump_ball']]);
  assert.deepEqual(outline(parse([TIP, jump, lost('11:40', '12')])), [[720, 'home', 'period_start'], [700, 'away', 'turnover_live']]);
});

test('"No Turnover" ends a possession only for the side with the ball', () => {
  const none = ['11:40', '1', 'No Turnover', 'A turnover'];
  assert.deepEqual([parse([TIP, none]).current.offense, parse([TIP, none]).current.prev_end], ['away', 'turnover_dead']);
  const rebounded = parse([TIP, ['11:42', '1', 'Jump Shot', 'A misses'], ['11:40', '2', 'Defensive Rebound'], ['11:40', '1', 'Loose Ball Foul'], none]);
  assert.deepEqual([rebounded.possessions.length, rebounded.current_status, rebounded.current.offense], [2, 'in_progress', 'away']);
});

test('a missing substitution: the lineup is unknown, then found again', () => {
  const act = (clock, player) => [clock, '1', 'Offensive Rebound', '', { people: [player] }];
  const enters = (clock, entering, leaving) => [clock, '1', 'Substitution', 'A enters the game for B', { people: [entering, leaving] }];
  const end = ['10:00', '1', 'Jump Shot', 'A makes layup', { people: ['13'] }];
  const shown = (...rows) => {
    const { current, warnings } = parse([TIP, ...rows, end]);
    return [five(current.home), warnings.some((w) => /^substitution (missing|does not fit)/.test(w))];
  };
  assert.deepEqual(shown(), ['11 12 13 14 15', false]);
  // 16 is on the floor without a substitution: one of six is off it until five have been seen since.
  assert.deepEqual(shown(act('11:40', '16')), [null, true]);
  assert.deepEqual(shown(act('11:40', '16'), act('11:30', '12'), act('11:20', '14'), act('11:10', '15')), ['12 13 14 15 16', true]);
  // 11 left unseen for 16 and comes back for 12: four known players until 16 acts.
  assert.deepEqual(shown(enters('11:30', '11', '12')), [null, true]);
  assert.deepEqual(shown(enters('11:30', '11', '12'), act('11:20', '16')), ['11 13 14 15 16', true]);
  // A play listed after the player's own substitution is not a sixth player.
  assert.deepEqual(shown(enters('11:40', '16', '11'), act('11:40', '11')), ['12 13 14 15 16', false]);
});

test('without a box score the lineup is found from the plays and names come from the directory', () => {
  const json = game([TIP, ...['11', '12', '13', '14', '15'].map((id, i) => [`11:${50 - i}`, '1', 'Offensive Rebound', '', { people: [id] }]),
    ['11:30', '1', 'Jump Shot', 'A makes layup']]);
  json.boxscore = {};
  const { current, unresolved } = live.parseSummary(json, { players: { 71: { name: 'First Player', espn_id: '11' } } });
  assert.deepEqual([current.home.players[0], current.away.players], [{ id: 71, name: 'First Player', pf: 0 }, null]);
  assert.deepEqual(unresolved.players, ['ESPN 12', 'ESPN 13', 'ESPN 14', 'ESPN 15']);
});

test('players carry the jersey number of that game when the feed gives one', () => {
  const json = game([TIP, ['11:30', '1', 'Jump Shot', 'A makes layup']]);
  json.boxscore.players[0].statistics[0].athletes[0].athlete.jersey = '00';
  const [first, second] = live.parseSummary(json, {}).current.home.players;
  assert.deepEqual([first.jersey, 'jersey' in second], ['00', false]);
});

test('hand-checked possessions of the double-overtime game', () => {
  const { possessions, date, home, away, officials, unresolved, current, current_status } = live.parseSummary(OVERTIME, DIRECTORY);
  assert.deepEqual([date, home.tricode, away.tricode, possessions.length], ['2024-01-27', 'GSW', 'LAL', 251]);
  assert.deepEqual(officials.map((o) => o.name), ['Derek Richardson', 'John Goble', 'Mitchell Ervin']);
  assert.deepEqual([unresolved, current, current_status], [{ players: [], officials: [] }, null, 'over']);
  assert.deepEqual(outline({ possessions: possessions.slice(0, 7) }), [
    [720, 'away', 'period_start'], [697, 'home', 'made_fg'], [687, 'away', 'made_fg'], [657, 'home', 'made_fg'],
    [648, 'away', 'turnover_dead'], [636, 'home', 'missed_fg'], [629, 'away', 'missed_ft_last']]);
  const seventh = possessions[6].situation;
  assert.deepEqual([seventh.home.score, seventh.away.score, seventh.home.team_fouls, seventh.away.team_fouls], [3, 4, 1, 1]);
  assert.deepEqual([fouls(seventh.home.players)['Klay Thompson'], fouls(seventh.away.players)['Anthony Davis']], [1, 1]);
  assert.deepEqual([seventh.playoff, seventh.playoff_game_number, seventh.home.season_opener], [0, null, 0]);

  // Down three with 11 seconds left in the first overtime, after a take foul, two free throws and a timeout.
  const { situation, start_text: text } = possessions.find((p) => p.situation.period === 5 && p.situation.clock === 11);
  assert.match(text, /^Klay Thompson makes 25-foot three/);
  assert.deepEqual([situation.offense, situation.home.score, situation.away.score], ['home', 127, 130]);
  assert.deepEqual([situation.home.team_fouls, situation.home.late_team_fouls, situation.away.team_fouls], [2, 2, 0]);
  assert.deepEqual([situation.prev_end, situation.after_timeout, situation.prev_possession_seconds], ['made_ft_last', 1, 4]);
  assert.deepEqual(situation.history.at(-1),
    { offense: 'away', period: 5, clock: 15, counted: 1, shooting: 0, nonshooting: 1, take: 1, prev_end: 'missed_fg' });
});

test('hand-checked possessions of the playoff game', () => {
  const { possessions, officials, warnings } = live.parseSummary(PLAYOFF, DIRECTORY);
  assert.equal(officials.length, 3);
  assert.deepEqual(warnings, ['four officials listed, alternate not marked: first three used']);
  const start = (clock) => possessions.map((p) => p.situation).find((s) => s.period === 4 && s.clock === clock);
  // Banchero's layup with a foul at 3:05: one possession with one shooting foul, then the missed free throw is rebounded.
  assert.deepEqual([start(185).offense, start(185).prev_end, start(185).prev_possession_seconds], ['away', 'missed_ft_last', 8]);
  assert.deepEqual([start(185).history.at(-1).counted, start(185).history.at(-1).shooting], [1, 1]);
  // Cleveland down five after Okoro's take foul, a split pair, a timeout and Morris for Okoro.
  const late = start(17.1);
  assert.deepEqual([late.offense, late.home.score, late.away.score, late.after_timeout], ['away', 101, 96, 1]);
  assert.deepEqual([late.home.team_fouls, late.home.late_team_fouls, late.away.team_fouls, late.away.late_team_fouls], [3, 1, 8, 3]);
  assert.deepEqual(fouls(late.away.players),
    { 'Donovan Mitchell': 4, 'Darius Garland': 2, 'Evan Mobley': 4, 'Max Strus': 1, 'Marcus Morris Sr.': 3 });
  assert.deepEqual([late.playoff, late.playoff_game_number, late.home.rest_days, late.away.rest_days], [1, 6, 3, 3]);
  assert.equal(late.history.length, late.possessions_so_far);
});

for (const [name, json] of [['double-overtime', OVERTIME], ['playoff', PLAYOFF]]) {
  test(`the ${name} game cut after any play: no error, same earlier possessions`, () => {
    // `calls` grows while a possession lasts, so it is left out.
    const text = ({ situation: { history, ...rest }, calls, ...start }) => JSON.stringify([rest, start]);
    const full = live.parseSummary(json, DIRECTORY).possessions, whole = full.map(text);
    let count = 0;
    for (let plays = 0; plays <= json.plays.length; plays += 1) {
      const { possessions, current, current_status: status } = live.parseSummary(cut(json, plays), DIRECTORY);
      possessions.forEach((p, i) => assert.equal(text(p), whole[i], `possession ${i} after ${plays} plays`));
      assert.deepEqual(possessions.at(-1)?.situation.history, full[possessions.length - 1]?.situation.history);
      assert.ok(possessions.length >= count);
      count = possessions.length;
      if (status !== 'over') {
        assert.equal(current.possessions_so_far, status === 'in_progress' ? count - 1 : count);
        assert.deepEqual([current.home.players.length, current.away.players.length], [5, 5]);
      }
    }
    assert.equal(count, whole.length);
  });
}

/** Live games: the state shown just before a possession's first play is the state that possession starts with. */
for (const [name, json, edited] of [['double-overtime', OVERTIME, 0], ['playoff', PLAYOFF, 1]]) {
  for (const box of ['full', 'stale', 'missing']) {
    test(`the ${name} game live with a ${box} box score: the next possession is known before it starts`, () => {
      const bare = structuredClone({ ...json, plays: [] }), text = ({ history, ...rest }) => JSON.stringify([rest, history.length]);
      if (box === 'missing') bare.boxscore = {};
      if (box === 'stale') for (const team of bare.boxscore.players) for (const row of team.statistics[0].athletes) Object.assign(row, { active: row.starter, stats: [] });
      const full = live.parseSummary({ ...bare, plays: json.plays }, DIRECTORY).possessions, wrong = [];
      let checked = 0;
      full.forEach((p, k) => {
        if (k && full[k - 1].start_play_id === p.start_play_id) return;   // the play that ends a possession in a steal
        const parsed = live.parseSummary(cut({ ...bare, plays: json.plays }, json.plays.findIndex((q) => q.id === p.start_play_id)), DIRECTORY);
        if (parsed.current_status !== 'next') return;
        checked += 1;
        if (text(parsed.current) !== text(p.situation)) wrong.push(p.start_text);
      });
      assert.ok(checked > 80);
      // In the playoff game one turnover was edited after a review and is listed after the substitution that followed it.
      assert.deepEqual(wrong, edited ? ['Franz Wagner out of bounds lost ball turnover'] : []);
    });
  }
}

test('the state between possessions and between periods', () => {
  const at = (plays) => live.parseSummary(cut(OVERTIME, plays), DIRECTORY);
  const made = at(after(OVERTIME, 'Anthony Davis makes dunk', 1));
  assert.deepEqual([made.current_status, made.current.offense, made.current.clock, made.current.prev_end], ['next', 'home', 697, 'made_fg']);
  assert.deepEqual([at(0).current_status, at(0).current.clock, at(0).current.home.players.length], ['offense_unknown', 720, 5]);
  // The Lakers won the tip: Golden State starts the 2nd and 3rd, the Lakers the 4th; an overtime starts with a tip.
  const ends = [1, 2, 3, 4].map((period) => at(OVERTIME.plays.findLastIndex((p) => p.period.number === period) + 1));
  assert.deepEqual(ends.map((g) => g.current_status), ['next', 'next', 'next', 'offense_unknown']);
  assert.deepEqual(ends.map((g) => [g.current.period, g.current.clock]), [[2, 720], [3, 720], [4, 720], [5, 300]]);
  assert.deepEqual(ends.slice(0, 3).map((g) => g.current.offense), ['home', 'home', 'away']);
  assert.ok(ends.every((g) => g.current.home.team_fouls === 0 && g.current.prev_end === 'period_start'));
});

test('a possession that ends with no time left ends the period, before ESPN lists its end', () => {
  const at = (period, clock, team, type, text) => [clock, team, type, text, { period: { number: period } }];
  const state = (rows) => {
    const { current_status: status, current } = parse(rows);
    return [status, current && [current.period, current.clock, current.offense, current.prev_end]];
  };
  // A basket at the buzzer of the 1st: the next possession is the 2nd quarter's first, not one at 0.0.
  const first = [TIP, at(1, '0.0', '1', 'Layup Shot', 'A makes layup')];
  assert.deepEqual(state(first), ['next', [2, 720, 'away', 'period_start']]);
  assert.deepEqual(state([...first, at(1, '0.0', null, 'End Period', 'End of the 1st Quarter')]), state(first));
  // A review of it changes nothing; an and-one foul at the buzzer still gives the free throws to the shooter.
  assert.deepEqual(state([...first, at(1, '0.0', '2', 'Instant Replay', '(00:00) REF-INITIATED REVIEW (REPLAY SUPPORTS CALL)')]), state(first));
  assert.deepEqual(state([...first, at(1, '0.0', '2', 'Shooting Foul', 'B shooting foul')]), ['in_progress', [1, 720, 'home', 'period_start']]);
  // In the 4th the game is over when the score differs, and goes to overtime when it is tied.
  const last = [TIP, at(1, '11:40', '1', 'Layup Shot', 'A makes layup'), at(4, '0.0', '1', 'Layup Shot', 'A makes layup')];
  assert.deepEqual(state(last), ['over', null]);
  last[1] = at(1, '11:40', '2', 'Layup Shot', 'B makes layup');
  assert.deepEqual(state(last), ['offense_unknown', [5, 300, 'home', 'period_start']]);
  // With time left, or a possession still going at 0.0, nothing changes.
  assert.deepEqual(state([TIP, at(1, '0.1', '1', 'Layup Shot', 'A makes layup')]), ['next', [1, 0.1, 'away', 'made_fg']]);
  assert.deepEqual(state([TIP, at(1, '0.0', '1', 'Jump Shot', 'A misses')]), ['in_progress', [1, 720, 'home', 'period_start']]);
});

test('missing parts are reported, not thrown', () => {
  for (const json of [null, {}, { header: {} }, { plays: [{}, null] }, { header: { competitions: [{}] }, boxscore: {}, plays: null }]) {
    const parsed = live.parseSummary(json, null);
    assert.deepEqual([parsed.state, parsed.possessions, parsed.current.period], ['pre', [], 1]);
    assert.ok(parsed.warnings.length);
  }
  const json = cut(PLAYOFF, 60);
  json.boxscore = { players: [] };
  const parsed = live.parseSummary(json, DIRECTORY);
  assert.equal(parsed.possessions[0].situation.home.players, null);
  assert.ok(parsed.warnings.some((w) => w.startsWith('ORL starters missing')));
  assert.ok(parse([TIP, ['11:40', '1', 'Moon Landing']]).warnings.includes('unknown play type: moon landing'));
});

test('scoreboard', () => {
  const event = { id: 5, date: '2024-01-28T01:30Z', status: { period: 2, displayClock: '3:10', type: { state: 'in', shortDetail: '3:10 - 2nd' } },
    competitions: [{ competitors: [{ homeAway: 'away', score: '40', team: { abbreviation: 'NY' } },
      { homeAway: 'home', score: '41', team: { abbreviation: 'UTAH' } }] }] };
  assert.deepEqual(live.parseScoreboard({ events: [event] }), [{ event_id: '5', state: 'in', detail: '3:10 - 2nd', start: '2024-01-28T01:30Z',
    home: { tricode: 'UTA', score: 41 }, away: { tricode: 'NYK', score: 40 }, period: 2, clock: '3:10' }]);
  assert.deepEqual(live.parseScoreboard({}), []);
  assert.deepEqual(live.parseScoreboard({ events: [{ id: 6 }] })[0].home, { tricode: null, score: null });
});

test('fetching: addresses and clear errors', async (t) => {
  const urls = [];
  const answer = (reply) => t.mock.method(globalThis, 'fetch', async (url) => { urls.push(url); return reply(); });
  answer(() => ({ ok: true, json: async () => ({ events: [] }) }));
  assert.deepEqual(await live.fetchScoreboard('2024-01-27'), { events: [] });
  await live.fetchScoreboard();
  await live.fetchSummary('401585278');
  assert.deepEqual(urls.map((u) => u.split('/nba/')[1]), ['scoreboard?dates=20240127', 'scoreboard', 'summary?event=401585278']);
  answer(() => ({ ok: false, status: 404 }));
  await assert.rejects(live.fetchSummary('1'), /ESPN answered 404/);
  answer(() => { throw new TypeError('Failed to fetch'); });
  await assert.rejects(live.fetchSummary('1'), /could not be reached/);
  answer(() => { throw Object.assign(new Error('aborted'), { name: 'AbortError' }); });
  await assert.rejects(live.fetchSummary('1'), /did not answer within 10 s/);
});

test('works as a classic browser script', () => {
  const page = { self: {} };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '..', 'forecast', 'live.js'), 'utf8'), page);
  assert.deepEqual(Object.keys(page.self.ForecastLive), Object.keys(live));
});
