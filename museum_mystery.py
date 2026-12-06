#!/usr/bin/env python3
"""Museum Mystery - an accessible deduction board game for GTK3.

The golden astrolabe has vanished from the city museum overnight.
Work out WHO took it, WITH WHAT tool, and IN WHICH room.

Made for blind and sighted players:
  * every action has a one-key shortcut and a button
  * events are spoken with a built-in voice (espeak-ng) and shown as text,
    so screen readers such as Orca can read them too
  * the focused control can be spoken by the built-in voice
  * sound effects for dice, footsteps, doors, tunnels, cards and more
  * large text and high contrast options
  * play alone against computer detectives, or pass the computer around
    between several people (hot seat), with private "pass to" screens

Copyright (C) 2026 carol. Licensed under the GNU AGPL version 3 or later.
"""

import json
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import wave

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

import app_voices  # noqa: E402

try:
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst  # noqa: E402
    Gst.init(None)
except (ValueError, ImportError):
    Gst = None

APP_NAME = "Museum Mystery"
VERSION = "1.0.0"

# --------------------------------------------------------------------------
# The cards
# --------------------------------------------------------------------------
SUSPECTS = [
    ("Ada Quill", "the curator", (0.66, 0.40, 0.90)),
    ("Basil Thorne", "the art dealer", (0.90, 0.28, 0.28)),
    ("Rosa Pike", "the night guard", (0.25, 0.55, 0.98)),
    ("Felix Okafor", "the painting restorer", (0.25, 0.78, 0.38)),
    ("Mina Sato", "the tour guide", (0.98, 0.62, 0.15)),
    ("Viktor Lund", "the security engineer", (0.70, 0.70, 0.70)),
]
TOOLS = ["Glass Cutter", "Grappling Hook", "Fake Key Card",
         "Smoke Pellet", "Crowbar", "Toy Drone"]
# name, row, column on the 3 by 3 museum map
ROOMS = [
    ("Clock Tower", 0, 0), ("Planetarium", 0, 1), ("Archive", 0, 2),
    ("Dinosaur Hall", 1, 0), ("Sculpture Court", 1, 1), ("Gem Vault", 1, 2),
    ("Egyptian Gallery", 2, 0), ("Gift Shop", 2, 1), ("Rooftop Cafe", 2, 2),
]
TUNNELS = {0: 8, 8: 0, 2: 6, 6: 2}     # secret maintenance tunnels between corners
ENTRANCE = (3, 1)                      # the front door, below the Gift Shop
STEP = 2                               # dice steps between neighbouring rooms

T0, R0 = 6, 12                         # first tool card, first room card
NCARDS = 21
CATS = (range(0, 6), range(6, 12), range(12, 21))
CAT_NAMES = ("Suspects", "Tools", "Rooms")
ENV = -1                               # "this card is in the case file"

MARKS = ["Unknown", "Not it", "Maybe", "Solution"]
LEVELS = ["Human", "Computer, easy", "Computer, normal", "Computer, hard"]
SPEEDS = {"Slow": 1600, "Normal": 900, "Fast": 350}


def card_name(c):
    if c < T0:
        return SUSPECTS[c][0]
    if c < R0:
        return TOOLS[c - T0]
    return ROOMS[c - R0][0]


def card_cat(c):
    return 0 if c < T0 else 1 if c < R0 else 2


def the(c):
    """Card name with an article where it reads naturally."""
    return card_name(c) if c < T0 else "the " + card_name(c)


def room_pos(loc):
    return ENTRANCE if loc is None else (ROOMS[loc][1], ROOMS[loc][2])


def distance(a, b):
    (r1, c1), (r2, c2) = room_pos(a), room_pos(b)
    return (abs(r1 - r2) + abs(c1 - c2)) * STEP


def where(loc):
    return "at the front entrance" if loc is None else "in the " + ROOMS[loc][0]


def join_and(items):
    items = list(items)
    if not items:
        return "nothing"
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]


# --------------------------------------------------------------------------
# Game rules (no GTK in here, so it can be tested on its own)
# --------------------------------------------------------------------------
class Player:
    def __init__(self, name, suspect, level):
        self.name = name
        self.suspect = suspect
        self.level = level            # 0 human, 1 easy, 2 normal, 3 hard
        self.hand = []
        self.out = False
        self.summoned = False         # moved into a room by someone's suggestion
        self.brain = None
        self.marks = {}               # notebook marks (humans)
        self.info = {}                # notebook notes (humans)

    @property
    def human(self):
        return self.level == 0


class Game:
    def __init__(self, players, rng=None):
        self.rng = rng or random.Random()
        self.players = players
        r = self.rng
        self.solution = (r.randrange(6), T0 + r.randrange(6), R0 + r.randrange(9))
        rest = [c for c in range(NCARDS) if c not in self.solution]
        r.shuffle(rest)
        for i, c in enumerate(rest):
            players[i % len(players)].hand.append(c)
        for p in players:
            p.hand.sort()
        used = {p.suspect for p in players}
        self.sus_loc = [None if s in used else r.randrange(9) for s in range(6)]
        self.tool_loc = r.sample(range(9), 6)
        self.cur = 0
        self.turn = 1
        self.over = False
        self.winner = None
        sizes = [len(p.hand) for p in players]
        for i, p in enumerate(players):
            if not p.human:
                p.brain = Brain(i, sizes, p.hand, p.level, self.rng)

    def loc(self, i):
        return self.sus_loc[self.players[i].suspect]

    def reachable(self, i, roll):
        here = self.loc(i)
        return sorted((distance(here, r), r) for r in range(9)
                      if r != here and distance(here, r) <= roll)

    def tunnel_to(self, i):
        here = self.loc(i)
        return None if here is None else TUNNELS.get(here)

    def move(self, i, room):
        self.sus_loc[self.players[i].suspect] = room
        self.players[i].summoned = False

    def summon(self, suspect, room, by):
        """A suggestion brings the suspect token (and the tool) into the room."""
        moved = self.sus_loc[suspect] != room
        self.sus_loc[suspect] = room
        for i, p in enumerate(self.players):
            if p.suspect == suspect and i != by and moved:
                p.summoned = True
        return moved

    def order_after(self, i):
        n = len(self.players)
        return [(i + k) % n for k in range(1, n)]

    def matches(self, q, cards):
        return [c for c in self.players[q].hand if c in cards]

    def active(self):
        return [i for i, p in enumerate(self.players) if not p.out]

    def next_turn(self):
        n = len(self.players)
        for k in range(1, n + 1):
            j = (self.cur + k) % n
            if not self.players[j].out:
                self.cur = j
                break
        self.turn += 1

    def check(self, cards):
        return tuple(cards) == self.solution


class Brain:
    """What a computer detective knows, and how it reasons."""

    def __init__(self, me, sizes, hand, level, rng):
        self.me = me
        self.n = len(sizes)
        self.sizes = sizes
        self.level = level
        self.rng = rng
        self.owner = [None] * NCARDS
        self.lack = [set() for _ in range(self.n)]
        self.cons = []                       # (player, cards): holds at least one
        self.shown_to = [set() for _ in range(self.n)]
        for c in range(NCARDS):
            if c in hand:
                self.set_owner(c, me)
            else:
                self.lack[me].add(c)

    def set_owner(self, c, p):
        if self.owner[c] is not None:
            return False
        self.owner[c] = p
        for q in range(self.n):
            if q != p:
                self.lack[q].add(c)
        return True

    # observations -------------------------------------------------------
    def note_pass(self, q, cards):
        if self.level == 1 and self.rng.random() < 0.25:
            return                            # easy detectives forget things
        self.lack[q].update(cards)

    def note_shown(self, q, card):
        self.set_owner(card, q)

    def note_hidden_show(self, q, cards):
        if self.level >= 2:
            self.cons.append((q, set(cards)))

    def observe(self, suggester, cards, responses):
        for q, card in responses:
            if q == self.me:
                if card is not None:
                    self.shown_to[suggester].add(card)
            elif card is None:
                self.note_pass(q, cards)
            elif suggester == self.me:
                self.note_shown(q, card)
            else:
                self.note_hidden_show(q, cards)
        self.deduce()

    # reasoning ----------------------------------------------------------
    def env(self, cat):
        for c in CATS[cat]:
            if self.owner[c] == ENV:
                return c
        return None

    def unknown(self, c):
        return self.owner[c] is None and self.env(card_cat(c)) is None

    def solved(self):
        return all(self.env(k) is not None for k in range(3))

    def deduce(self):
        changed = True
        while changed:
            changed = False
            if self.level >= 2:
                for q, cards in self.cons:
                    if any(self.owner[c] == q for c in cards):
                        continue
                    poss = [c for c in cards if c not in self.lack[q] and self.owner[c] is None]
                    if len(poss) == 1:
                        changed |= self.set_owner(poss[0], q)
                for q in range(self.n):
                    held = [c for c in range(NCARDS) if self.owner[c] == q]
                    if len(held) == self.sizes[q]:
                        for c in range(NCARDS):
                            if self.owner[c] != q and c not in self.lack[q]:
                                self.lack[q].add(c)
                                changed = True
                    free = [c for c in range(NCARDS) if c not in self.lack[q]]
                    if len(free) == self.sizes[q]:
                        for c in free:
                            changed |= self.set_owner(c, q)
            for c in range(NCARDS):
                if self.owner[c] is None and all(c in self.lack[q] for q in range(self.n)):
                    changed |= self.set_owner(c, ENV)
            for k in range(3):
                if self.env(k) is None:
                    open_cards = [c for c in CATS[k] if self.owner[c] is None]
                    if len(open_cards) == 1:
                        changed |= self.set_owner(open_cards[0], ENV)

    # decisions ----------------------------------------------------------
    def room_score(self, room):
        if room is None:
            return -1
        c = R0 + room
        if self.unknown(c):
            return 10
        if self.owner[c] == ENV:
            return 6
        if self.owner[c] == self.me:
            return 4 if self.level == 3 else 2
        return 0

    def pick(self, cat):
        cand = [c for c in CATS[cat] if self.unknown(c)]
        if cand:
            if self.level == 3:
                # ask about the card the most players are known NOT to hold:
                # it is the likeliest to be in the case file, so answers count most
                return max(cand, key=lambda c: (sum(c in s for s in self.lack), self.rng.random()))
            return self.rng.choice(cand)
        e = self.env(cat)
        pool = [e] if e is not None else []
        pool += [c for c in CATS[cat] if self.owner[c] == self.me]
        return self.rng.choice(pool) if pool else self.rng.choice(list(CATS[cat]))

    def plan_suggestion(self):
        return self.pick(0), self.pick(1)

    def choose_show(self, suggester, options):
        known = [c for c in options if c in self.shown_to[suggester]]
        card = self.rng.choice(known or options)
        self.shown_to[suggester].add(card)
        return card

    def answer(self):
        return tuple(self.env(k) for k in range(3))


