// Runs inside the game's page. It presses keys, steps the game and writes down what happens.
(() => {
  const TICK = 1 / 30, held = new Set();
  const FIELDS = ["t", "x", "y", "z", "vx", "vy", "vz", "tilt", "fuel"];
  const name = c => c === "Space" ? " " : /^Key[A-Z]$/.test(c) ? c[3].toLowerCase() : /^Digit\d$/.test(c) ? c[5] : c.replace(/(Left|Right)$/, m => c.startsWith("Arrow") ? m : "");
  const send = (type, code) => document.body.dispatchEvent(new KeyboardEvent(type, { code, key: name(code), bubbles: true, cancelable: true }));
  const hold = codes => {
    for (const c of [...held]) if (!codes.includes(c)) { held.delete(c); send("keyup", c); }
    for (const c of codes) if (!held.has(c)) { held.add(c); send("keydown", c); }
  };
  const rng = s => () => { s = s + 0x6D2B79F5 | 0; let t = Math.imul(s ^ s >>> 15, 1 | s); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; };
  const state = () => {
    const s = window.game.state(), o = { status: s.status, reason: String(s.reason || ""), screen: s.screen || {}, hud: s.hud || {}, target: {} };
    if (!["flying", "landed", "crashed"].includes(s.status)) throw new Error("state().status is " + JSON.stringify(s.status));
    for (const f of FIELDS) { if (!Number.isFinite(s[f])) throw new Error(`state().${f} is ${s[f]}, expected a number`); o[f] = s[f]; }
    for (const f of ["x", "y", "z", "radius"]) { if (!Number.isFinite(s.target?.[f])) throw new Error(`state().target.${f} is ${s.target?.[f]}, expected a number`); o.target[f] = s.target[f]; }
    return JSON.parse(JSON.stringify(o));
  };
  const begin = (mission, seed) => { window.game.manual = true; hold([]); window.game.start(mission, seed); const s = state(); if (s.status !== "flying") throw new Error(`start("${mission}", ${seed}) left the status at ${s.status}`); return s; };
  const step = () => window.game.step(TICK);
  const flightKeys = mission => window.game.controls(mission).filter(c => !c.view).map(c => c.key);

  // The simulated players. Each gets the tick and says which keys to hold.
  const players = {
    idle: () => () => [],
    perfect: allowed => () => ask(allowed),
    // Reacts a quarter of a second late, looks about 7 times a second, and now and then presses the wrong thing.
    human: (allowed, r) => {
      const seen = []; let now = [], slip = 0, wrong = [];
      return i => {
        if (i % 4 === 0) seen.push([i, ask(allowed)]);
        while (seen.length && seen[0][0] <= i - 8) now = seen.shift()[1];
        if (i >= slip && r() < .15 / 30) { slip = i + 9; wrong = r() < .5 ? [] : [allowed[Math.floor(r() * allowed.length)]]; }
        return i < slip ? wrong : now;
      };
    },
    random: (allowed, r) => { let now = []; return i => { if (i % 10 === 0) now = allowed.filter(() => r() < .4); return now; }; },
  };
  let strange = new Set();
  const ask = allowed => {
    const k = window.game.autopilot(); if (!Array.isArray(k)) throw new Error("autopilot() must return an array of keys");
    k.filter(c => !allowed.includes(c)).forEach(c => strange.add(c)); return k.filter(c => allowed.includes(c));
  };

  const fly = (mission, seed, player, limit, detail) => {
    strange = new Set(); const first = begin(mission, seed), allowed = flightKeys(mission), choose = players[player](allowed, rng(seed * 31 + 7));
    const keys = [], trace = detail ? [first] : []; let before = first, s = first, i = 0, last = "", gap = 0, moved = 0, restarted = "";
    for (; i < limit * 30 && s.status === "flying"; i++) {
      const k = [...choose(i)].sort(), j = k.join(); if (j !== last || !i) { keys.push([i, k]); last = j; }
      hold(k); step(); before = s; s = state();
      if (s.t < before.t) { restarted = `the flight started over in mid-air while ${k.join("+") || "no key"} was held`; i++; break; }
      if (s.status === "flying") for (const [p, v] of [["x", "vx"], ["y", "vy"], ["z", "vz"]]) { gap += Math.abs(s[p] - before[p] - (s[v] + before[v]) / 2 * TICK); moved += Math.abs(s[p] - before[p]); }
      if (detail && (i % 3 === 2 || s.status !== "flying")) trace.push(s);
    }
    hold([]); return { mission, seed, outcome: restarted ? "started over" : s.status === "flying" ? "ran out of time" : s.status, reason: restarted || s.reason, ticks: i, keys, trace, before, last: s, strange: [...strange], drift: moved > 1 ? gap / moved : 0 };
  };

  // Follows recorded keys up to a tick, optionally trying one more key from there on.
  const follow = (mission, seed, keys, upto, extra, extraTicks) => {
    begin(mission, seed); let k = 0, now = [];
    for (let i = 0; i < upto; i++) { while (k < keys.length && keys[k][0] <= i) now = keys[k++][1]; hold(now); step(); }
    if (extraTicks) { hold(extra); for (let i = 0; i < extraTicks && state().status === "flying"; i++) step(); }
    const s = state(); hold([]); return s;
  };

  let R = null;   // a flight that is being replayed or flown bit by bit
  window.__h = {
    fly, follow, begin, state, hold, flightKeys,
    crowd: (mission, seeds, player, limit) => seeds.map(s => { const { keys, trace, ...f } = fly(mission, s, player, limit, false); return f; }),
    open: (mission, seed, keys) => { R = { i: 0, k: 0, now: [], keys, trace: [begin(mission, seed)] }; window.game.render(); return R.trace[0]; },
    replay: ticks => { for (let n = 0; n < ticks; n++, R.i++) { while (R.k < R.keys.length && R.keys[R.k][0] <= R.i) R.now = R.keys[R.k++][1]; hold(R.now); step(); } window.game.render(); return state(); },
    advance: (codes, ticks) => {
      const k = [...codes].sort(); if (!R.keys.length || R.keys.at(-1)[1].join() !== k.join()) R.keys.push([R.i, k]);
      let s = state(), before = R.trace.at(-1); hold(k);
      for (let n = 0; n < ticks && s.status === "flying"; n++) { step(); R.i++; before = s; s = state(); if (R.i % 3 === 0 || s.status !== "flying") R.trace.push(s); }
      window.game.render(); return { ...s, before };
    },
    finish: () => { hold([]); return { keys: R.keys, ticks: R.i, trace: R.trace, last: state() }; },
  };
})();
