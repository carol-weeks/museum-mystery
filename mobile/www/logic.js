// Museum Mystery rules. Copyright (C) 2026 carol. GNU AGPL v3 or later.
"use strict";
const SUSPECTS = ["Ada Quill","Basil Thorne","Rosa Pike","Felix Okafor","Mina Sato","Viktor Lund"];
const TOOLS = ["Glass Cutter","Grappling Hook","Fake Key Card","Smoke Pellet","Crowbar","Toy Drone"];
const ROOMS = ["Clock Tower","Planetarium","Archive","Dinosaur Hall","Sculpture Court","Gem Vault","Egyptian Gallery","Gift Shop","Rooftop Cafe"];
const CARDS = [...SUSPECTS, ...TOOLS, ...ROOMS], TUNNELS = { 0: 8, 8: 0, 2: 6, 6: 2 }, T0 = 6, R0 = 12, ENV = -1;
const CATS = [[0,1,2,3,4,5],[6,7,8,9,10,11],[12,13,14,15,16,17,18,19,20]];
const catOf = c => c < T0 ? 0 : c < R0 ? 1 : 2;
const rnd = n => Math.floor(Math.random() * n), choose = a => a[rnd(a.length)];
const mix = a => { for (let i = a.length - 1; i > 0; i--) { const j = rnd(i + 1); [a[i], a[j]] = [a[j], a[i]]; } return a; };
const posOf = l => l === null ? [3, 1] : [Math.floor(l / 3), l % 3];
const distance = (a, b) => { const [r, c] = posOf(a), [s, d] = posOf(b); return (Math.abs(r - s) + Math.abs(c - d)) * 2; };
class Brain {
  constructor(me, sizes, hand, level) { this.me = me; this.sizes = sizes; this.n = sizes.length; this.level = level; this.owner = Array(21).fill(null); this.lack = sizes.map(() => new Set()); this.cons = []; this.shown = sizes.map(() => new Set()); for (let c = 0; c < 21; c++) hand.includes(c) ? this.own(c, me) : this.lack[me].add(c); }
  own(c, p) { if (this.owner[c] !== null) return false; this.owner[c] = p; this.lack.forEach((s, q) => { if (q !== p) s.add(c); }); return true; }
  observe(by, cards, res) {
    for (const [q, card] of res) {
      if (q === this.me) { if (card !== null) this.shown[by].add(card); }
      else if (card === null) { if (!(this.level === 1 && Math.random() < .25)) cards.forEach(c => this.lack[q].add(c)); }
      else if (by === this.me) this.own(card, q);
      else if (this.level >= 2) this.cons.push([q, cards]);
    }
    this.deduce();
  }
  env(k) { const c = CATS[k].find(c => this.owner[c] === ENV); return c === undefined ? null : c; }
  unknown(c) { return this.owner[c] === null && this.env(catOf(c)) === null; }
  solved() { return [0,1,2].every(k => this.env(k) !== null); }
  answer() { return [0,1,2].map(k => this.env(k)); }
  deduce() {
    let ch = true;
    while (ch) {
      ch = false;
      if (this.level >= 2) {
        for (const [q, cards] of this.cons) { if (cards.some(c => this.owner[c] === q)) continue; const p = cards.filter(c => !this.lack[q].has(c) && this.owner[c] === null); if (p.length === 1 && this.own(p[0], q)) ch = true; }
        for (let q = 0; q < this.n; q++) {
          if (this.owner.filter(o => o === q).length === this.sizes[q]) for (let c = 0; c < 21; c++) if (this.owner[c] !== q && !this.lack[q].has(c)) { this.lack[q].add(c); ch = true; }
          const free = [...Array(21).keys()].filter(c => !this.lack[q].has(c));
          if (free.length === this.sizes[q]) for (const c of free) if (this.own(c, q)) ch = true;
        }
      }
      for (let c = 0; c < 21; c++) if (this.owner[c] === null && this.lack.every(s => s.has(c)) && this.own(c, ENV)) ch = true;
      for (let k = 0; k < 3; k++) if (this.env(k) === null) { const o = CATS[k].filter(c => this.owner[c] === null); if (o.length === 1 && this.own(o[0], ENV)) ch = true; }
    }
  }
  score(room) { if (room === null) return -1; const c = R0 + room; return this.unknown(c) ? 10 : this.owner[c] === ENV ? 6 : this.owner[c] === this.me ? (this.level === 3 ? 4 : 2) : 0; }
  pick(k) {
    const cand = CATS[k].filter(c => this.unknown(c));
    if (cand.length) { if (this.level < 3) return choose(cand); const v = c => this.lack.filter(s => s.has(c)).length, m = Math.max(...cand.map(v)); return choose(cand.filter(c => v(c) === m)); }
    const pool = CATS[k].filter(c => this.owner[c] === this.me || this.owner[c] === ENV); return choose(pool.length ? pool : CATS[k]);
  }
  show(to, opts) { const k = opts.filter(c => this.shown[to].has(c)), c = choose(k.length ? k : opts); this.shown[to].add(c); return c; }
}
class Game {
  constructor(seats) { // seats: [{name, suspect, level}]
    this.players = seats.map(s => ({ ...s, hand: [], out: false, summoned: false, info: {} }));
    this.solution = CATS.map(choose);
    mix([...Array(21).keys()].filter(c => !this.solution.includes(c))).forEach((c, i) => this.players[i % seats.length].hand.push(c));
    this.players.forEach(p => { p.hand.sort((a, b) => a - b); p.hand.forEach(c => { p.info[c] = "your card"; }); });
    this.loc = SUSPECTS.map((_, s) => seats.some(p => p.suspect === s) ? null : rnd(9));
    this.cur = 0; this.turn = 1;
    const sizes = this.players.map(p => p.hand.length);
    this.players.forEach((p, i) => { if (p.level) p.brain = new Brain(i, sizes, p.hand, p.level); });
  }
  where(i) { return this.loc[this.players[i].suspect]; }
  reachable(i, roll) { const h = this.where(i); return [...Array(9).keys()].filter(r => r !== h && distance(h, r) <= roll).sort((a, b) => distance(h, a) - distance(h, b)); }
  tunnel(i) { const h = this.where(i); return h === null || TUNNELS[h] === undefined ? null : TUNNELS[h]; }
  move(i, r) { this.loc[this.players[i].suspect] = r; this.players[i].summoned = false; }
  summon(s, room, by) { const moved = this.loc[s] !== room; this.loc[s] = room; if (moved) this.players.forEach((p, i) => { if (p.suspect === s && i !== by) p.summoned = true; }); return moved; }
  after(i) { const n = this.players.length; return [...Array(n - 1).keys()].map(k => (i + k + 1) % n); }
  matches(q, cards) { return this.players[q].hand.filter(c => cards.includes(c)); }
  next() { do { this.cur = (this.cur + 1) % this.players.length; } while (this.players[this.cur].out); this.turn++; }
  check(cards) { return cards.every((c, k) => c === this.solution[k]); }
}
if (typeof module !== "undefined") module.exports = { Game, R0, rnd };