# --------------------------------------------------------------------------
# Speech and sound
# --------------------------------------------------------------------------
class Speaker:
    """The voice chosen in app_voices. Messages queue up; urgent ones interrupt."""

    def __init__(self):
        self.exe = shutil.which("espeak-ng") or shutil.which("espeak")
        self.proc = None
        self.rate = 175
        self.enabled = True
        self.queue = []
        self.last = ""

    def busy(self):
        return (self.proc is not None and self.proc.poll() is None) or bool(self.queue)

    def say(self, text, urgent=False):
        if not text:
            return
        self.last = text
        if not self.exe or not self.enabled:
            return
        if urgent:
            self.stop()
        self.queue.append(text)
        self.pump()

    def pump(self):
        if self.queue and not (self.proc is not None and self.proc.poll() is None):
            text = self.queue.pop(0)
            try:
                self.proc = app_voices.start(text, self.rate)
            except OSError:
                self.proc = None
        return True

    def stop(self):
        self.queue.clear()
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
        self.proc = None


class Sounds:
    """Sound effects, synthesised once into small WAV files and played with GStreamer."""
    RATE = 22050

    def __init__(self):
        self.enabled = True
        self.playing = []
        self.dir = os.path.join(GLib.get_user_cache_dir(), "museum-mystery", "sounds-1")
        self.ok = Gst is not None and Gst.ElementFactory.find("playbin") is not None
        if self.ok:
            try:
                self.make_all()
            except OSError:
                self.ok = False

    # synthesis helpers --------------------------------------------------
    def tone(self, freq, dur, vol=0.4, wave_kind="sine", decay=6.0, f_end=None, attack=0.008):
        n = int(self.RATE * dur)
        out, ph = [], 0.0
        for i in range(n):
            t = i / self.RATE
            f = freq if f_end is None else freq + (f_end - freq) * i / n
            ph += 2 * math.pi * f / self.RATE
            if wave_kind == "square":
                s = 1.0 if math.sin(ph) >= 0 else -1.0
                s *= 0.5
            elif wave_kind == "tri":
                s = 2 / math.pi * math.asin(math.sin(ph))
            else:
                s = math.sin(ph) + 0.25 * math.sin(2 * ph)
            env = min(1.0, t / attack) * math.exp(-t * decay) * min(1.0, (dur - t) * 40)
            out.append(s * env * vol)
        return out

    def noise(self, dur, vol=0.4, decay=20.0, smooth=1, rng=random.Random(7), swell=False):
        n = int(self.RATE * dur)
        raw = [rng.uniform(-1, 1) for _ in range(n)]
        if smooth > 1:
            acc, buf = 0.0, []
            for i, v in enumerate(raw):
                acc += v
                if i >= smooth:
                    acc -= raw[i - smooth]
                buf.append(acc / smooth)
            raw = buf
        out = []
        for i, v in enumerate(raw):
            t = i / self.RATE
            env = math.sin(math.pi * t / dur) if swell else math.exp(-t * decay)
            out.append(v * env * vol * (1.6 if smooth > 1 else 1))
        return out

    def mix(self, parts, length=None):
        end = max(int(off * self.RATE) + len(s) for off, s in parts)
        buf = [0.0] * (length or end)
        for off, s in parts:
            o = int(off * self.RATE)
            for i, v in enumerate(s):
                if o + i < len(buf):
                    buf[o + i] += v
        return buf

    def write(self, name, samples):
        path = os.path.join(self.dir, name + ".wav")
        if os.path.exists(path):
            return
        with wave.open(path + ".tmp", "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self.RATE)
            w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, v)) * 30000))
                                   for v in samples))
        os.replace(path + ".tmp", path)

    def make_all(self):
        os.makedirs(self.dir, exist_ok=True)
        names = ["dice", "steps", "door", "tunnel", "suggest", "card", "pass",
                 "nobody", "turn", "yourturn", "accuse", "win", "wrong", "notebook", "handoff"]
        if all(os.path.exists(os.path.join(self.dir, n + ".wav")) for n in names):
            return
        m, t, nz = self.mix, self.tone, self.noise
        clicks, at = [], 0.0
        for k in range(9):
            clicks.append((at, nz(0.03, 0.55, 90)))
            clicks.append((at, t(180 + 40 * (k % 3), 0.03, 0.25, "square", 60)))
            at += 0.04 + k * 0.012
        self.write("dice", m(clicks))
        self.write("steps", m([(i * 0.22, t(95, 0.12, 0.6, "sine", 30) )
                               for i in range(4)] + [(i * 0.22, nz(0.05, 0.25, 60, 12)) for i in range(4)]))
        self.write("door", m([(0, t(300, 0.45, 0.18, "tri", 3, 520)),
                              (0.05, t(340, 0.4, 0.1, "square", 4, 470)),
                              (0.45, t(70, 0.25, 0.7, "sine", 14)),
                              (0.45, nz(0.12, 0.35, 30, 20))]))
        self.write("tunnel", m([(0, nz(1.1, 0.5, 0, 30, swell=True)),
                                (0, t(160, 1.1, 0.12, "sine", 1.2, 60))]))
        self.write("suggest", m([(0, t(392, 0.35, 0.35, "tri", 5)),
                                 (0.28, t(466, 0.35, 0.35, "tri", 5)),
                                 (0.56, t(370, 0.7, 0.35, "tri", 3))]))
        self.write("card", m([(0, nz(0.07, 0.6, 50, 3)), (0.09, nz(0.1, 0.5, 35, 2)),
                              (0.09, t(1400, 0.06, 0.1, "sine", 50))]))
        self.write("pass", m([(0, t(220, 0.18, 0.35, "sine", 12)), (0.12, t(165, 0.25, 0.35, "sine", 10))]))
        self.write("nobody", m([(0, t(110, 1.2, 0.3, "tri", 1.5)), (0, t(131, 1.2, 0.25, "tri", 1.5)),
                                (0, t(156, 1.2, 0.22, "tri", 1.5)), (0.6, t(104, 0.9, 0.3, "tri", 2))]))
        self.write("turn", t(660, 0.5, 0.25, "sine", 6))
        self.write("yourturn", m([(0, t(660, 0.35, 0.3, "sine", 7)), (0.16, t(880, 0.55, 0.3, "sine", 5))]))
        self.write("accuse", m([(0, t(147, 0.2, 0.45, "square", 4)), (0.22, t(147, 0.2, 0.45, "square", 4)),
                                (0.44, t(147, 0.2, 0.45, "square", 4)), (0.66, t(117, 0.9, 0.45, "square", 2))]))
        self.write("win", m([(i * 0.13, t(f, 0.5, 0.3, "tri", 4))
                             for i, f in enumerate([523, 659, 784, 1047, 784, 1047])] +
                            [(0.8, t(1047, 0.9, 0.25, "tri", 2)), (0.8, t(659, 0.9, 0.2, "tri", 2))]))
        self.write("wrong", m([(0, t(392, 0.35, 0.35, "square", 3, 370)), (0.35, t(370, 0.35, 0.35, "square", 3, 349)),
                               (0.7, t(349, 0.9, 0.35, "square", 2, 300))]))
        self.write("notebook", m([(0, nz(0.15, 0.4, 25, 4)), (0.05, t(900, 0.05, 0.08, "sine", 40))]))
        self.write("handoff", m([(0, t(523, 0.25, 0.3, "sine", 8)), (0.15, t(392, 0.4, 0.3, "sine", 6))]))

    def play(self, name):
        if not (self.ok and self.enabled):
            return
        pb = Gst.ElementFactory.make("playbin", None)
        if pb is None:
            return
        pb.set_property("uri", GLib.filename_to_uri(os.path.join(self.dir, name + ".wav"), None))
        bus = pb.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self.on_message, pb)
        self.playing.append(pb)
        pb.set_state(Gst.State.PLAYING)

    def on_message(self, bus, msg, pb):
        if msg.type in (Gst.MessageType.EOS, Gst.MessageType.ERROR):
            pb.set_state(Gst.State.NULL)
            bus.remove_signal_watch()
            if pb in self.playing:
                self.playing.remove(pb)


