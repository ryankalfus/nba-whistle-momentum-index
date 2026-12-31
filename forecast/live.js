/* Live-game reader for the foul forecast: ESPN's public scoreboard and summary JSON -> `Situation` objects.
 *
 * The contract is research/foul_simulator_2026_12_23/CONTRACT.md. Possession boundaries follow the study parser
 * (src/whistle_research/possessions.py) and the state follows foul_state.COLUMN_NOTES. ESPN names no team in
 * possession, so ownership comes from the acting team: a foul that is not offensive gives the ball to the other side.
 * Works as a classic <script> (window.ForecastLive) and in node (module.exports). No dependencies.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.ForecastLive = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const API = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba";
  const TRICODES = { GS: "GSW", NO: "NOP", NY: "NYK", SA: "SAS", UTAH: "UTA", WSH: "WAS" };
  // Normalized ESPN name -> normalized name in directory.json.
  const NAME_ALIASES = { "yanic konan niederhauser": "y niederhauser", "dannica baroody": "dannica mosher",
    "nate mensah": "nathan mensah" };
  // Some officials have two ids in directory.json. The study's crews use the larger one, except here.
  const OFFICIAL_IDS = { "jb derosa": 1155 };
  const SIDES = ["home", "away"];
  const LATE_SECONDS = 120;
  // Plays by players on the floor. Free throws are left out: ESPN may list one before its shooter's substitution.
  const LIVE = new Set(["shot", "turnover", "rebound", "foul", "violation"]);
  const BALL = new Set([...LIVE, "freethrow", "jumpball"]);

  const other = (side) => (side === "home" ? "away" : "home");
  const list = (value) => (Array.isArray(value) ? value : []);
  const clean = (value) => String(value ?? "").replace(/\s+/g, " ").trim();
  const tricode = (abbreviation) => TRICODES[abbreviation] || abbreviation || null;
  const periodSeconds = (period) => (period <= 4 ? 720 : 300);
  const wholeNumber = (value) => (/^\d+$/.test(String(value ?? "").trim()) ? Number(value) : null);

  /** Lowercase ASCII letters without punctuation or generational suffixes (build_directory.norm). */
  function normalizeName(name) {
    const text = clean(name).normalize("NFKD").replace(/[^\x00-\x7f]/g, "").toLowerCase()
      .replace(/[.'`]/g, "").replace(/-/g, " ").replace(/\b(jr|sr|ii|iii|iv|v)\b/g, "");
    return clean(text);
  }

  /** "11:39" or "58.1" -> seconds left in the period; null if unreadable. */
  function clockSeconds(display) {
    const match = /^(?:(\d+):)?(\d+(?:\.\d+)?)$/.exec(clean(display));
    return match ? Number(match[1] || 0) * 60 + Number(match[2]) : null;
  }

  /** The league's calendar date (US Eastern) of an ISO time. */
  function easternDate(iso) {
    if (typeof iso !== "string" || !/^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:?\d{2})$/.test(iso)) return null;
    const time = new Date(iso);
    if (isNaN(time) || new Date(iso.slice(0, 10)).toISOString().slice(0, 10) !== iso.slice(0, 10)) return null;
    const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" })
      .formatToParts(time);
    return ["year", "month", "day"].map(key => parts.find(p => p.type === key).value).join("-");
  }

  // ------------------------------------------------------------------------------------------ scoreboard

  function parseScoreboard(json) {
    return list(json?.events).filter(Boolean).map((event) => {
      const game = event.competitions?.[0] || {}, status = event.status || game.status || {};
      const side = (name) => {
        const team = list(game.competitors).find((c) => c.homeAway === name);
        return { tricode: tricode(team?.team?.abbreviation), score: wholeNumber(team?.score) };
      };
      return {
        event_id: String(event.id), state: status.type?.state || "pre",
        detail: status.type?.shortDetail || status.type?.detail || "", start: event.date || game.date || null,
        home: side("home"), away: side("away"), period: status.period ?? null, clock: status.displayClock ?? null,
      };
    });
  }

  // ------------------------------------------------------------------------------------------ plays -> events

  /** Kind and details of one ESPN play; `kind` "other" is an unknown label. */
  function classify(play) {
    const text = clean(play.text), label = (clean(play.type?.text) || text).toLowerCase();
    const has = (pattern) => pattern.test(label);
    if (has(/substitution|enters the game/)) return { kind: "substitution" };
    if (has(/free throw/)) {
      const trip = /(\d) of (\d)/.exec(label);
      return { kind: "freethrow", technical: has(/technical/), last: !trip || trip[1] === trip[2],
               made: play.scoringPlay === true || /\bmakes\b/i.test(text), retains: has(/flagrant|clear path/) };
    }
    if (play.shootingPlay === true) return { kind: "shot", made: play.scoringPlay === true };
    if (has(/turnover|travel/)) {
      return { kind: "turnover", offensiveFoul: has(/offensive foul|charge/), doubtful: has(/^no turnover/),
               goaltend: has(/offensive goaltend/),
               inBounds: has(/bad pass|lost ball/) && !has(/out of bounds/) };
    }
    if (has(/rebound/)) return { kind: "rebound", offensive: has(/offensive/) };
    if (has(/jump ?ball/) && !/violation/i.test(text)) return { kind: "jumpball" };
    if (has(/^end/)) return { kind: "period_end" };
    if (has(/timeout|^challenge$/)) return { kind: "timeout" };   // "Challenge" is the timeout that pays for it
    if (has(/challenge|review|replay/)) return { kind: "replay" };
    if (has(/eject|tech|delay/)) return { kind: "none" };
    if (has(/foul|charge/)) {
      return { kind: "foul", offensive: has(/offensive|charge/), double: has(/double/), shooting: has(/shooting/),
               take: has(/take/) && !has(/transition/), retains: has(/flagrant|clear path|away from|transition/) };
    }
    if (has(/kicked|jump ?ball/)) return { kind: "violation", kicked: has(/kicked/) };
    if (has(/goaltend|lane|violation/)) return { kind: "none" };
    return { kind: "other", label };
  }

  /** Plays as events by period, clock and ESPN's list order; its sequence numbers put edited plays in the wrong place. */
  function toEvents(plays, sideOf, warn) {
    const seen = new Set(), events = [];
    for (const play of list(plays)) {
      const period = Number(play?.period?.number), clock = clockSeconds(play?.clock?.displayValue);
      if (!play?.id || !(period >= 1) || clock === null) {
        warn(`unreadable play: ${clean(play?.text)}`);
        continue;
      }
      if (seen.has(play.id)) continue;
      seen.add(play.id);
      const event = {
        ...classify(play), id: String(play.id), text: clean(play.text), period, clock, side: sideOf[play.team?.id] || null,
        time: Date.parse(play.wallclock),
        points: play.scoringPlay === true ? Number(play.scoreValue) || 0 : 0,
        shown: { home: wholeNumber(play.homeScore), away: wholeNumber(play.awayScore) },
        people: list(play.participants).map((p) => String(p?.athlete?.id ?? "")).filter(Boolean),
      };
      if (event.kind === "other") warn(`unknown play type: ${event.label}`);
      events.push(event);
    }
    events.sort((a, b) => a.period - b.period || b.clock - a.clock);
    const groups = [];
    for (const event of events) {
      const last = groups.at(-1);
      if (last && last[0].period === event.period && last[0].clock === event.clock) last.push(event);
      else groups.push([event]);
    }
    return groups.flatMap(settle);
  }

  /**
   * Plays of one clock reading in the order they happened. A play edited after a review is listed late but keeps its
   * own time, so it moves back past later plays, never into a free-throw trip; small gaps in the times are noise.
   */
  function settle(group) {
    for (let i = 1; i < group.length; i += 1) {
      const play = group[i];
      let place = i;
      while (LIVE.has(play.kind) && place > 0
        && group[place - 1].time - play.time >= (BALL.has(group[place - 1].kind) ? 3000 : 2000)) place -= 1;
      const thrown = (plays) => plays.some((e) => e.kind === "freethrow");
      if (thrown(group.slice(0, place)) && thrown(group.slice(place, i))) continue;
      group.splice(place, 0, ...group.splice(i, 1));
    }
    for (let i = 1; i < group.length; i += 1) {
      const [play, turnover] = [group[i - 1], group[i]], sameSide = play.side === turnover.side;
      if (turnover.kind !== "turnover") continue;
      // A turnover listed after a foul by the same team came before it. If it is an offensive-foul turnover, the foul
      // (a flagrant) was committed by the offense. A turnover by the side that lost a jump ball came before the jump.
      if (play.kind === "foul" && !play.offensive && sameSide) {
        [group[i - 1], group[i]] = [turnover, { ...play, byOffense: turnover.offensiveFoul }];
      } else if (play.kind === "jumpball" && !sameSide && !play.people.includes(turnover.people[0])) {
        [group[i - 1], group[i]] = [turnover, play];
      }
    }
    return group;
  }

  /**
   * ESPN sometimes never lists a basket. The scoring plays add up to the score, and each play's own running score is
   * often stale, so only when the last play and the scoreboard agree on another score are the missing points added,
   * where the plays and the running score parted.
   */
  function addMissingPoints(events, side, scoreboard, warn) {
    let sum = 0, parted = null;
    for (const event of events) {
      sum += event.side === side ? event.points : 0;
      parted = event.shown[side] === sum ? null : parted || event;
    }
    if (!parted || scoreboard === null || scoreboard === sum || events.at(-1).shown[side] !== scoreboard) return;
    parted.missing = { ...parted.missing, [side]: scoreboard - sum };
    warn(`${side} points missing from the plays: ${scoreboard - sum} added before "${parted.text}"`);
  }

  // ------------------------------------------------------------------------------------------ the game state

  /** The side with the ball first in a period: the opening tip's winner starts the 1st and 4th; overtime is a tip. */
  function periodOffense(period, possessions) {
    const first = possessions[0]?.situation;
    if (!first || first.period !== 1 || period > 4) return null;
    return period === 1 || period === 4 ? first.offense : other(first.offense);
  }

  /** Reads events in order and keeps the possession-start state of every possession. */
  function readGame(events, { starters, side, warn }) {
    const possessions = [], history = [];
    const committed = { home: 0, away: 0 }, score = { home: 0, away: 0 }, personal = new Map();
    // Player -> number of the last play that showed him on the floor; `doubt` is the play that showed a sixth player.
    const court = { home: new Map(starters.home.map((id) => [id, 0])), away: new Map(starters.away.map((id) => [id, 0])) };
    const doubt = { home: null, away: null }, left = new Map();
    let period = 1, clock = periodSeconds(1), over = false, count = 0, lastBall = null;
    let teamFouls, lateFouls, prevEnd, timeout, lastStart, technicalMiss, open = null, gap = false;

    function newPeriod(number) {
      [period, clock, over, open] = [number, periodSeconds(number), false, null];
      gap = false;
      teamFouls = { home: 0, away: 0 };
      lateFouls = { home: 0, away: 0 };
      [prevEnd, timeout, lastStart, technicalMiss] = ["period_start", 0, null, null];
    }

    function snapshot(offense) {
      const sideState = (name) => ({
        ...side(name), score: score[name], team_fouls: teamFouls[name], late_team_fouls: lateFouls[name],
        counted_fouls: committed[name],
        players: court[name].size === 5 ? [...court[name].keys()].map((id) => ({ id, pf: personal.get(id) || 0 })) : null,
      });
      return {
        period, clock, offense, home: sideState("home"), away: sideState("away"), prev_end: prevEnd,
        after_timeout: timeout,
        prev_possession_seconds: lastStart === null ? null : Math.round((lastStart - clock) * 10) / 10,
        possessions_so_far: possessions.length, history: history.slice(),
      };
    }

    function start(offense, event) {
      possessions.push({ situation: snapshot(offense), start_play_id: event.id, start_text: event.text, calls: [] });
      // A score correction can restore the margin, but it cannot recover the missing play's time.
      if (gap) { possessions.at(-1).uncertain_start = true; gap = false; }
      // If a five is missing, the live box may fill it in later. Counts must still predate this possession.
      open = { offense, pending: null, endClock: null, awarded: null, retained: null,
        atStart: new Map(personal), substitutions: new Set() };
      history.push({ offense, period, clock, counted: 0, shooting: 0, nonshooting: 0, take: 0, prev_end: prevEnd });
      lastStart = clock;
    }

    /** `event` belongs to `offense`: end the open possession if it cannot continue, then start one if needed. */
    function control(offense, event, continues) {
      if (open && (offense !== open.offense || (open.pending && !continues))) open = null;
      if (!open) start(offense, event);
    }

    function end(event, reason) {
      open.pending = reason;
      open.endClock = event.clock;
    }

    const addPersonal = (id) => id && personal.set(id, (personal.get(id) || 0) + 1);

    function foul(event) {
      const fouler = event.side;
      if (event.double) event.people.forEach(addPersonal);
      else if (!fouler) warn(`foul without a team: ${event.text}`);
      else if (event.offensive) {
        control(fouler, event, false);
        end(event, "offensive_foul");
        decisive("offensive_foul");
        addPersonal(event.people[0]);
      } else {
        // The possession that an offense's flagrant ends is already over: its free throws start the next one.
        if (!event.byOffense) {
          const sameClock = open?.endClock === event.clock, andOne = open?.pending === "made_fg" && sameClock;
          const listedLate = open?.pending === "free_throw" && sameClock && open.awarded !== event.clock;
          control(other(fouler), event, andOne || listedLate);
          if (andOne) open.pending = null;
          open.awarded = event.clock;
          if (event.retains) open.retained = event.clock;
          else if (event.clock < open.retained) open.retained = null;
        }
        addPersonal(event.people[0]);
        teamFouls[fouler] += 1;
        if (event.clock <= LATE_SECONDS) lateFouls[fouler] += 1;
        if (event.byOffense) return;
        committed[fouler] += 1;
        const tally = history.at(-1);
        tally.counted += 1;
        possessions.at(-1).calls.push(event.text);
        tally[event.shooting ? "shooting" : "nonshooting"] += 1;
        if (event.take) tally.take += 1;
      }
    }

    function decisive(category) {
      prevEnd = category;
      timeout = 0;
    }

    /** A shot or offensive rebound listed after the end of the same team's possession, at its clock, came before it. */
    const beforeEnd = (event) => open?.pending && event.side === open.offense && event.clock === open.endClock;

    /**
     * `id` is on the floor for `name`. A sixth player means the feed lacks a substitution: the lineup is unknown until
     * five players have been seen since.
     */
    function onFloor(name, id) {
      const floor = court[name];
      floor.set(id, count);
      if (floor.size <= 5) doubt[name] = null;
      else {
        doubt[name] ??= count;
        const seen = [...floor].filter(([, play]) => play >= doubt[name]);
        if (seen.length === 5) [court[name], doubt[name]] = [new Map(seen), null];
      }
    }

    /** Players a live-ball play shows on the floor: who did it, and the assister, stealer or blocker. */
    function watch(event) {
      if (!LIVE.has(event.kind) || !event.side) return;
      const [first, second] = event.people, rival = other(event.side);
      const seen = [[event.side, first]];
      if (event.kind === "shot") seen.push([/ assists\)/.test(event.text) ? event.side : rival, second]);
      if (event.kind === "turnover") seen.push([rival, second]);
      for (const [name, id] of seen) {
        if (!id || left.get(id) === `${event.period} ${event.clock}`) continue;   // listed after his own substitution
        if (starters[name].length && !court[name].has(id)) warn(`substitution missing before: ${event.text}`);
        onFloor(name, id);
      }
    }

    const handlers = {
      substitution(event) {
        if (open) for (const name of event.side ? [event.side] : SIDES) open.substitutions.add(name);
        const [entering, leaving] = event.people, floor = court[event.side];
        if (!floor || !entering || !leaving) return warn(`unreadable substitution: ${event.text}`);
        if (starters[event.side].length && (!floor.has(leaving) || floor.has(entering))) {
          warn(`substitution does not fit the lineup: ${event.text} (period ${event.period}, ${event.clock} s)`);
        }
        floor.delete(leaving);
        left.set(leaving, `${event.period} ${event.clock}`);
        onFloor(event.side, entering);
      },
      timeout() { timeout = 1; },
      period_end() { over = true; open = null; },
      shot(event) {
        if (beforeEnd(event)) return;
        control(event.side, event, false);
        if (event.made) end(event, "made_fg");
        decisive(event.made ? "made_fg" : "missed_fg");
      },
      freethrow(event) {
        if (event.technical) {
          if (!event.made) technicalMiss = event.clock;
          return;
        }
        // After a basket (and-one) or another free throw at the same clock the trip goes on.
        control(event.side, event, ["made_fg", "free_throw"].includes(open?.pending) && event.clock === open.endClock);
        open.pending = null;
        if (event.retains) open.retained = event.clock;
        if (event.last && event.made && open.retained === null) end(event, "free_throw");
        decisive(!event.last ? "other" : event.made ? "made_ft_last" : "missed_ft_last");
      },
      turnover(event) {
        if (event.doubtful && (!open || open.pending || open.offense !== event.side)) return;   // a foul listed twice
        const heldBall = lastBall?.kind === "jumpball" && open?.offense === other(event.side)
          && lastBall.people.includes(event.people[0]);
        const listedTwice = event.offensiveFoul && open?.pending === "offensive_foul" && event.clock === open.endClock;
        if (listedTwice) return;
        if (!heldBall) {
          control(event.side, event, false);
          end(event, "turnover");
        }
        const stolen = event.people.length > 1 && /steal/i.test(event.text);
        // As in training: an in-bounds bad pass or lost ball is live even when nobody is credited with a steal.
        decisive(event.offensiveFoul ? "offensive_foul" : stolen || event.inBounds ? "turnover_live" : "turnover_dead");
        if (stolen) {
          clock = event.clock;
          control(other(event.side), event, false);
          decisive("other");
        }
      },
      rebound(event) {
        const afterTechnical = !event.people.length && event.clock === technicalMiss;
        if (afterTechnical || (event.offensive && beforeEnd(event))) return;
        control(event.side, event, false);
        if (!event.offensive) decisive("other");
      },
      jumpball(event) {
        control(event.side, event, false);
        decisive("jump_ball");
      },
      foul,
      violation(event) {
        const byOffense = event.kicked && open && !open.pending && open.offense === event.side;
        control(byOffense ? event.side : other(event.side), event, false);
      },
    };
    const needsSide = new Set(["shot", "freethrow", "turnover", "rebound", "jumpball", "violation"]);

    // A review can move the turnover clock back past an earlier rebound. Require the same player and
    // independent wall-clock evidence before discarding the stale rebound and its incorrect game clock.
    const staleRebound = event => event.kind === "rebound" && event.offensive && lastBall?.goaltend &&
      lastBall.period === event.period && lastBall.side === event.side && event.people[0] &&
      lastBall.people[0] === event.people[0] && lastBall.time - event.time >= 3000 &&
      lastBall.clock > event.clock && lastBall.clock - event.clock <= 2;

    newPeriod(1);
    for (const event of events) {
      count += 1;
      if (event.period !== period) newPeriod(event.period);
      // The score can change during a timeout or substitution. Carry the gap to the next actual start.
      if (event.missing) gap = true;
      for (const name of SIDES) score[name] += event.missing?.[name] || 0;
      if (staleRebound(event)) {
        warn(`earlier rebound listed after offensive goaltending: ${event.text}`);
        continue;
      }
      if (needsSide.has(event.kind) && !event.side) warn(`play without a team: ${event.text}`);
      else handlers[event.kind]?.(event);
      watch(event);
      if (BALL.has(event.kind) && !event.technical) lastBall = event;
      if (event.side) score[event.side] += event.points;
      if (event.kind !== "replay") clock = event.clock;   // some review records carry another play's clock
    }
    const upcoming = next();
    return { possessions, score, personal, ...upcoming,
      uncertain: gap || (upcoming.status === "in_progress" && Boolean(possessions.at(-1).uncertain_start)) };

    /** The possession in progress, or the state at the start of the next one. */
    function next() {
      // A possession that ended with no time left was the period's last, though ESPN may list the period's end much later.
      if (open?.pending && clock === 0) over = true;
      if (over && period >= 4 && score.home !== score.away) return { status: "over", current: null };
      if (over) newPeriod(period + 1);
      if (open && !open.pending) return { status: "in_progress", current: possessions.at(-1).situation,
        atStart: open.atStart, substitutions: open.substitutions };
      if (open) return { status: "next", current: snapshot(other(open.offense)) };
      const offense = periodOffense(period, possessions);
      return { status: offense ? "next" : "offense_unknown", current: snapshot(offense || "home") };
    }
  }

  // ------------------------------------------------------------------------------------------ summary

  const indexes = new WeakMap();
  /** League ids are numbers; players without NBA history have keys like "e4433". */
  const playerKey = (id) => (/^\d+$/.test(id) ? Number(id) : id);

  /** Lookup tables over directory.json, built once per directory object. */
  function indexDirectory(directory) {
    if (!indexes.has(directory)) {
      const byEspn = new Map(), byName = new Map(), byInitial = new Map(), officials = new Map();
      for (const [id, player] of Object.entries(directory.players || {})) {
        if (player.espn_id) byEspn.set(String(player.espn_id), playerKey(id));
        const key = normalizeName(player.name);
        const entry = { id: playerKey(id), teams: [player.team, player.last_team] };
        byName.set(key, [...(byName.get(key) || []), entry]);
        if (/^[a-z] /.test(key)) byInitial.set(key, [...(byInitial.get(key) || []), entry]);   // the archive gave only "C. Jones"
      }
      for (const [id, name] of Object.entries(directory.officials || {})) {
        const key = normalizeName(name);
        officials.set(key, OFFICIAL_IDS[key] ?? Math.max(Number(id), officials.get(key) ?? 0));
      }
      indexes.set(directory, { byEspn, byName, byInitial, officials });
    }
    return indexes.get(directory);
  }

  /** League person id by ESPN id, then by name (the one on this team when several share it), then by initial and last name
   *  on this team for players the archive names only that way; null if unknown. */
  function playerId(index, espnId, name, team) {
    if (index.byEspn.has(espnId)) return index.byEspn.get(espnId);
    const key = normalizeName(name), hits = index.byName.get(NAME_ALIASES[key] || key) || [];
    if (hits.length === 1) return hits[0].id;
    const short = `${key.slice(0, 1)} ${key.split(" ").slice(1).join(" ")}`;
    const local = (hits.length ? hits : index.byInitial.get(short) || []).filter((hit) => hit.teams.includes(team));
    return local.length === 1 ? local[0].id : null;
  }

  /** 1 if the team had not played before this game (its record includes a finished game), null without a record. */
  function seasonOpener(competitor, finished) {
    const match = /^(\d+)-(\d+)/.exec(list(competitor?.record).find((r) => r.type === "total")?.summary || "");
    return match ? Number(Number(match[1]) + Number(match[2]) === (finished ? 1 : 0)) : null;
  }

  /** Days since the previous game of the playoff series, capped at 7; the feed lists no other earlier games. */
  function seriesRest(json, date) {
    const series = list(json?.seasonseries).find((s) => s.type === "playoff");
    const earlier = list(series?.events).map((e) => easternDate(e.date)).filter((d) => d && d < date).sort();
    if (!earlier.length) return null;
    return Math.min(7, Math.round((Date.parse(date) - Date.parse(earlier.at(-1))) / 86400000));
  }

  function parseSummary(json, directory) {
    const warnings = [], warn = (text) => { if (!warnings.includes(text)) warnings.push(text); };
    const header = json?.header || {}, game = header.competitions?.[0] || {};
    const state = game.status?.type?.state || "pre", index = indexDirectory(directory || {});
    const teams = {}, sideOf = {}, opener = {}, names = new Map(), jerseys = new Map(), boxFouls = new Map();
    const starters = { home: [], away: [] }, onFloor = { home: [], away: [] };
    for (const name of SIDES) {
      const competitor = list(game.competitors).find((c) => c.homeAway === name), team = competitor?.team || {};
      teams[name] = { tricode: tricode(team.abbreviation), name: team.displayName || null };
      opener[name] = seasonOpener(competitor, state === "post");
      if (team.id) sideOf[team.id] = name;
      else warn(`no ${name} team in the feed`);
    }
    for (const block of list(json?.boxscore?.players)) {
      const name = sideOf[block.team?.id], stats = block.statistics?.[0], athletes = list(stats?.athletes);
      const fouls = list(stats?.names).indexOf("PF");
      for (const row of athletes) {
        const id = String(row.athlete?.id ?? "");
        names.set(id, clean(row.athlete?.displayName));
        if (row.athlete?.jersey) jerseys.set(id, String(row.athlete.jersey));
        if (wholeNumber(row.stats?.[fouls]) !== null) boxFouls.set(id, wholeNumber(row.stats[fouls]));
        if (name && row.starter) starters[name].push(id);
        if (name && row.active) onFloor[name].push(id);
      }
    }
    for (const name of SIDES) {
      if (starters[name].length !== 5) {
        warn(`${teams[name].tricode} starters missing: lineup unknown until five players are seen`);
        starters[name] = [];
      }
    }

    const events = toEvents(json?.plays, sideOf, warn);
    const date = easternDate(game.date), playoff = Number(header.season?.type === 3);
    const number = playoff ? wholeNumber(/Game (\d)/.exec(header.gameNote || "")?.[1]) : null;
    if (playoff && number === null) warn("playoff game number not in the feed");
    const rest = playoff ? seriesRest(json, date) : null;
    if (rest === null) warn("rest days not in the feed");
    if (!playoff && Object.values(opener).includes(null)) warn("season opener not in the feed: assumed not one");
    const side = (name) => ({
      team: teams[name].tricode, rest_days: rest, season_opener: playoff ? 0 : opener[name] || 0,
    });
    const scoreboard = Object.fromEntries(SIDES.map((name) =>
      [name, wholeNumber(list(game.competitors).find((c) => c.homeAway === name)?.score)]));
    for (const name of SIDES) addMissingPoints(events, name, scoreboard[name], warn);
    const read = readGame(events, { starters, side, warn });
    if (read.status === "offense_unknown") warn("next offense unknown (jump ball): home side assumed");
    for (const name of SIDES) {
      if (events.length && scoreboard[name] !== null && scoreboard[name] !== read.score[name]) {
        warn(`${name} score differs from the scoreboard`);
      }
    }
    for (const [id, fouls] of boxFouls) {
      if (events.length && fouls !== (read.personal.get(id) || 0)) {
        warn(`personal fouls differ from the box score: ${names.get(id)}`);
      }
    }

    const unresolved = { players: new Set(), officials: [] };
    const crew = list(json?.gameInfo?.officials).map((o) => clean(o.fullName || o.displayName)).filter(Boolean);
    if (crew.length > 3) warn("four officials listed, alternate not marked: first three used");
    const officials = crew.slice(0, 3).map((name) => {
      const key = normalizeName(name), id = index.officials.get(NAME_ALIASES[key] || key) ?? null;
      if (id === null) unresolved.officials.push(name);
      return { id, name };
    });
    const people = new Map();
    const person = (espnId, team) => {
      if (!people.has(espnId)) {
        const id = playerId(index, espnId, names.get(espnId), team);
        const name = names.get(espnId) || directory?.players?.[id]?.name || `ESPN ${espnId}`;
        people.set(espnId, { id, name, ...(jerseys.has(espnId) && { jersey: jerseys.get(espnId) }) });
        if (people.get(espnId).id === null) unresolved.players.add(name);
      }
      return people.get(espnId);
    };
    const complete = (situation, five = {}) => {
      const sides = SIDES.map((name) => {
        const { team, players } = situation[name], known = players || five[name] || null;
        const named = known && known.map(({ id, pf }) => ({ ...person(id, team), pf }));
        return [name, { ...situation[name], players: named }];
      });
      return { ...situation, ...Object.fromEntries(sides), playoff, playoff_game_number: number,
               officials: officials.map((o) => o.id) };
    };
    const possessions = read.possessions.map((p) => ({ ...p, situation: complete(p.situation) }));
    const incomplete = warnings.some(w => /points missing|score differs|unreadable play|unknown play type|without a team/.test(w));
    // A substitution can make the five in the box score different from the five at the start.
    const counts = read.atStart || read.personal;
    const five = Object.fromEntries(SIDES.filter((name) => onFloor[name].length === 5 && !read.substitutions?.has(name))
      .map((name) => [name, onFloor[name].map((id) => ({ id, pf: counts.get(id) || 0 }))]));
    const status = state === "post" ? "over" : read.status;
    const current = status === "over" ? null : complete(read.current, five);
    return {
      event_id: String(header.id ?? game.id ?? ""), date, state, home: teams.home, away: teams.away, officials,
      possessions, current, current_status: status, current_uncertain: Boolean(current && read.uncertain), incomplete,
      unresolved: { players: [...unresolved.players], officials: unresolved.officials }, warnings,
    };
  }

  // ------------------------------------------------------------------------------------------ fetching

  async function getJson(url, timeout = 10000) {
    const control = new AbortController(), timer = setTimeout(() => control.abort(), timeout);
    try {
      const response = await fetch(url, { signal: control.signal, cache: "no-store" });
      if (!response.ok) throw new Error(`ESPN answered ${response.status}`);
      return await response.json();
    } catch (error) {
      if (error.name === "AbortError") throw new Error(`ESPN did not answer within ${timeout / 1000} s`);
      if (error instanceof SyntaxError) throw new Error("ESPN sent an unreadable answer");
      if (error instanceof TypeError) throw new Error("ESPN could not be reached");
      throw error;
    } finally {
      clearTimeout(timer);
    }
  }

  /** The calls of one possession as sentences. */
  const callText = (calls) => list(calls).map((text) => (/[.!?]$/.test(text) ? text : `${text}.`)).join(" ");

  /** Raw scoreboard of a US Eastern date ("YYYY-MM-DD" or "YYYYMMDD"); without one, ESPN's current game day. */
  const fetchScoreboard = (date) =>
    getJson(`${API}/scoreboard${date ? `?dates=${String(date).replace(/-/g, "")}` : ""}`);
  const fetchSummary = (eventId) => getJson(`${API}/summary?event=${encodeURIComponent(eventId)}`);

  return { normalizeName, clockSeconds, easternDate, parseScoreboard, parseSummary, callText, fetchScoreboard, fetchSummary };
});
