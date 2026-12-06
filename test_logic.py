"""Plays many computer-only games to check the rules and the computer detectives."""
import os
import random
import sys

os.environ.setdefault("GDK_BACKEND", "x11")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import museum_mystery as mm  # noqa: E402


def play(seed, n, levels):
    rng = random.Random(seed)
    players = [mm.Player(f"P{i}", s, levels[i % len(levels)])
               for i, s in enumerate(rng.sample(range(6), n))]
    g = mm.Game(players, rng)
    assert sorted(c for p in players for c in p.hand) == sorted(
        c for c in range(21) if c not in g.solution)
    while g.turn < 2000:
        i = g.cur
        p = players[i]
        b = p.brain
        b.deduce()
        for c in range(21):  # the brain must never believe something false
            o = b.owner[c]
            if o == mm.ENV:
                assert c in g.solution, (seed, c)
            elif o is not None:
                assert c in players[o].hand, (seed, c, o)
        if b.solved():
            assert g.check(b.answer())
            return g.turn, i
        roll = rng.randint(1, 6) + rng.randint(1, 6)
        opts = g.reachable(i, roll)
        assert opts, "always somewhere to go"
        g.move(i, max(opts, key=lambda dr: b.room_score(dr[1]) + rng.random() * 3)[1])
        s, t = b.plan_suggestion()
        cards = (s, t, mm.R0 + g.loc(i))
        g.summon(s, g.loc(i), i)
        responses = []
        for q in g.order_after(i):
            m = g.matches(q, cards)
            if m:
                responses.append((q, players[q].brain.choose_show(i, m)))
                break
            responses.append((q, None))
        for pl in players:
            pl.brain.observe(i, cards, responses)
        g.next_turn()
    raise AssertionError(f"game {seed} never ended")


if __name__ == "__main__":
    for levels in ([1], [2], [3], [1, 2, 3]):
        turns = [play(seed, 3 + seed % 4, levels)[0] for seed in range(300)]
        print(f"levels {levels}: 300 games ok, average {sum(turns) / len(turns):.1f} turns, "
              f"longest {max(turns)}")
    import itertools
    perms = list(itertools.permutations([1, 2, 3]))
    wins = {1: 0, 2: 0, 3: 0}
    for seed in range(600):
        levels = list(perms[seed % 6])
        _, w = play(seed, 3, levels)
        wins[levels[w]] += 1
    print("wins by level in fair 3-player games (easy, normal, hard):", wins)
