# Museum Mystery

An accessible deduction board game for Linux (NixOS), written in Python and GTK3.

The golden astrolabe has vanished from the city museum overnight. Work out
**who** took it, **with what tool**, and **in which room**, before the other
detectives do.

Made for **blind and sighted players**:

- Every action has a one-key shortcut as well as a button.
- Everything that happens is spoken by a built-in voice (espeak-ng) and written
  to a history list and status line that screen readers such as Orca can read.
- The built-in voice can also read the button or box you Tab to (turn this off
  if you use Orca).
- Sound effects for dice, footsteps, doors, secret tunnels, cards, suggestions,
  accusations, wins and losses.
- Large text and high contrast (yellow on black) options.
- A clear map with coloured tokens and initials, and a spoken map (M key).

## Players

- 3 to 6 detectives. Any mix of humans and computer players.
- **Single player:** you against 2 to 5 computer detectives.
- **Multiplayer (hot seat):** friends share one computer. Before anything
  private happens (your turn, a card shown to you, choosing a card to show),
  a "pass the computer to ..." screen appears so nobody sees anyone else's cards.
- Computer detectives come in three levels: easy (forgetful), normal (logical),
  and hard (logical, and asks sharper questions).

## The cards

- **Suspects:** Ada Quill (curator), Basil Thorne (art dealer), Rosa Pike (night
  guard), Felix Okafor (painting restorer), Mina Sato (tour guide), Viktor Lund
  (security engineer)
- **Tools:** Glass Cutter, Grappling Hook, Fake Key Card, Smoke Pellet, Crowbar, Toy Drone
- **Rooms:** Clock Tower, Planetarium, Archive, Dinosaur Hall, Sculpture Court,
  Gem Vault, Egyptian Gallery, Gift Shop, Rooftop Cafe

## How to play

1. **Move:** roll the dice and walk to a room you can reach, take a secret
   tunnel between opposite corners, or stay put if a suggestion moved you.
2. **Suggest:** name a suspect and tool for the room you are in. The next player
   holding one of those cards shows you one in secret.
3. **Accuse** when you are sure. Right: you win. Wrong: you are out, but you
   still show cards.

Your detective notebook (N) lets you mark each card Unknown, Not it, Maybe or
Solution. Automatic notes cross off your own cards and cards shown to you.

## Keys

| Key | Action |
|-----|--------|
| R | roll the dice |
| 1–9 | choose a room after rolling |
| T | secret tunnel |
| Y | stay in the room a suggestion moved you to |
| S | make a suggestion |
| A | make an accusation |
| E | end your turn |
| N | detective notebook |
| C | hear your cards |
| P | hear which cards are still possible |
| W | where everyone is |
| M | hear the map |
| L | go to the history list |
| . (full stop) | repeat the last message |
| Escape | stop speaking |
| F1 or H | help |
| F2 | settings |
| Ctrl+N / Ctrl+Q | new game / quit |

Alt plus the underlined letter also presses any button.

## Build and run

```sh
nix-build            # builds ./result/bin/museum-mystery
./result/bin/museum-mystery
```

Or for development:

```sh
nix-shell --run "python3 museum_mystery.py"
nix-shell --run "python3 test_logic.py"   # plays 1,800 computer games to check the rules
```

Settings are saved in `~/.config/museum-mystery/settings.json`.

## License

Copyright (C) 2026 carol.

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU Affero General Public License as published by the Free
Software Foundation, either version 3 of the License, or (at your option) any
later version. See [LICENSE](LICENSE).

## Voices

The desktop app can speak with any English voice in Speech Dispatcher (such as OpenEVV and RHVoice) or
with classic eSpeak. Choose one in the "Voice for all my apps" list. Your choice works in all the apps.

## Android

The Android app is in `mobile/`. Build it with `cd mobile/android && nix-shell sdk.nix --run ./build.sh`.
Keep `mobile/android/release.keystore` and its password file safe. They are not in git, and updates must be signed with the same key.