def screen_reader_running():
    try:
        return subprocess.run(["pgrep", "-x", "orca"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0
    except OSError:
        return False


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
CONFIG = os.path.join(GLib.get_user_config_dir(), "museum-mystery", "settings.json")
DEFAULTS = {"speech": True, "speak_focus": None, "sounds": True, "large": False,
            "contrast": False, "auto_notes": True, "rate": 175, "speed": "Normal",
            "seats": None}


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(CONFIG) as f:
            s.update(json.load(f))
    except (OSError, ValueError):
        pass
    if s["speak_focus"] is None:
        s["speak_focus"] = not screen_reader_running()
    return s


def save_settings(s):
    try:
        os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
        with open(CONFIG, "w") as f:
            json.dump(s, f, indent=1)
    except OSError:
        pass


HELP = """HOW TO PLAY MUSEUM MYSTERY

The golden astrolabe was stolen from the museum last night. Three cards are
hidden in the case file: one suspect, one tool and one room. Be the first to
work out all three.

The other cards are dealt to the players. If you hold a card, it is NOT in the
case file. Your cards are listed on the right of the game screen.

ON YOUR TURN
1. Move. Roll the dice (R) and pick a room you can reach. Rooms next to each
   other are 2 steps apart, so you can always reach a neighbouring room.
   Corner rooms have secret tunnels to the opposite corner (T) - take the
   tunnel instead of rolling. If another detective's suggestion moved you
   into a room, you may stay there (Y).
2. Suggest (S). In the room you are in, name a suspect and a tool. Going
   around the table, the first player holding one of those three cards must
   secretly show you one of them. Everyone else only learns that a card was shown.
3. Accuse (A) when you are sure. Name a suspect, a tool and a room. If you are
   right, you win. If you are wrong, you are out, but you still show cards.
4. End your turn (E).

Use your detective notebook (N) to cross cards off. With "automatic notes" on,
your own cards and the cards shown to you are crossed off for you.

PLAYING WITH FRIENDS
Set more than one player to Human. Before anything private happens, a
"pass to" screen asks the right person to take the keyboard.

KEYS ON THE GAME SCREEN
R  roll the dice            T  take the secret tunnel
Y  stay in this room        S  make a suggestion
A  make an accusation       E  end your turn
1 to 9  choose a room after rolling
N  detective notebook       C  hear your cards
W  where everyone is        M  hear the map
P  still possible cards     L  go to the history list
Full stop  repeat the last message
Escape  stop speaking       F1 or H  this help
F2  settings                Ctrl+N  new game      Ctrl+Q  quit
Tab moves between buttons. Space or Enter presses them.
Alt plus the underlined letter also works.

THE MAP
Top row:     Clock Tower, Planetarium, Archive
Middle row:  Dinosaur Hall, Sculpture Court, Gem Vault
Bottom row:  Egyptian Gallery, Gift Shop, Rooftop Cafe
The front entrance is below the Gift Shop. Everyone starts there.
Tunnels: Clock Tower to Rooftop Cafe, and Archive to Egyptian Gallery.
"""


# --------------------------------------------------------------------------
# The window
# --------------------------------------------------------------------------
class MuseumMystery(Gtk.Window):
    def __init__(self):
        super().__init__(title=APP_NAME)
        self.set_default_size(1180, 760)
        self.set_icon_name("applications-games")
        self.maximize()
        self.settings = load_settings()
        self.speaker = Speaker()
        self.sounds = Sounds()
        self.apply_settings()
        GLib.timeout_add(60, self.speaker.pump)

        self.game = None
        self.gen = 0
        self.viewer = None
        self.phase = "wait"
        self.roll_options = []
        self.log = []                 # (text, private_to)
        self.dice = None
        self.css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), self.css,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.apply_style()

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.add(self.stack)
        self.stack.add_named(self.build_setup(), "setup")
        self.stack.add_named(self.build_game(), "game")
        self.stack.add_named(self.build_handoff(), "handoff")
        self.stack.add_named(self.build_end(), "end")

        self.apply_style()
        self.connect("key-press-event", self.on_key)
        self.connect("delete-event", self.on_quit)
        self.wire_focus(self)
        self.show_all()
        self.room_frame.hide()
        self.update_seat_rows()
        self.stack.set_visible_child_name("setup")
        self.start_button.grab_focus()
        GLib.timeout_add(400, self.welcome)

    # ------------------------------------------------------------------ util
    def welcome(self):
        self.say("Welcome to Museum Mystery. Set up the players, then press Start game. "
                 "Press F1 at any time for help.", urgent=True)
        return False

    def say(self, text, urgent=False):
        self.speaker.say(text, urgent)

    def apply_settings(self):
        s = self.settings
        self.speaker.enabled = s["speech"]
        self.speaker.rate = s["rate"]
        self.sounds.enabled = s["sounds"]

    def apply_style(self):
        s = self.settings
        size = 17 if s["large"] else 12
        css = "* { font-size: %dpt; }\n" % size
        css += ".heading { font-size: %dpt; font-weight: bold; }\n" % (size + 8)
        css += ".big { font-size: %dpt; font-weight: bold; }\n" % (size + 4)
        css += "*:focus { outline-width: 3px; outline-style: solid; outline-offset: 1px; }\n"
        if s["contrast"]:
            css += ("window, dialog, box, grid, stack, frame, scrolledwindow, viewport, textview, "
                    "textview text, label, listbox, row, notebook, checkbutton, radiobutton "
                    "{ background-color: #000; color: #ff0; }\n"
                    "button, combobox button, entry, spinbutton, spinbutton entry "
                    "{ background-image: none; background-color: #000; color: #ff0; "
                    "border: 2px solid #ff0; }\n"
                    "*:focus { outline-color: #0ff; }\n"
                    "row:selected, row:selected label { background-color: #ff0; color: #000; }\n"
                    "button:disabled, button:disabled label { color: #777; border-color: #555; }\n")
        self.css.load_from_data(css.encode())
        if hasattr(self, "board"):
            self.side_scroll.set_size_request(640 if s["large"] else 480, -1)
            self.board.queue_draw()

    @staticmethod
    def name_of(widget, name, description=None):
        acc = widget.get_accessible()
        if acc is not None:
            acc.set_name(name)
            if description:
                acc.set_description(description)

    def wire_focus(self, window):
        window.connect("set-focus", self.on_set_focus)

    def describe(self, w):
        acc = w.get_accessible()
        name = acc.get_name() if acc is not None else ""
        if isinstance(w, Gtk.ListBoxRow):
            return " ".join(self.texts(w))
        if isinstance(w, Gtk.ToggleButton):
            label = name or (w.get_label() or "").replace("_", "")
            kind = "radio button" if isinstance(w, Gtk.RadioButton) else "check box"
            return f"{label}, {kind}, {'checked' if w.get_active() else 'not checked'}"
        if isinstance(w, Gtk.Button):
            label = name or (w.get_label() or "").replace("_", "") or " ".join(self.texts(w))
            return label + ("" if w.get_sensitive() else ", unavailable") + ", button"
        if isinstance(w, Gtk.SpinButton):
            return f"{name}, {w.get_value_as_int()}, spin button"
        if isinstance(w, Gtk.Entry):
            return f"{name}, edit text, {w.get_text() or 'blank'}"
        if isinstance(w, Gtk.Scale):
            return f"{name}, {int(w.get_value())}, slider"
        if isinstance(w, Gtk.TextView):
            return f"{name}. Use the arrow keys to read."
        if name:
            return name
        return ""

    def texts(self, w):
        out = []
        if isinstance(w, Gtk.Label):
            out.append(w.get_text())
        elif isinstance(w, Gtk.Container):
            for c in w.get_children():
                out += self.texts(c)
        return out

    def on_set_focus(self, window, widget):
        if widget is None or not self.settings["speak_focus"]:
            return
        # combo boxes give focus to an inner button; speak the combo itself
        parent = widget.get_parent()
        if isinstance(parent, Gtk.ComboBox):
            widget = parent
        if isinstance(widget, Gtk.ComboBox):
            acc = widget.get_accessible()
            name = acc.get_name() if acc else ""
            text = widget.get_active_text() if isinstance(widget, Gtk.ComboBoxText) else ""
            self.say(f"{name}, {text}, combo box", urgent=True)
            return
        text = self.describe(widget)
        if text:
            self.say(text, urgent=True)

    def combo(self, items, name, active=0):
        c = Gtk.ComboBoxText()
        for it in items:
            c.append_text(it)
        c.set_active(active)
        self.name_of(c, name)
        c.connect("changed", self.on_combo_changed)
        return c

    def on_combo_changed(self, c):
        if self.settings["speak_focus"] and (c.has_focus() or any(
                ch.has_focus() for ch in c.get_children())):
            self.say(c.get_active_text() or "", urgent=True)

    def button(self, label, cb, tip=None):
        b = Gtk.Button.new_with_mnemonic(label)
        b.connect("clicked", lambda *_: cb())
        if tip:
            b.set_tooltip_text(tip)
            self.name_of(b, label.replace("_", ""), tip)
        return b

    def later(self, fn, delay=None):
        """Run fn after a pause, and after the voice has finished talking."""
        gen = self.gen
        if delay is None:
            delay = SPEEDS.get(self.settings["speed"], 900)
        start = GLib.get_monotonic_time()

        def tick():
            if gen != self.gen:
                return False
            if (GLib.get_monotonic_time() - start) / 1000 < delay:
                return True
            if self.settings["speech"] and self.speaker.busy():
                return True
            fn()
            return False
        GLib.timeout_add(60, tick)

    # ------------------------------------------------------------------ setup
    def build_setup(self):
        outer = Gtk.ScrolledWindow()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=24)
        outer.add(box)
        title = Gtk.Label(label="Museum Mystery", xalign=0)
        title.get_style_context().add_class("heading")
        box.pack_start(title, False, False, 0)
        intro = Gtk.Label(xalign=0, wrap=True, label=(
            "The golden astrolabe has vanished from the city museum. Who took it, with what tool, "
            "and in which room? Choose 3 to 6 detectives. Humans take turns at this computer; "
            "computer detectives play themselves."))
        box.pack_start(intro, False, False, 0)

        row = Gtk.Box(spacing=8)
        lab = Gtk.Label.new_with_mnemonic("_Number of players:")
        self.seat_count = Gtk.SpinButton.new_with_range(3, 6, 1)
        lab.set_mnemonic_widget(self.seat_count)
        self.name_of(self.seat_count, "Number of players")
        self.seat_count.connect("value-changed", lambda *_: self.update_seat_rows())
        row.pack_start(lab, False, False, 0)
        row.pack_start(self.seat_count, False, False, 0)
        box.pack_start(row, False, False, 0)

        grid = Gtk.Grid(column_spacing=12, row_spacing=6)
        for col, head in enumerate(["", "Name", "Who plays", "Character"]):
            h = Gtk.Label(xalign=0)
            h.set_markup(f"<b>{head}</b>")
            grid.attach(h, col, 0, 1, 1)
        seats = self.settings.get("seats") or [
            ["Player 1", 0, 2], [SUSPECTS[1][0], 2, 1], [SUSPECTS[3][0], 2, 3],
            [SUSPECTS[4][0], 2, 4], [SUSPECTS[0][0], 2, 0], [SUSPECTS[5][0], 2, 5]]
        self.seat_rows = []
        for i in range(6):
            name, level, sus = seats[i] if i < len(seats) else ["Player", 2, i]
            num = Gtk.Label(label=f"Player {i + 1}", xalign=0)
            entry = Gtk.Entry(text=name, width_chars=16)
            self.name_of(entry, f"Player {i + 1} name")
            kind = self.combo(LEVELS, f"Player {i + 1} plays as", level)
            who = self.combo([f"{n}, {r}" for n, r, _ in SUSPECTS], f"Player {i + 1} character", sus)
            who.connect("changed", self.on_char_changed, entry)
            for col, w in enumerate((num, entry, kind, who)):
                grid.attach(w, col, i + 1, 1, 1)
            self.seat_rows.append((num, entry, kind, who))
        self.seat_count.set_value(len(seats) if self.settings.get("seats") else 4)
        box.pack_start(grid, False, False, 0)

        frame = Gtk.Frame(label="Options")
        box.pack_start(frame, False, False, 0)
        frame.add(self.build_options())

        self.setup_msg = Gtk.Label(xalign=0, wrap=True)
        box.pack_start(self.setup_msg, False, False, 0)
        bb = Gtk.Box(spacing=12)
        self.start_button = self.button("_Start game", self.start_game, "Begin a new mystery")
        bb.pack_start(self.start_button, False, False, 0)
        bb.pack_start(self.button("How to _play", self.show_help, "Rules and keys"), False, False, 0)
        bb.pack_start(self.button("_Quit", self.quit, "Close the game"), False, False, 0)
        box.pack_start(bb, False, False, 0)
        return outer

    def on_char_changed(self, combo, entry):
        names = [s[0] for s in SUSPECTS]
        if entry.get_text() in names:
            entry.set_text(names[combo.get_active()])

    def build_options(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=12)
        for label, key, tip in (
                ("Built-in _voice", "speech", "Speak what happens in the game"),
                ("Speak the _focused control", "speak_focus",
                 "The built-in voice reads buttons and boxes as you Tab to them. Turn off if you use Orca."),
                ("Sound _effects", "sounds", "Dice, footsteps, doors, cards and more"),
                ("_Automatic notes", "auto_notes", "Cross off your cards and cards shown to you"),
                ("_Large text", "large", "Make all text bigger"),
                ("_High contrast", "contrast", "Yellow on black")):
            b = Gtk.CheckButton.new_with_mnemonic(label)
            b.set_active(bool(self.settings[key]))
            b.set_tooltip_text(tip)
            b.connect("toggled", self.on_option, key)
            box.pack_start(b, False, False, 0)
        row = Gtk.Box(spacing=8)
        lab = Gtk.Label.new_with_mnemonic("Speech _rate:")
        rate = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 100, 350, 5)
        rate.set_value(self.settings["rate"])
        rate.set_size_request(240, -1)
        lab.set_mnemonic_widget(rate)
        self.name_of(rate, "Speech rate")
        rate.connect("value-changed", lambda w: self.set_setting("rate", int(w.get_value())))
        row.pack_start(lab, False, False, 0)
        row.pack_start(rate, False, False, 0)
        box.pack_start(row, False, False, 0)
        box.pack_start(app_voices.voice_row(before=self.speaker.stop, get_rate=lambda: self.speaker.rate),
                       False, False, 0)
        row = Gtk.Box(spacing=8)
        lab = Gtk.Label.new_with_mnemonic("_Computer speed:")
        names = list(SPEEDS)
        sp = self.combo(names, "Computer speed", names.index(self.settings["speed"])
                        if self.settings["speed"] in names else 1)
        lab.set_mnemonic_widget(sp)
        sp.connect("changed", lambda w: self.set_setting("speed", w.get_active_text()))
        row.pack_start(lab, False, False, 0)
        row.pack_start(sp, False, False, 0)
        box.pack_start(row, False, False, 0)
        if not self.speaker.exe:
            box.pack_start(Gtk.Label(label="Note: espeak-ng was not found, so the built-in voice is off.",
                                     xalign=0, wrap=True), False, False, 0)
        if not self.sounds.ok:
            box.pack_start(Gtk.Label(label="Note: GStreamer was not found, so sound effects are off.",
                                     xalign=0, wrap=True), False, False, 0)
        return box

    def on_option(self, button, key):
        self.set_setting(key, button.get_active())
        if self.settings["speak_focus"] and button.has_focus():
            self.say("checked" if button.get_active() else "not checked", urgent=True)

    def set_setting(self, key, value):
        self.settings[key] = value
        self.apply_settings()
        if key in ("large", "contrast"):
            self.apply_style()
        save_settings(self.settings)

    def update_seat_rows(self):
        n = self.seat_count.get_value_as_int()
        for i, row in enumerate(self.seat_rows):
            for w in row:
                w.set_visible(i < n)

    def start_game(self, same_players=False):
        if not same_players:
            n = self.seat_count.get_value_as_int()
            seats = []
            for num, entry, kind, who in self.seat_rows[:n]:
                name = entry.get_text().strip() or SUSPECTS[who.get_active()][0]
                seats.append([name, kind.get_active(), who.get_active()])
            chars = [s[2] for s in seats]
            msg = None
            if len(set(chars)) != len(chars):
                msg = "Two players have the same character. Please give everyone a different character."
            elif not any(s[1] == 0 for s in seats):
                msg = "At least one player must be Human."
            elif len({s[0].lower() for s in seats}) != len(seats):
                msg = "Two players have the same name. Please give everyone a different name."
            if msg:
                self.setup_msg.set_text(msg)
                self.say(msg, urgent=True)
                return
            self.setup_msg.set_text("")
            self.settings["seats"] = seats
            save_settings(self.settings)
        seats = self.settings["seats"]
        self.gen += 1
        self.speaker.stop()
        players = [Player(n, s, lv) for n, lv, s in seats]
        self.game = Game(players)
        humans = [i for i, p in enumerate(players) if p.human]
        self.viewer = humans[0]
        self.log = []
        self.history.get_buffer().set_text("")
        self.dice = None
        self.phase = "wait"
        for p in players:
            if p.human:
                for c in p.hand:
                    p.info[c] = "Your card"
                    if self.settings["auto_notes"]:
                        p.marks[c] = 1
        self.stack.set_visible_child_name("game")
        who = ", ".join(f"{p.name} as {SUSPECTS[p.suspect][0]}" for p in players)
        self.post("A new mystery begins. The golden astrolabe has been stolen! "
                 f"Detectives: {who}. Everyone starts at the front entrance.")
        if len(humans) == 1:
            self.post(f"{players[humans[0]].name}, your cards are: "
                     f"{join_and(card_name(c) for c in players[humans[0]].hand)}.", humans[0])
        self.refresh()
        self.later(self.begin_turn, 300)

    # ------------------------------------------------------------------ game screen
    def build_game(self):
        outer = Gtk.Box(spacing=12, margin=10)
        self.board = Gtk.DrawingArea()
        self.board.set_size_request(360, 360)
        self.board.set_can_focus(True)
        self.name_of(self.board, "Museum map")
        self.board.connect("draw", self.draw_board)
        self.board.connect("focus-in-event", lambda *_: self.say(self.map_text(), urgent=True)
                           if self.settings["speak_focus"] and self.game else None)
        outer.pack_start(self.board, True, True, 0)

        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_end=8)
        self.side_scroll = Gtk.ScrolledWindow()
        self.side_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.side_scroll.add(side)
        outer.pack_start(self.side_scroll, False, False, 0)
        self.side_box = side
        self.turn_label = Gtk.Label(xalign=0, wrap=True)
        self.turn_label.get_style_context().add_class("big")
        side.pack_start(self.turn_label, False, False, 0)
        self.status = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self.status.set_size_request(-1, 70)
        self.name_of(self.status, "Latest news")
        side.pack_start(self.status, False, False, 0)

        acts = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)
        self.b_roll = self.button("_Roll dice", self.roll, "R: roll two dice and move")
        self.b_tunnel = self.button("Secret _tunnel", self.take_tunnel, "T: take the tunnel to the far corner")
        self.b_stay = self.button("Sta_y here", self.stay, "Y: stay in the room you were moved to")
        self.b_suggest = self.button("_Suggest", self.ask_suggest, "S: suggest a suspect and tool in this room")
        self.b_accuse = self.button("_Accuse", self.ask_accuse, "A: make your final accusation")
        self.b_end = self.button("_End turn", self.end_turn, "E: finish your turn")
        for k, b in enumerate((self.b_roll, self.b_tunnel, self.b_stay,
                               self.b_suggest, self.b_accuse, self.b_end)):
            acts.attach(b, k % 3, k // 3, 1, 1)
        side.pack_start(acts, False, False, 0)

        self.room_frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        lab = Gtk.Label(xalign=0)
        lab.set_markup("<b>Choose a room to walk to:</b>")
        self.room_frame.pack_start(lab, False, False, 0)
        self.room_list = Gtk.ListBox()
        self.name_of(self.room_list, "Rooms you can reach")
        self.room_list.connect("row-activated", lambda lb, row: self.choose_room(row.room))
        self.room_frame.pack_start(self.room_list, False, False, 0)
        side.pack_start(self.room_frame, False, False, 0)

        self.cards_label = Gtk.Label(xalign=0, wrap=True, selectable=True)
        side.pack_start(self.cards_label, False, False, 0)

        info = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)
        for k, (label, cb, tip) in enumerate((
                ("_Notebook", self.show_notebook, "N: your detective notebook"),
                ("_Where is everyone", self.show_where, "W: where all players, suspects and tools are"),
                ("Hel_p", self.show_help, "F1: rules and keys"),
                ("Settin_gs", self.show_settings, "F2: voice, sounds, text size"),
                ("Ne_w game", self.confirm_new_game, "Ctrl+N: go back to player setup"),
                ("_Quit", self.quit, "Ctrl+Q: close the game"))):
            info.attach(self.button(label, cb, tip), k % 3, k // 3, 1, 1)
        side.pack_start(info, False, False, 0)

        hl = Gtk.Label(xalign=0)
        hl.set_markup_with_mnemonic("<b>_History</b>")
        side.pack_start(hl, False, False, 0)
        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        sc.set_min_content_height(180)
        self.history = Gtk.TextView(editable=False, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                    cursor_visible=True)
        self.name_of(self.history, "History")
        hl.set_mnemonic_widget(self.history)
        sc.add(self.history)
        side.pack_start(sc, True, True, 0)
        return outer

    def post(self, text, private_to=None, speak=True):
        """Add a message to the history. Private ones only show for that player."""
        self.log.append((text, private_to))
        if private_to is not None and private_to != self.viewer:
            return
        buf = self.history.get_buffer()
        buf.insert(buf.get_end_iter(), ("" if buf.get_char_count() == 0 else "\n") + text)
        GLib.idle_add(self.scroll_history)
        self.status.set_text(text)
        acc = self.status.get_accessible()
        try:
            acc.emit("announcement", text)
        except (TypeError, AttributeError):
            pass
        if speak:
            self.say(text)

    def scroll_history(self):
        buf = self.history.get_buffer()
        self.history.scroll_to_iter(buf.get_end_iter(), 0, False, 0, 1)
        return False

    def rebuild_history(self):
        lines = [t for t, who in self.log if who is None or who == self.viewer]
        self.history.get_buffer().set_text("\n".join(lines))
        GLib.idle_add(self.scroll_history)

    def hint(self, text):
        self.status.set_text(text)
        self.say(text)

    def refresh(self):
        g = self.game
        if g is None:
            return
        p = g.players[g.cur]
        mine = p.human and g.cur == self.viewer and not g.over
        ph = self.phase if mine else "wait"
        loc = g.loc(g.cur)
        self.b_roll.set_sensitive(ph == "start")
        self.b_tunnel.set_sensitive(ph == "start" and g.tunnel_to(g.cur) is not None)
        self.b_stay.set_sensitive(ph == "start" and p.summoned and loc is not None)
        self.b_suggest.set_sensitive(ph == "room")
        self.b_accuse.set_sensitive(ph in ("start", "room", "after"))
        self.b_end.set_sensitive(ph in ("room", "after"))
        self.room_frame.set_visible(ph == "move")
        state = "" if not p.out else " (out)"
        self.turn_label.set_text(f"Turn {g.turn}: {p.name}{state}, {SUSPECTS[p.suspect][0]}, {where(loc)}")
        v = g.players[self.viewer]
        self.cards_label.set_markup(
            f"<b>{GLib.markup_escape_text(v.name)}'s cards:</b> "
            + GLib.markup_escape_text(join_and(card_name(c) for c in v.hand))
            + ("\n<b>You are out</b> - you still show cards." if v.out else ""))
        self.name_of(self.board, "Museum map", self.map_text())
        self.board.queue_draw()

    # ------------------------------------------------------------------ hand-off (hot seat)
    def build_handoff(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24, margin=60)
        box.set_valign(Gtk.Align.CENTER)
        self.handoff_label = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.handoff_label.get_style_context().add_class("heading")
        box.pack_start(self.handoff_label, False, False, 0)
        self.handoff_button = Gtk.Button.new_with_mnemonic("_Ready")
        self.handoff_button.set_halign(Gtk.Align.CENTER)
        self.handoff_button.connect("clicked", lambda *_: self.handoff_done())
        box.pack_start(self.handoff_button, False, False, 0)
        return box

    def humans(self):
        return [i for i, p in enumerate(self.game.players) if p.human]

    def ensure_viewer(self, i, then, why=""):
        """Make sure player i is the one looking at the screen before private things."""
        g = self.game
        if not g.players[i].human or i == self.viewer or len(self.humans()) <= 1:
            if g.players[i].human:
                self.viewer = i
            then()
            return
        self.pending = (i, then)
        name = g.players[i].name
        self.handoff_label.set_text(f"{why}\n\nPlease pass the computer to {name}.\n"
                                    f"Everyone else, please look away.")
        self.handoff_button.set_label(f"_I am {name}, show my screen")
        self.name_of(self.handoff_button, f"I am {name}, show my screen")
        self.stack.set_visible_child_name("handoff")
        self.handoff_button.grab_focus()
        self.sounds.play("handoff")
        self.say(f"{why} Pass the computer to {name}. {name}, press Enter when ready.", urgent=False)

    def handoff_done(self):
        i, then = self.pending
        self.viewer = i
        self.rebuild_history()
        self.stack.set_visible_child_name("game")
        self.speaker.stop()
        self.refresh()
        then()

    # ------------------------------------------------------------------ turns
    def begin_turn(self):
        g = self.game
        if g.over:
            return
        p = g.players[g.cur]
        self.phase = "wait"
        self.dice = None
        self.refresh()
        if g.turn > 400:
            self.finish(None, "The case went cold after 400 turns.")
            return
        if p.human:
            self.ensure_viewer(g.cur, self.human_turn, f"It is {p.name}'s turn.")
        else:
            self.sounds.play("turn")
            self.post(f"{p.name}'s turn, {where(g.loc(g.cur))}.")
            self.later(self.ai_start)

    def human_turn(self):
        g = self.game
        p = g.players[g.cur]
        self.phase = "start"
        self.sounds.play("yourturn")
        self.post(f"Your turn, {p.name}. You are {where(g.loc(g.cur))}.", speak=False)
        opts = ["R to roll"]
        if g.tunnel_to(g.cur) is not None:
            opts.append(f"T for the tunnel to the {ROOMS[g.tunnel_to(g.cur)][0]}")
        if p.summoned and g.loc(g.cur) is not None:
            opts.append("Y to stay and suggest here")
        self.say(f"Your turn, {p.name}. You are {where(g.loc(g.cur))}. Press {join_and(opts)}.")
        self.refresh()
        self.b_roll.grab_focus()

    def roll(self):
        g = self.game
        if not self.phase == "start":
            return
        a, b = g.rng.randint(1, 6), g.rng.randint(1, 6)
        self.dice = (a, b)
        self.sounds.play("dice")
        p = g.players[g.cur]
        self.post(f"{p.name} rolls {a} and {b}, total {a + b}.")
        self.roll_options = g.reachable(g.cur, a + b)
        self.phase = "move"
        for row in self.room_list.get_children():
            self.room_list.remove(row)
        lines = []
        for k, (d, r) in enumerate(self.roll_options):
            note = self.note_for(R0 + r)
            text = f"{k + 1}. {ROOMS[r][0]}, {d} steps{note}"
            lines.append(f"{k + 1}, {ROOMS[r][0]}{note}")
            row = Gtk.ListBoxRow()
            row.room = r
            row.add(Gtk.Label(label=text, xalign=0, margin=4))
            self.name_of(row, text)
            self.room_list.add(row)
        self.room_list.show_all()
        self.refresh()
        first = self.room_list.get_row_at_index(0)
        self.say("Choose a room: " + ". ".join(lines) + ".")
        if first:
            self.room_list.select_row(first)
            first.grab_focus()

    def note_for(self, c):
        v = self.game.players[self.viewer]
        bits = []
        if c in v.info:
            bits.append(v.info[c].lower())
        elif v.marks.get(c, 0):
            bits.append("marked " + MARKS[v.marks[c]].lower())
        return (", " + ", ".join(bits)) if bits else ""

    def choose_room(self, r):
        if self.phase != "move":
            return
        g = self.game
        g.move(g.cur, r)
        self.sounds.play("steps")
        GLib.timeout_add(900, lambda: self.sounds.play("door") and False)
        self.post(f"{g.players[g.cur].name} walks to the {ROOMS[r][0]}.")
        self.enter_room()

    def take_tunnel(self):
        g = self.game
        t = g.tunnel_to(g.cur)
        if self.phase != "start" or t is None:
            return
        g.move(g.cur, t)
        self.sounds.play("tunnel")
        self.post(f"{g.players[g.cur].name} takes the secret tunnel to the {ROOMS[t][0]}.")
        self.enter_room()

    def stay(self):
        g = self.game
        p = g.players[g.cur]
        if self.phase != "start" or not p.summoned or g.loc(g.cur) is None:
            return
        p.summoned = False
        self.post(f"{p.name} stays {where(g.loc(g.cur))}.")
        self.enter_room()

    def enter_room(self):
        self.phase = "room"
        self.refresh()
        self.say("Press S to suggest, A to accuse, or E to end your turn.")
        self.b_suggest.grab_focus()

    def end_turn(self):
        if self.phase not in ("room", "after"):
            return
        self.phase = "wait"
        self.game.next_turn()
        self.refresh()
        self.later(self.begin_turn, 200)

    # ------------------------------------------------------------------ suggestions
    def card_choice_combo(self, cat, name, pre=None):
        v = self.game.players[self.viewer]
        items = list(CATS[cat])
        c = Gtk.ComboBoxText()
        for card in items:
            c.append_text(card_name(card) + self.note_for(card))
        start = 0
        if pre is not None:
            start = items.index(pre)
        else:
            for k, card in enumerate(items):
                if v.marks.get(card, 0) != 1:
                    start = k
                    break
        c.set_active(start)
        c.connect("changed", self.on_combo_changed)
        self.name_of(c, name)
        c.cards = items
        return c

    def card_dialog(self, title, intro, rows, ok_label):
        d = Gtk.Dialog(title=title, transient_for=self, modal=True)
        d.add_button("_Cancel", Gtk.ResponseType.CANCEL)
        d.add_button(ok_label, Gtk.ResponseType.OK)
        d.set_default_response(Gtk.ResponseType.OK)
        self.wire_focus(d)
        box = d.get_content_area()
        box.set_spacing(10)
        box.set_border_width(16)
        lab = Gtk.Label(label=intro, xalign=0, wrap=True)
        box.pack_start(lab, False, False, 0)
        grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        for k, (text, widget) in enumerate(rows):
            l = Gtk.Label.new_with_mnemonic(text)
            l.set_xalign(0)
            l.set_mnemonic_widget(widget)
            grid.attach(l, 0, k, 1, 1)
            grid.attach(widget, 1, k, 1, 1)
        box.pack_start(grid, False, False, 0)
        d.show_all()
        self.say(intro, urgent=True)
        rows[0][1].grab_focus()
        return d

    def ask_suggest(self):
        if self.phase != "room":
            return
        g = self.game
        room = g.loc(g.cur)
        s = self.card_choice_combo(0, "Suspect")
        t = self.card_choice_combo(1, "Tool")
        d = self.card_dialog("Make a suggestion",
                             f"Suggest who took the astrolabe here in the {ROOMS[room][0]}, "
                             "and with what tool.",
                             [("_Suspect:", s), ("_Tool:", t)], "_Suggest")
        resp = d.run()
        cards = (s.cards[s.get_active()], t.cards[t.get_active()], R0 + room)
        d.destroy()
        if resp != Gtk.ResponseType.OK:
            self.say("Cancelled.", urgent=True)
            return
        self.phase = "wait"
        self.refresh()
        self.run_suggestion(g.cur, cards, self.after_human_suggest)

    def after_human_suggest(self, shown):
        self.phase = "after"
        self.refresh()
        self.say("Press A to accuse, or E to end your turn.")
        self.b_end.grab_focus()

    def run_suggestion(self, i, cards, done):
        g = self.game
        p = g.players[i]
        s, t, r = cards
        self.sounds.play("suggest")
        self.post(f"{p.name} suggests: {card_name(s)}, with the {card_name(t)}, in the {card_name(r)}.")
        room = r - R0
        if g.summon(s, room, i):
            self.post(f"{card_name(s)} is brought to the {card_name(r)}.", speak=False)
        g.tool_loc[t - T0] = room
        self.refresh()
        order = g.order_after(i)
        responses = []

        def finish(shown):
            for k, q in enumerate(g.players):
                if q.brain is not None and not q.out:
                    q.brain.observe(i, cards, responses)
            self.refresh()
            done(shown)

        def step(k):
            if k == len(order):
                self.sounds.play("nobody")
                self.post("No one could prove that suggestion wrong!")
                self.later(lambda: finish(None))
                return
            q = order[k]
            qp = g.players[q]
            m = g.matches(q, cards)
            if not m:
                self.sounds.play("pass")
                self.post(f"{qp.name} cannot disprove it.")
                responses.append((q, None))
                self.later(lambda: step(k + 1), 300)
                return

            def chosen(card):
                responses.append((q, card))
                self.sounds.play("card")
                self.post(f"{qp.name} shows a card to {p.name}.")
                if qp.human:
                    self.post(f"You showed {p.name} the card {card_name(card)}.", q)
                if p.human:
                    def reveal():
                        self.refresh()
                        self.post(f"{qp.name} showed you: {card_name(card)}.", i)
                        p.info[card] = f"Shown by {qp.name}"
                        if self.settings["auto_notes"]:
                            p.marks[card] = 1
                        self.later(lambda: finish(card), 400)
                    self.later(lambda: self.ensure_viewer(
                        i, reveal, f"{qp.name} has a card to show {p.name}."), 200)
                else:
                    self.later(lambda: finish(card))

            if qp.human and len(m) > 1:
                self.later(lambda: self.ensure_viewer(
                    q, lambda: self.ask_show(q, i, m, chosen),
                    f"{qp.name} must choose a card to show {p.name}."), 200)
            elif qp.human:
                chosen(m[0])
            else:
                chosen(qp.brain.choose_show(i, m))

        self.later(lambda: step(0), 400)

    def ask_show(self, q, to, options, chosen):
        g = self.game
        d = Gtk.Dialog(title="Show a card", transient_for=self, modal=True)
        d.add_button("_Show this card", Gtk.ResponseType.OK)
        d.set_default_response(Gtk.ResponseType.OK)
        self.wire_focus(d)
        box = d.get_content_area()
        box.set_spacing(8)
        box.set_border_width(16)
        intro = (f"{g.players[q].name}, you hold more than one of the suggested cards. "
                 f"Choose which one to show {g.players[to].name}.")
        box.pack_start(Gtk.Label(label=intro, xalign=0, wrap=True), False, False, 0)
        group, buttons = None, []
        for k, c in enumerate(options):
            b = Gtk.RadioButton.new_with_mnemonic_from_widget(group, f"_{k + 1}. {card_name(c)}")
            group = group or b
            b.connect("toggled", lambda w: self.settings["speak_focus"] and w.get_active()
                      and self.say(w.get_label().replace("_", ""), urgent=True))
            box.pack_start(b, False, False, 0)
            buttons.append(b)
        d.show_all()
        self.say(intro + " Choices: " + join_and(card_name(c) for c in options) +
                 ". Use the arrow keys, then press Enter.", urgent=True)
        buttons[0].grab_focus()
        d.run()
        card = options[[b.get_active() for b in buttons].index(True)]
        d.destroy()
        chosen(card)

    # ------------------------------------------------------------------ accusations
    def ask_accuse(self):
        if self.phase not in ("start", "room", "after"):
            return
        g = self.game
        here = g.loc(g.cur)
        s = self.card_choice_combo(0, "Suspect")
        t = self.card_choice_combo(1, "Tool")
        r = self.card_choice_combo(2, "Room", R0 + here if here is not None else None)
        d = self.card_dialog("Make an accusation",
                             "Accuse a suspect, a tool and a room. If you are wrong, you are out "
                             "of the game. Only accuse when you are sure.",
                             [("_Suspect:", s), ("_Tool:", t), ("_Room:", r)], "_Accuse")
        resp = d.run()
        cards = (s.cards[s.get_active()], t.cards[t.get_active()], r.cards[r.get_active()])
        d.destroy()
        if resp != Gtk.ResponseType.OK:
            self.say("Cancelled.", urgent=True)
            return
        self.phase = "wait"
        self.refresh()
        self.accuse(g.cur, cards)

    def accuse(self, i, cards):
        g = self.game
        p = g.players[i]
        s, t, r = cards
        self.sounds.play("accuse")
        self.post(f"{p.name} makes an accusation! {card_name(s)}, with the {card_name(t)}, "
                 f"in the {card_name(r)}. {p.name} opens the case file...")

        def result():
            if g.check(cards):
                self.finish(i, f"{p.name} is right!")
                return
            p.out = True
            self.sounds.play("wrong")
            self.post(f"{p.name} is wrong, and is out of the case. {p.name} will still show cards.")
            if p.human:
                a = g.solution
                self.post(f"Only you saw the case file. It held {card_name(a[0])}, the "
                         f"{card_name(a[1])}, and the {card_name(a[2])}.", i)
            left = g.active()
            if len(left) == 1:
                self.later(lambda: self.finish(left[0], f"Everyone else is out, so "
                                                        f"{g.players[left[0]].name} wins!"))
                return
            if not any(g.players[k].human for k in left):
                self.post("All human detectives are out. The computer detectives will finish the case.")
            self.phase = "wait"
            g.next_turn()
            self.later(self.begin_turn)
        self.later(result, 1500)

    def finish(self, winner, headline):
        g = self.game
        g.over = True
        g.winner = winner
        self.phase = "wait"
        a = g.solution
        answer = (f"{card_name(a[0])} took the golden astrolabe with the {card_name(a[1])} "
                  f"in the {card_name(a[2])}.")
        if winner is not None and g.players[winner].human:
            self.sounds.play("win")
        elif winner is not None:
            self.sounds.play("wrong")
        text = f"{headline}\n\n{answer}\n\nThe case took {g.turn} turns."
        self.post(f"{headline} {answer}", speak=False)
        self.end_label.set_text(text)
        self.refresh()

        def show():
            self.stack.set_visible_child_name("end")
            self.again_button.grab_focus()
        self.later(show, 600)

    # ------------------------------------------------------------------ end screen
    def build_end(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24, margin=60)
        box.set_valign(Gtk.Align.CENTER)
        self.end_label = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, selectable=True)
        self.end_label.get_style_context().add_class("heading")
        self.name_of(self.end_label, "Result")
        box.pack_start(self.end_label, False, False, 0)
        bb = Gtk.Box(spacing=12)
        bb.set_halign(Gtk.Align.CENTER)
        self.again_button = self.button("_Play again", lambda: self.start_game(True),
                                        "Same players, new mystery")
        bb.pack_start(self.again_button, False, False, 0)
        bb.pack_start(self.button("_Change players", self.to_setup, "Back to player setup"),
                      False, False, 0)
        bb.pack_start(self.button("_Quit", self.quit, "Close the game"), False, False, 0)
        box.pack_start(bb, False, False, 0)
        self.end_label.connect("map", lambda *_: self.say(self.end_label.get_text().replace("\n", " ")
                                                           + " Press Enter to play again."))
        return box

    def to_setup(self):
        self.gen += 1
        self.speaker.stop()
        self.stack.set_visible_child_name("setup")
        self.start_button.grab_focus()
        self.say("Player setup.", urgent=True)

    def confirm_new_game(self):
        if self.game is None or self.game.over:
            self.to_setup()
            return
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                              buttons=Gtk.ButtonsType.YES_NO,
                              text="Leave this mystery and go back to player setup?")
        self.wire_focus(d)
        self.say("Leave this mystery and go back to player setup? Yes or no.", urgent=True)
        resp = d.run()
        d.destroy()
        if resp == Gtk.ResponseType.YES:
            self.game.over = True
            self.to_setup()

    # ------------------------------------------------------------------ computer players
    def ai_start(self):
        g = self.game
        i = g.cur
        b = g.players[i].brain
        b.deduce()
        if b.solved():
            self.accuse(i, b.answer())
            return
        p = g.players[i]
        here = g.loc(i)
        tun = g.tunnel_to(i)
        if p.summoned and here is not None and b.room_score(here) >= 10:
            p.summoned = False
            self.post(f"{p.name} stays {where(here)}.")
            self.later(self.ai_suggest)
        elif tun is not None and b.room_score(tun) >= 10 and b.room_score(tun) > b.room_score(here) \
                and g.rng.random() < 0.8:
            g.move(i, tun)
            self.sounds.play("tunnel")
            self.post(f"{p.name} takes the secret tunnel to the {ROOMS[tun][0]}.")
            self.refresh()
            self.later(self.ai_suggest)
        else:
            a, c = g.rng.randint(1, 6), g.rng.randint(1, 6)
            self.dice = (a, c)
            self.sounds.play("dice")
            self.post(f"{p.name} rolls {a} and {c}, total {a + c}.")
            self.refresh()
            self.later(lambda: self.ai_move(a + c))

    def ai_move(self, roll):
        g = self.game
        i = g.cur
        b = g.players[i].brain
        opts = g.reachable(i, roll)
        best = max(opts, key=lambda dr: b.room_score(dr[1]) + g.rng.random() * 3)
        g.move(i, best[1])
        self.sounds.play("steps")
        GLib.timeout_add(900, lambda: self.sounds.play("door") and False)
        self.post(f"{g.players[i].name} walks to the {ROOMS[best[1]][0]}.")
        self.refresh()
        self.later(self.ai_suggest)

    def ai_suggest(self):
        g = self.game
        i = g.cur
        s, t = g.players[i].brain.plan_suggestion()
        self.run_suggestion(i, (s, t, R0 + g.loc(i)), lambda shown: self.later(self.ai_after))

    def ai_after(self):
        g = self.game
        i = g.cur
        b = g.players[i].brain
        b.deduce()
        if b.solved():
            self.accuse(i, b.answer())
            return
        g.next_turn()
        self.begin_turn()

    # ------------------------------------------------------------------ info screens
    def map_text(self):
        g = self.game
        if g is None:
            return "No game yet."
        lines = []
        for r, (name, row, col) in enumerate(ROOMS):
            here = [g.players[i].name for i in range(len(g.players)) if g.loc(i) == r]
            sus = [SUSPECTS[s][0] for s in range(6) if g.sus_loc[s] == r
                   and not any(p.suspect == s for p in g.players)]
            tools = [TOOLS[k] for k in range(6) if g.tool_loc[k] == r]
            bits = []
            if here:
                bits.append("detectives: " + join_and(here))
            if sus:
                bits.append("suspects: " + join_and(sus))
            if tools:
                bits.append("tools: " + join_and(tools))
            tun = f", tunnel to {ROOMS[TUNNELS[r]][0]}" if r in TUNNELS else ""
            lines.append(f"{name}{tun}" + (": " + "; ".join(bits) if bits else ": empty"))
        at_door = [g.players[i].name for i in range(len(g.players)) if g.loc(i) is None]
        if at_door:
            lines.append("At the front entrance: " + join_and(at_door))
        return ". ".join(lines) + "."

    def show_where(self):
        g = self.game
        if g is None:
            return
        lines = []
        for i, p in enumerate(g.players):
            state = ", out of the game" if p.out else ""
            lines.append(f"{p.name} plays {SUSPECTS[p.suspect][0]}, {where(g.loc(i))}, "
                         f"holds {len(p.hand)} cards{state}.")
        lines.append("")
        lines.append("Rooms:")
        lines.append(self.map_text().replace(". ", ".\n"))
        self.text_dialog("Where is everyone", "\n".join(lines))

    def show_cards(self):
        g = self.game
        if g is None:
            return
        v = g.players[self.viewer]
        self.say(f"{v.name}, your cards are: {join_and(card_name(c) for c in v.hand)}.", urgent=True)

    def show_possible(self):
        if self.game is None:
            return
        text = self.possible_text(self.game.players[self.viewer])
        self.status.set_text(text)
        self.say(text, urgent=True)

    def text_dialog(self, title, text):
        d = Gtk.Dialog(title=title, transient_for=self, modal=True)
        d.add_button("_Close", Gtk.ResponseType.CLOSE)
        d.set_default_size(620, 520)
        self.wire_focus(d)
        sc = Gtk.ScrolledWindow()
        tv = Gtk.TextView(editable=False, wrap_mode=Gtk.WrapMode.WORD, cursor_visible=True,
                          left_margin=10, right_margin=10, top_margin=10)
        tv.get_buffer().set_text(text)
        self.name_of(tv, title)
        sc.add(tv)
        d.get_content_area().pack_start(sc, True, True, 0)
        d.show_all()
        tv.grab_focus()
        self.say(f"{title}. " + text.replace("\n", " "), urgent=True)
        d.run()
        d.destroy()
        self.speaker.stop()

    def show_help(self):
        self.text_dialog("How to play", HELP)

    def show_settings(self):
        d = Gtk.Dialog(title="Settings", transient_for=self, modal=True)
        d.add_button("_Close", Gtk.ResponseType.CLOSE)
        self.wire_focus(d)
        d.get_content_area().pack_start(self.build_options(), True, True, 0)
        d.show_all()
        self.say("Settings.", urgent=True)
        d.run()
        d.destroy()

    def show_notebook(self):
        g = self.game
        if g is None:
            return
        v = g.players[self.viewer]
        self.sounds.play("notebook")
        d = Gtk.Dialog(title=f"{v.name}'s detective notebook", transient_for=self, modal=True)
        d.add_button("_Close", Gtk.ResponseType.CLOSE)
        d.set_default_size(720, 640)
        self.wire_focus(d)
        area = d.get_content_area()
        summary = Gtk.Label(xalign=0, wrap=True, margin=8)
        area.pack_start(summary, False, False, 0)
        sc = Gtk.ScrolledWindow()
        area.pack_start(sc, True, True, 0)
        grid = Gtk.Grid(column_spacing=14, row_spacing=4, margin=10)
        sc.add(grid)
        row = 0

        def update_summary():
            summary.set_text(self.possible_text(v))
        for k in range(3):
            h = Gtk.Label(xalign=0)
            h.set_markup(f"<b>{CAT_NAMES[k]}</b>")
            grid.attach(h, 0, row, 3, 1)
            row += 1
            for c in CATS[k]:
                name = card_name(c)
                info = v.info.get(c, "")
                lab = Gtk.Label(label=name, xalign=0)
                combo = self.combo(MARKS, f"{name}{', ' + info if info else ''}", v.marks.get(c, 0))
                lab.set_mnemonic_widget(combo)
                combo.connect("changed", self.on_mark, v, c, update_summary)
                grid.attach(lab, 0, row, 1, 1)
                grid.attach(combo, 1, row, 1, 1)
                grid.attach(Gtk.Label(label=info, xalign=0), 2, row, 1, 1)
                row += 1
        update_summary()
        d.show_all()
        self.say(f"Detective notebook. {summary.get_text()} Tab through the cards and use the "
                 "arrow keys to mark each one: unknown, not it, maybe, or solution.", urgent=True)
        d.run()
        d.destroy()
        self.refresh()

    def on_mark(self, combo, v, c, update_summary):
        v.marks[c] = combo.get_active()
        update_summary()

    def possible_text(self, v):
        parts = []
        for k in range(3):
            sol = [card_name(c) for c in CATS[k] if v.marks.get(c, 0) == 3]
            left = [card_name(c) for c in CATS[k] if v.marks.get(c, 0) != 1]
            if sol:
                parts.append(f"{CAT_NAMES[k]}: solution marked {join_and(sol)}")
            else:
                parts.append(f"{CAT_NAMES[k]} still possible ({len(left)}): {join_and(left)}")
        return ". ".join(parts) + "."

    # ------------------------------------------------------------------ keys
    def on_key(self, w, ev):
        ctrl = ev.state & Gdk.ModifierType.CONTROL_MASK
        alt = ev.state & Gdk.ModifierType.MOD1_MASK
        name = (Gdk.keyval_name(ev.keyval) or "").lower()
        page = self.stack.get_visible_child_name()
        if ctrl and name == "q":
            self.quit()
            return True
        if name == "f1":
            self.show_help()
            return True
        if name == "f2":
            self.show_settings()
            return True
        if name == "escape":
            self.speaker.stop()
            return True
        if page != "game" or alt:
            return False
        if ctrl and name == "n":
            self.confirm_new_game()
            return True
        if ctrl:
            return False
        if isinstance(self.get_focus(), Gtk.Entry):
            return False
        g = self.game
        if g is None:
            return False
        actions = {"r": self.roll, "t": self.take_tunnel, "y": self.stay, "s": self.ask_suggest,
                   "a": self.ask_accuse, "e": self.end_turn, "n": self.show_notebook,
                   "c": self.show_cards, "w": self.show_where, "h": self.show_help,
                   "p": self.show_possible,
                   "m": lambda: self.say(self.map_text(), urgent=True),
                   "period": lambda: self.say(self.speaker.last, urgent=True),
                   "l": lambda: self.history.grab_focus()}
        if name in actions:
            busy_ok = name in ("n", "c", "w", "h", "p", "m", "period", "l")
            if not busy_ok and not (g.players[g.cur].human and g.cur == self.viewer):
                self.say("Please wait, it is not your turn.", urgent=True)
                return True
            actions[name]()
            return True
        if self.phase == "move" and name.isdigit() and name != "0":
            k = int(name) - 1
            if k < len(self.roll_options):
                self.choose_room(self.roll_options[k][1])
            return True
        return False

    def on_quit(self, *_):
        self.quit()
        return True

    def quit(self):
        self.gen += 1
        self.speaker.stop()
        save_settings(self.settings)
        Gtk.main_quit()

    # ------------------------------------------------------------------ drawing
    def draw_board(self, area, cr):
        w, h = area.get_allocated_width(), area.get_allocated_height()
        hc = self.settings["contrast"]
        bg = (0, 0, 0) if hc else (0.13, 0.11, 0.16)
        fg = (1, 1, 0) if hc else (0.95, 0.92, 0.85)
        room_bg = (0, 0, 0) if hc else (0.28, 0.22, 0.18)
        cr.set_source_rgb(*bg)
        cr.paint()
        pad = 10
        cell_w = (w - pad * 4) / 3
        cell_h = (h - pad * 5) / 3.45
        g = self.game
        scale = 1.35 if self.settings["large"] else 1.0

        def rect(row, col, hh=None):
            x = pad + col * (cell_w + pad)
            y = pad + row * (cell_h + pad)
            return x, y, cell_w, hh or cell_h

        def text(x, y, s, size, bold=False, color=fg, fit=None):
            cr.set_source_rgb(*color)
            cr.select_font_face("Sans", 0, 1 if bold else 0)
            cr.set_font_size(size * scale)
            room_w = fit or cell_w - 14
            width = cr.text_extents(s).x_advance
            if width > room_w:
                cr.set_font_size(size * scale * room_w / width)
            cr.move_to(x, y)
            cr.show_text(s)

        reach = {r for _, r in self.roll_options} if self.phase == "move" else set()
        here = g.loc(g.cur) if g else "none"
        # tunnels
        cr.set_line_width(3)
        cr.set_dash([8, 6])
        cr.set_source_rgba(*(fg + (0.35,)))
        for a, b in ((0, 8), (2, 6)):
            ax, ay, aw, ah = rect(ROOMS[a][1], ROOMS[a][2])
            bx, by, bw, bh = rect(ROOMS[b][1], ROOMS[b][2])
            cr.move_to(ax + aw / 2, ay + ah / 2)
            cr.line_to(bx + bw / 2, by + bh / 2)
            cr.stroke()
        cr.set_dash([])
        for r, (name, row, col) in enumerate(ROOMS):
            x, y, rw, rh = rect(row, col)
            cr.set_source_rgb(*room_bg)
            cr.rectangle(x, y, rw, rh)
            cr.fill()
            if r in reach:
                cr.set_source_rgb(*((0, 1, 1) if hc else (0.95, 0.8, 0.3)))
                cr.set_line_width(5)
            elif r == here:
                cr.set_source_rgb(*((1, 1, 1) if hc else (0.9, 0.9, 0.9)))
                cr.set_line_width(4)
            else:
                cr.set_source_rgb(*fg)
                cr.set_line_width(1.5)
            cr.rectangle(x, y, rw, rh)
            cr.stroke()
            text(x + 8, y + 20 * scale, name, 14, True)
            if r in TUNNELS:
                text(x + 8, y + rh - 8, f"tunnel to {ROOMS[TUNNELS[r]][0]}", 10)
            if r in reach:
                k = [rr for _, rr in self.roll_options].index(r) + 1
                text(x + rw - 24 * scale, y + rh - 26 * scale, str(k), 18, True,
                     (0, 1, 1) if hc else (0.95, 0.8, 0.3))
            if g:
                tools = [TOOLS[k] for k in range(6) if g.tool_loc[k] == r]
                for k, tname in enumerate(tools):
                    text(x + 8, y + rh - 26 * scale - k * 15 * scale, "* " + tname, 10)
        # entrance
        x, y, rw, _ = rect(3, 1, cell_h * 0.45)
        eh = cell_h * 0.45
        cr.set_source_rgb(*fg)
        cr.set_line_width(1.5)
        cr.rectangle(x, y, rw, eh)
        cr.stroke()
        text(x + 8, y + 20 * scale, "Front entrance", 12, True)
        if self.dice:
            text(x + rw + 14, y + 26 * scale, f"Dice: {self.dice[0]} + {self.dice[1]}", 15, True)
        if not g:
            return False
        # suspect tokens
        groups = {}
        for s in range(6):
            groups.setdefault(g.sus_loc[s], []).append(s)
        for loc, sus in groups.items():
            if loc is None:
                x, y, rw, rh = rect(3, 1, eh)
            else:
                x, y, rw, rh = rect(ROOMS[loc][1], ROOMS[loc][2])
            rad = min(rw, rh) / 9
            for k, s in enumerate(sus):
                cx = x + rad * 1.3 + k * rad * 2.3
                cy = y + rh / 2 + (rad * 0.2 if loc is not None else rad * 0.4)
                player = next((i for i, p in enumerate(g.players) if p.suspect == s), None)
                cr.set_source_rgb(*SUSPECTS[s][2])
                cr.arc(cx, cy, rad, 0, 2 * math.pi)
                cr.fill()
                if player is not None:
                    cr.set_source_rgb(*fg)
                    cr.set_line_width(4 if player == g.cur else 1.5)
                    cr.arc(cx, cy, rad + (3 if player == g.cur else 1), 0, 2 * math.pi)
                    cr.stroke()
                ini = "".join(part[0] for part in SUSPECTS[s][0].split())
                cr.set_source_rgb(0, 0, 0)
                cr.select_font_face("Sans", 0, 1)
                cr.set_font_size(rad * 0.85)
                ext = cr.text_extents(ini)
                cr.move_to(cx - ext.width / 2 - ext.x_bearing, cy - ext.height / 2 - ext.y_bearing)
                cr.show_text(ini)
        return False


def main():
    if "--version" in sys.argv:
        print(f"{APP_NAME} {VERSION}")
        return
    GLib.set_prgname("museum-mystery")
    GLib.set_application_name(APP_NAME)
    MuseumMystery()
    Gtk.main()


if __name__ == "__main__":
    main()
