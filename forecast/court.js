/* The half court: floor plan, backboard with a shot-clock readout, and the ten players. */
(function (root) {
  'use strict';
  const { clockText, lastName } = root.ForecastMoment;
  // Court units are tenths of a foot; the baseline is y = 0 and the backboard elevation sits above it.
  const OFFENSE = [[250, 352], [92, 268], [408, 268], [47, 128], [392, 118]];
  const DEFENSE = [[250, 268], [158, 212], [342, 212], [133, 112], [300, 122]];
  const TOP = -168, WIDTH = 500, HEIGHT = 420;
  const SEGMENTS = { 0: 'abcdef', 1: 'bc', 2: 'abged', 3: 'abgcd', 4: 'fgbc', 5: 'afgcd', 6: 'afgedc', 7: 'abc', 8: 'abcdefg', 9: 'abcdfg' };

  /* One seven-segment digit, 34 by 58. */
  function digit(value, x) {
    const on = value === null ? '' : SEGMENTS[value], t = 7, w = 34, h = 58, m = h / 2;
    const bar = (y) => `M${t * .7} ${y}l${t / 2} ${-t / 2}h${w - t * 2.4}l${t / 2} ${t / 2}l${-t / 2} ${t / 2}h${-(w - t * 2.4)}z`;
    const post = (cx, y0, y1) => `M${cx} ${y0}l${t / 2} ${t / 2}v${y1 - y0 - t}l${-t / 2} ${t / 2}l${-t / 2} ${-t / 2}v${-(y1 - y0 - t)}z`;
    const shape = { a: bar(t / 2), g: bar(m), d: bar(h - t / 2), f: post(t / 2, t * .7, m - 1.5), b: post(w - t / 2, t * .7, m - 1.5),
      e: post(t / 2, m + 1.5, h - t * .7), c: post(w - t / 2, m + 1.5, h - t * .7) };
    return `<g transform="translate(${x} 0) skewX(-5)">${Object.entries(shape).map(([k, d]) =>
      `<path class="seg${on.includes(k) ? ' lit' : ''}" d="${d}"/>`).join('')}</g>`;
  }

  function readout(p) {
    const n = Math.round(100 * p), tens = Math.floor(n / 10);
    return digit(tens || null, 0) + digit(n % 10, 44) +
      '<g class="seg lit" transform="translate(88 22)"><circle cx="6" cy="6" r="4.4"/><circle cx="22" cy="28" r="4.4"/><path d="M22 0h6L6 34H0z"/></g>';
  }

  const FLOOR = `
    <rect class="crowd" x="0" y="${TOP}" width="${WIDTH}" height="${-TOP}"/>
    <rect class="wood" x="0" y="0" width="${WIDTH}" height="${HEIGHT}"/>
    <g class="planks">${Array.from({ length: 24 }, (_, i) => `<path d="M${(i + 1) * 20} 0V${HEIGHT}"/>`).join('')}</g>
    <rect class="paint" x="170" y="0" width="160" height="190"/>
    <g class="lines"><path d="M0 1.5H500"/><path d="M170 0V190H330V0"/><path d="M190 190a60 60 0 0 0 120 0"/>
      <path class="dash" d="M190 190a60 60 0 0 1 120 0"/><path d="M30 0V140A237.5 237.5 0 0 0 470 140V0"/>
      <path d="M210 40V52.5a40 40 0 0 0 80 0V40"/><path d="M220 40H280"/></g>
    <circle class="rim" cx="250" cy="52.5" r="7.5"/>`;

  function mount(element, onPlayer) {
    element.innerHTML = `<svg viewBox="0 ${TOP} ${WIDTH} ${HEIGHT - TOP}" aria-hidden="true">${FLOOR}
        <g class="board" transform="translate(250 ${TOP})">
          <rect class="clock-box" x="-76" y="10" width="152" height="76" rx="5"/>
          <g id="led" transform="translate(-52 19)"></g>
          <rect class="glow" x="-92" y="94" width="184" height="64" rx="3"/>
          <rect class="glass" x="-86" y="100" width="172" height="54"/>
          <rect class="square" x="-24" y="122" width="48" height="30"/>
          <path class="hoop" d="M-18 154H18"/>
        </g></svg><div class="players"></div>`;
    const players = element.querySelector('.players');
    players.addEventListener('click', event => {
      const chip = event.target.closest('button');
      if (chip) onPlayer(chip.dataset.side, Number(chip.dataset.slot));
    });
  }

  const at = ([x, y]) => `left:${x / WIDTH * 100}%;top:${(y - TOP) / (HEIGHT - TOP) * 100}%`;
  const escapeHtml = text => String(text).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);

  function update(element, s, p, average, shares, look) {
    element.querySelector('#led').innerHTML = readout(p);
    element.style.setProperty('--heat', Math.max(0, Math.min(1, (p - average) / 0.35)).toFixed(3));
    const def = s.offense === 'home' ? 'away' : 'home';
    const chips = [], onFloor = [...(s.home.players || []), ...(s.away.players || [])].map(p => lastName(p.name));
    const shortName = p => { const last = lastName(p.name); return onFloor.filter(n => n === last).length > 1 ? `${p.name[0]}. ${last}` : last; };
    for (const [side, spots, role] of [[s.offense, OFFENSE, 'offense'], [def, DEFENSE, 'defense']]) {
      const team = s[side], share = shares[role];
      (team.players || Array(5).fill(null)).forEach((player, i) => {
        const info = player ? look.player(player) : { jersey: '?' };
        const name = player ? shortName(player) : 'Unknown';
        const part = share ? share[i] : null;
        const label = !player ? `${team.team} ${role}: player not known` :
          `${player.name}, ${team.team} ${role}, ${player.pf || 0} personal fouls` +
          (part === null ? '' : `, ${Math.round(100 * part)}% likely to be the one ${role === 'defense' ? 'called for' : 'who draws'} a foul if there is one`);
        const pips = Array.from({ length: 6 }, (_, k) => `<i${player && k < (player.pf || 0) ? ' class="on"' : ''}></i>`).join('');
        chips.push(`<button type="button" class="chip ${role}" style="${at(spots[i])};--team:${look.color(team.team)};--on-team:${look.ink(team.team)};--share:${part === null ? 0 : (part * 360).toFixed(0)}deg"
          data-side="${side}" data-slot="${i}" aria-label="${escapeHtml(label)}. Change player." title="${escapeHtml(label)}">
          <span class="disc">${escapeHtml(info.jersey || initials(player))}</span><span class="name">${escapeHtml(name)}</span><span class="pips">${pips}</span></button>`);
      });
    }
    const players = element.querySelector('.players'), focused = document.activeElement;
    const key = focused && players.contains(focused) ? [focused.dataset.side, focused.dataset.slot] : null;
    players.innerHTML = chips.join('');
    if (key) players.querySelector(`[data-side="${key[0]}"][data-slot="${key[1]}"]`).focus();
  }

  const initials = player => player ? player.name.split(/\s+/).map(w => w[0]).slice(0, 2).join('') : '?';

  root.ForecastCourt = { mount, update, escapeHtml, clockText };
})(self);
