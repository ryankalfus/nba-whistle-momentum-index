// Score only the declared "any foul" head with the page's actual matchup and tree code.
'use strict';
const fs = require('node:fs');
const { createHash } = require('node:crypto');
const { resolve } = require('node:path');
const { assets, columns, rows } = JSON.parse(fs.readFileSync(0, 'utf8'));
const bytes = {};
for (const [name, hash] of Object.entries(assets)) {
  bytes[name] = fs.readFileSync(name);
  if (createHash('sha256').update(bytes[name]).digest('hex') !== hash) throw Error('Changed file: ' + name);
}
const engine = require(resolve('forecast/engine.js'));
const trees = require(resolve('forecast/trees.js'));
const head = trees.loadHead(JSON.parse(bytes['forecast/data/model.json']).heads.any);
const priors = JSON.parse(bytes['forecast/data/priors.json']);
if (JSON.stringify(columns.concat('matchup_effect')) !== JSON.stringify(head.features)) throw Error('Wrong inputs');
function side(team, ids) {
  if (!Object.hasOwn(priors.teams, team)) throw Error('Unknown team: ' + team);
  return { team, players: ids && ids.map(id => ({ id })) };
}
const result = rows.map(([values, [def, off, defenders, attackers, officials]]) => {
  if (values.length !== columns.length || def === off) throw Error('Invalid row');
  // The matchup only uses attack/defense. Actual home advantage is already in the context vector.
  const matchup = engine.matchup({ offense: 'home', home: side(off, attackers), away: side(def, defenders),
    officials }, priors);
  const x = Float64Array.from(values.concat(matchup.total), n => n === null ? NaN : n);
  return trees.sigmoid(trees.score(head, x));
});
process.stdout.write(JSON.stringify(result));
