/* Forecast every possession of finished games with the page's own reader and engine.
 *
 *   node replay.cjs JOBS.json OUTPUT_DIR
 *
 * JOBS.json: { directory, games: [{ id, summary, priors, model, rest: { home, away }, officials, title, note }] }, with file paths.
 * `priors` and `model` stop before the season of the game, so nothing in a forecast comes from it. `officials` are the three
 * ids of the league's archive: ESPN lists four in some playoff games without marking the alternate.
 */
'use strict';
const fs = require('fs');
const path = require('path');
const site = path.resolve(__dirname, '../../forecast');
const Engine = require(path.join(site, 'engine.js'));
const Live = require(path.join(site, 'live.js'));

const read = file => JSON.parse(fs.readFileSync(file, 'utf8'));
const round = (value, digits) => Number(value.toFixed(digits));

function replay(job, directory, models) {
  models[job.model] = models[job.model] || read(job.model);
  const engine = Engine.create(models[job.model], read(job.priors));
  const summary = read(job.summary), game = Live.parseSummary(summary, directory);
  if (game.state !== 'post') throw new Error(`${job.id}: the game is not finished`);
  if (game.date >= '2026-10-01') throw new Error(`${job.id}: 2026-27 games are not read here`);
  if (game.unresolved.players.length) throw new Error(`${job.id}: unknown players ${game.unresolved.players}`);
  for (const text of game.warnings) console.log(`${job.id} ${text}`);
  const groups = [...Object.keys(Engine.GROUPS), ...Engine.PARTS];
  let average = null;
  const jerseys = {};
  const possessions = game.possessions.map((row, i) => {
    const s = row.situation;
    for (const side of ['home', 'away']) if (!s[side].rest_days) s[side].rest_days = job.rest[side];
    s.date = game.date;
    s.officials = job.officials;
    const why = engine.explain(s), kinds = engine.predict(s), shares = engine.shares(s);
    average = why.average;
    const compact = { ...s };
    delete compact.history;
    for (const side of ['home', 'away']) for (const p of s[side].players || []) if (p.jersey) jerseys[p.id] = p.jersey;
    for (const side of ['home', 'away']) compact[side] = { ...s[side], players: s[side].players && s[side].players.map(p => [p.id, p.pf]) };
    const [off, def] = s.offense === 'home' ? [s.home, s.away] : [s.away, s.home];
    const lead = [Engine.leading(engine.priors, off.players, 'off'), Engine.leading(engine.priors, def.players, 'def')];
    const share = list => list && list.map(v => round(v, 3));
    return { situation: compact, p: round(why.p, 5), groups: groups.map(g => round(why.groups[g] || 0, 5)),
      shooting: round(kinds.p * kinds.shooting_given_foul, 5), shares: { defense: share(shares.defense), offense: share(shares.offense) }, lead,
      foul: row.calls.length ? 1 : 0, call: Live.callText(row.calls) };
  });
  const score = side => Number(summary.header.competitions[0].competitors.find(c => c.homeAway === side).score);
  return { id: job.id, date: game.date, title: job.title, note: job.note, start: 0, average: round(average, 5), groups, jerseys,
    home: game.home.tricode, away: game.away.tricode, home_score: score('home'), away_score: score('away'), possessions };
}

const [jobsFile, output] = process.argv.slice(2);
const jobs = read(jobsFile), directory = read(jobs.directory), models = {};
fs.mkdirSync(output, { recursive: true });
const index = jobs.games.map(job => {
  const game = replay(job, directory, models);
  fs.writeFileSync(path.join(output, `${job.id}.json`), `${JSON.stringify(game)}\n`);
  const expected = game.possessions.reduce((a, r) => a + r.p, 0), seen = game.possessions.filter(r => r.foul).length;
  console.log(`${job.id} ${game.away} at ${game.home}: ${game.possessions.length} possessions, forecasts add to ${expected.toFixed(1)}, ${seen} had a foul`);
  return { id: game.id, away: game.away, home: game.home, away_score: game.away_score, home_score: game.home_score, title: game.title };
});
fs.writeFileSync(path.join(output, 'index.json'), `${JSON.stringify(index)}\n`);
