/* Called by recheck_live.py. Feed the 130 final archives to the reader one play at a time.
 * These are ordered prefixes of corrected games, not contemporaneous ESPN snapshots. */
'use strict';

const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const live = require('../../forecast/live.js');
const site = require('../../forecast/engine.js');
const model = require('../../forecast/data/model.json');
const priors = require('../../forecast/data/priors.json');

function core(s) {
  const side = t => [t.score, t.team_fouls, t.counted_fouls, t.players?.map(p => [p.name, p.pf])];
  return JSON.stringify([s.period, s.clock, s.offense, s.prev_end, s.prev_possession_seconds,
    s.after_timeout, s.possessions_so_far, side(s.home), side(s.away)]);
}

function replay(game, directory, engine, result) {
  const { header, boxscore, gameInfo } = structuredClone(game);
  const competition = header.competitions[0];
  // A final box cannot supply an in-progress five or foul counts. Keep names and starters.
  for (const team of boxscore?.players || []) {
    for (const group of team.statistics || []) {
      for (const p of group.athletes || []) { delete p.active; p.stats = []; }
    }
  }
  for (const team of competition.competitors) { delete team.score; delete team.record; }
  competition.status.type.state = 'in';
  const feed = { header, boxscore, gameInfo, plays: [] };
  let previous;
  for (const play of game.plays) {
    feed.plays.push(play);
    const g = live.parseSummary(feed, directory);
    const rows = g.possessions, last = rows.at(-1), s = g.current, status = g.current_status;
    result.plays++;
    result.status[status] = (result.status[status] || 0) + 1;
    if (previous && (rows.length < previous.n || core(rows[previous.n - 1].situation) !== previous.key)) {
      result.revised.push({ event: header.id, plays: feed.plays.length });
    }
    previous = last && { n: rows.length, key: core(last.situation) };
    if (!s) { assert.equal(status, 'over'); continue; }
    if (!rows.length) continue;
    assert.equal(s.history.length, s.possessions_so_far);
    assert.equal(s.possessions_so_far, rows.length - Number(status === 'in_progress'));
    if (status === 'in_progress') assert.equal(core(s), core(last.situation));
    else assert.ok(s.clock > 0);
    assert.ok(s.clock >= 0 && s.clock <= (s.period <= 4 ? 720 : 300) && Number(s.prev_possession_seconds) >= 0);
    for (const side of [s.home, s.away]) {
      assert.ok(side.score >= 0 && side.late_team_fouls <= side.team_fouls);
      if (side.players) {
        assert.equal(side.players.length, 5);
        assert.equal(new Set(side.players.map(p => p.id ?? p.name)).size, 5);
      }
    }
    const p = engine.predict({ ...s, date: g.date }).p;
    assert.ok(Number.isFinite(p) && p >= 0 && p <= 1);
    result.candidates++;
  }
}

function main() {
  const study = path.join(__dirname, '../../output/foul-study/v2');
  const manifest = JSON.parse(fs.readFileSync(0, 'utf8'));
  function checked(file, sha) {
    const data = fs.readFileSync(path.join(study, file));
    assert.equal(crypto.createHash('sha256').update(data).digest('hex'), sha);
    return data;
  }
  const directory = JSON.parse(checked('directory/directory.json', manifest.directory));
  const engine = site.create(model, priors);
  const entries = Object.entries(manifest.summaries);
  assert.equal(entries.length, 130);
  const result = { node: process.version, games: entries.length, plays: 0, candidates: 0, status: {}, revised: [] };
  for (const [id, sha] of entries) {
    assert.match(id, /^\d{9}$/);
    const game = JSON.parse(zlib.gunzipSync(checked(`live/cache/summary_${id}.json.gz`, sha)));
    assert.equal(game.header.id, id);
    assert.match(game.header.competitions[0].date, /^(2023-1[012]|2024-0[1-6])-/);
    replay(game, directory, engine, result);
  }
  console.log(JSON.stringify(result));
}

if (require.main === module) main();
module.exports = { replay };
