// Museum Mystery for Android: screens and turns. Copyright (C) 2026 carol. GNU AGPL v3 or later.
"use strict";
let g = null, viewer = 0;
const SND = { dice: [[180,.04],[220,.04],[180,.05],[260,.06]], steps: [[95,.1],[0.01,.1],[95,.1]], tunnel: [[160,.3],[90,.5]], suggest: [[392,.25],[466,.25],[370,.5]], card: [[1400,.06],[900,.08]], pass: [[220,.12],[165,.2]], nobody: [[131,.5],[104,.6]], turn: [[660,.25]], mine: [[660,.16],[880,.35]], accuse: [[147,.2],[147,.2],[117,.6]], win: [[523,.13],[659,.13],[784,.13],[1047,.5]], wrong: [[392,.3],[349,.3],[300,.6]] };
const at = l => l === null ? "at the front entrance" : "in the " + ROOMS[l];
const humans = () => g.players.filter(p => !p.level).length;
const note = (p, c) => p.info[c] ? ", " + p.info[c] : "";
const HELP = "The golden astrolabe was stolen. Three cards are hidden: one suspect, one tool and one room. Cards held by players are not the answer. On your turn, move to a room, then suggest a suspect and a tool. The first player holding one of those cards secretly shows you one. Your notebook remembers cards you have seen. When you are sure, accuse. A wrong accusation puts you out. Rooms next to each other are 2 steps apart. Top row: Clock Tower, Planetarium, Archive. Middle row: Dinosaur Hall, Sculpture Court, Gem Vault. Bottom row: Egyptian Gallery, Gift Shop, Rooftop Cafe. Tunnels join Clock Tower with Rooftop Cafe, and Archive with Egyptian Gallery. The entrance is below the Gift Shop.";
function setup() {
  run(async () => {
    g = null; $("info").textContent = "";
    const saved = store.get("seats", null) || [["Player 1",0,2],["Basil Thorne",2,1],["Felix Okafor",2,3],["Mina Sato",2,4]];
    const box = el("div"), rows = [], extra = [["Ada Quill",2,0],["Viktor Lund",2,5],["Rosa Pike",2,2],["Basil Thorne",2,1],["Felix Okafor",2,3],["Mina Sato",2,4]];
    const defaults = [...saved]; for (const e of extra) if (defaults.length < 6 && !defaults.some(s => s[2] === e[2] || s[0] === e[0])) defaults.push(e);
    while (defaults.length < 6) defaults.push(["Player " + (defaults.length + 1), 2, [0,1,2,3,4,5].find(s => !defaults.some(d => d[2] === s))]);
    const [nl, n] = pickList("Number of players", ["3 players","4 players","5 players","6 players"], saved.length - 3); box.append(nl);
    defaults.forEach((s, i) => { const name = el("input", { type: "text", value: s[0] }), [kl, k] = pickList(`Player ${i+1} is`, ["Human","Computer, easy","Computer, normal","Computer, hard"], s[1]), [cl, c] = pickList(`Player ${i+1} character`, SUSPECTS, s[2]); const f = el("fieldset", {}, el("legend", { textContent: "Player " + (i+1) }), field(`Player ${i+1} name`, name), kl, cl); rows.push([f, name, k, c]); box.append(f); });
    const vis = () => rows.forEach((r, i) => { r[0].hidden = i >= +n.value + 3; }); n.onchange = vis; vis();
    box.append(settingsPanel());
    for (;;) {
      const c = await ask("Set up the players", [["Start game", 1], ["How to play", 2]], box);
      if (c === 2) { await ask(HELP, [["Back", 0]]); continue; }
      const seats = rows.slice(0, +n.value + 3).map(r => [r[1].value.trim() || SUSPECTS[+r[3].value], +r[2].value, +r[3].value]);
      const bad = new Set(seats.map(s => s[2])).size < seats.length ? "Two players have the same character. Please change one." : new Set(seats.map(s => s[0].toLowerCase())).size < seats.length ? "Two players have the same name. Please change one." : !seats.some(s => !s[1]) ? "At least one player must be Human." : "";
      if (bad) { $("latest").textContent = bad; if (native && prefs.speech && !screenReader()) native.speak(bad, prefs.rate, true); continue; }
      store.set("seats", seats); setTimeout(() => run(play)); return;
    }
  });
}
async function look(i, why) { // private screens: pass the phone to the right person
  if (g.players[i].level || i === viewer || humans() < 2) { if (!g.players[i].level) viewer = i; return info(); }
  viewer = -1; $("info").textContent = "";
  await ask(`${why} Please pass the phone to ${g.players[i].name}. Everyone else, look away.`, [[`I am ${g.players[i].name}, show my screen`, 1]]);
  viewer = i; info();
}
function info() {
  const box = $("info"); box.textContent = ""; if (viewer < 0 || !g) return; const p = g.players[viewer];
  const nb = el("details", {}, el("summary", { textContent: `${p.name}'s detective notebook` }));
  ["Suspects","Tools","Rooms"].forEach((t, k) => { nb.append(el("h2", { textContent: t })); for (const c of CATS[k]) { const s = el("select", { onchange: () => { if (s.value) p.info[c] = s.value; else delete p.info[c]; } }); const opts = ["", "marked not it", "marked maybe", "marked solution"]; if (p.info[c] && !opts.includes(p.info[c])) opts.push(p.info[c]); opts.forEach(o => s.append(el("option", { value: o, textContent: o || "still possible" }))); s.value = p.info[c] || ""; nb.append(field(CARDS[c], s)); } });
  const wh = el("details", {}, el("summary", { textContent: "Where everyone is" }), ...g.players.map((q, i) => el("p", { textContent: `${q.name}, playing ${SUSPECTS[q.suspect]}, is ${at(g.where(i))}, with ${q.hand.length} cards${q.out ? ", out of the game" : ""}.` })), ...SUSPECTS.map((s, k) => g.players.some(q => q.suspect === k) ? "" : el("p", { textContent: `${s} is ${at(g.loc[k])}.` })));
  box.append(el("p", { textContent: "Your cards: " + joinAnd(p.hand.map(c => CARDS[c])) + "." }), nb, wh, button("New game", () => { if (confirm("Leave this mystery?")) setup(); }));
}
async function choosing(prompt, cats, ok) {
  const p = g.players[g.cur], box = el("div"), sel = cats.map(k => { const items = CATS[k], first = Math.max(0, items.findIndex(c => !p.info[c])), [l, s] = pickList(["Suspect","Tool","Room"][k], items.map(c => CARDS[c] + note(p, c)), first); box.append(l); return () => items[+s.value]; });
  return await ask(prompt, [[ok, true], ["Cancel", false]], box) ? sel.map(f => f()) : null;
}
async function suggest(i, cards) {
  const p = g.players[i], res = []; let shown = null;
  await post(`${p.name} suggests: ${CARDS[cards[0]]}, with the ${CARDS[cards[1]]}, in the ${CARDS[cards[2]]}.`, SND.suggest);
  g.summon(cards[0], cards[2] - R0, i);
  for (const q of g.after(i)) {
    const qp = g.players[q], m = g.matches(q, cards);
    if (!m.length) { res.push([q, null]); await post(`${qp.name} cannot disprove it.`, SND.pass); continue; }
    if (qp.level) shown = qp.brain.show(i, m);
    else {
      await look(q, `${qp.name} must show ${p.name} a card.`);
      shown = m.length > 1 ? await ask(`${qp.name}, choose which card to show ${p.name}.`, m.map(c => [CARDS[c], c])) : (await ask(`${qp.name}, you show ${p.name} the card ${CARDS[m[0]]}.`, [["OK", 0]]), m[0]);
    }
    res.push([q, shown]); await post(`${qp.name} shows a card to ${p.name}.`, SND.card);
    if (!p.level) { await look(i, `${qp.name} has a card to show ${p.name}.`); p.info[shown] = "shown by " + qp.name; info(); await ask(`${qp.name} showed you: ${CARDS[shown]}.`, [["OK", 0]]); }
    break;
  }
  if (shown === null) await post("No one could prove that suggestion wrong!", SND.nobody);
  g.players.forEach(q => { if (q.brain) q.brain.observe(i, cards, res); });
}
async function accuse(i, cards) {
  const p = g.players[i], a = g.solution;
  await post(`${p.name} makes an accusation! ${CARDS[cards[0]]}, with the ${CARDS[cards[1]]}, in the ${CARDS[cards[2]]}.`, SND.accuse);
  if (g.check(cards)) { await finish(i, `${p.name} is right!`); return true; }
  p.out = true; await post(`${p.name} is wrong, and is out of the case, but will still show cards.`, SND.wrong);
  if (!p.level) await ask(`Only you see the case file. It holds ${CARDS[a[0]]}, the ${CARDS[a[1]]}, and the ${CARDS[a[2]]}.`, [["OK", 0]]);
  const left = g.players.filter(q => !q.out);
  if (left.length === 1) { await finish(g.players.indexOf(left[0]), `Everyone else is out, so ${left[0].name} wins!`); return true; }
  return false;
}
async function finish(w, head) {
  const a = g.solution; $("info").textContent = ""; tone(w !== null && !g.players[w].level ? SND.win : SND.wrong);
  const c = await ask(`${head} ${CARDS[a[0]]} took the golden astrolabe with the ${CARDS[a[1]]} in the ${CARDS[a[2]]}. The case took ${g.turn} turns.`, [["Play again", 1], ["Change players", 2]]);
  setTimeout(() => c === 1 ? run(play) : setup());
}
async function walk(i, r) { g.move(i, r); info(); await post(`${g.players[i].name} walks to the ${ROOMS[r]}.`, SND.steps); }
async function tunnel(i) { const t = g.tunnel(i); g.move(i, t); info(); await post(`${g.players[i].name} takes the secret tunnel to the ${ROOMS[t]}.`, SND.tunnel); }
async function roll(i) { const a = rnd(6) + 1, b = rnd(6) + 1; await post(`${g.players[i].name} rolls ${a} and ${b}, total ${a + b}.`, SND.dice); return a + b; }
async function humanAccuse(i) { const c = await choosing("Accuse only when you are sure. If you are wrong, you are out.", [0,1,2], "Accuse"); return c ? (await accuse(i, c) ? "over" : "done") : null; }
async function humanTurn(i) {
  const p = g.players[i]; await look(i, `It is ${p.name}'s turn.`); tone(SND.mine);
  for (;;) {
    const o = [["Roll the dice", "roll"]]; if (g.tunnel(i) !== null) o.push([`Secret tunnel to the ${ROOMS[g.tunnel(i)]}`, "tunnel"]); if (p.summoned && g.where(i) !== null) o.push(["Stay here", "stay"]); o.push(["Accuse", "accuse"]);
    const c = await ask(`Your turn, ${p.name}. You are ${at(g.where(i))}.`, o);
    if (c === "accuse") { const r = await humanAccuse(i); if (r) return r; continue; }
    if (c === "roll") { const n = await roll(i); const r = await ask("Choose a room", g.reachable(i, n).map(r => [`${ROOMS[r]}, ${distance(g.where(i), r)} steps${note(p, R0 + r)}`, r])); await walk(i, r); }
    else if (c === "tunnel") await tunnel(i); else p.summoned = false;
    break;
  }
  let canSuggest = true;
  for (;;) {
    const c = await ask(`You are ${at(g.where(i))}.`, [...(canSuggest ? [["Suggest", "s"]] : []), ["Accuse", "a"], ["End turn", "e"]]);
    if (c === "e") return "done";
    if (c === "a") { const r = await humanAccuse(i); if (r) return r; continue; }
    const s = await choosing(`Who took the astrolabe ${at(g.where(i))}, and with what tool?`, [0,1], "Suggest");
    if (s) { canSuggest = false; await suggest(i, [...s, R0 + g.where(i)]); }
  }
}
async function computerTurn(i) {
  const p = g.players[i], b = p.brain; await post(`${p.name}'s turn, ${at(g.where(i))}.`, SND.turn);
  b.deduce(); if (b.solved()) return await accuse(i, b.answer()) ? "over" : "done";
  const here = g.where(i), t = g.tunnel(i);
  if (p.summoned && here !== null && b.score(here) >= 10) { p.summoned = false; await post(`${p.name} stays ${at(here)}.`); }
  else if (t !== null && b.score(t) >= 10 && b.score(t) > b.score(here) && Math.random() < .8) await tunnel(i);
  else { const n = await roll(i); await walk(i, g.reachable(i, n).map(r => [b.score(r) + Math.random() * 3, r]).sort((x, y) => y[0] - x[0])[0][1]); }
  await suggest(i, [b.pick(0), b.pick(1), R0 + g.where(i)]);
  b.deduce(); if (b.solved()) return await accuse(i, b.answer()) ? "over" : "done";
  return "done";
}
async function play() {
  g = new Game(store.get("seats", []).map(([name, level, suspect]) => ({ name, level, suspect }))); viewer = humans() > 1 ? -1 : g.players.findIndex(p => !p.level); info();
  await post("A new mystery begins. The golden astrolabe has been stolen! " + g.players.map(p => `${p.name} as ${SUSPECTS[p.suspect]}`).join(", ") + ".");
  if (viewer >= 0) await post("Your cards are " + joinAnd(g.players[viewer].hand.map(c => CARDS[c])) + ".");
  for (;;) {
    if (g.turn > 400) return finish(null, "The case went cold.");
    const r = await (g.players[g.cur].level ? computerTurn(g.cur) : humanTurn(g.cur)); if (r === "over") return; g.next(); info();
  }
}
window.appBack = () => { if (!g) return false; if (confirm("Leave this mystery?")) setup(); return true; };
setup();
