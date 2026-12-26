# Termux Fighter

A zero-dependency terminal fighting game built with Python 3 (`curses`), designed specifically for **Termux** on Android and standard Linux terminals.

## Features

- **3 Playable Fighters:**
  - **KAI** (Dojo Master) — Balanced striker, `HADOU WAVE` energy projectile
  - **SORA** (Shadow Ninja) — Blazing speed & dash, `KUNAI STORM` rapid projectile
  - **IRON** (Titan Brawler) — High HP & heavy strikes, `SHOCKWAVE` knockback blast
- **2 Game Modes:** `1P vs AI` (Easy / Normal / Hard) and `2P Local` (shared keyboard)
- **3 Stages:** `DOJO`, `ROOFTOP`, `CYBER`
- **Full Fighting Mechanics:**
  - Startup / active / recovery frame timing
  - Standing & low sweep kicks, jump/air kicks, dash, block (plus hold-back-to-block), chip damage
  - Special meter (50 SP to launch signature projectile) & projectile-vs-projectile **CLASH!**
  - Combos with damage scaling, counter-hits, hitstop freeze frames, screen shake, particle sparks, and trailing HP bars
  - Best-of-3 rounds with 60s timer, KO slow-mo, pause menu, and match stats
- **Termux-Friendly:** Runs smoothly inside `64x19`+ terminals with automatic UTF-8/ASCII fallback and hold-decay input buffering (works even without terminal key-up events).

## Mobile Touch Version (Offline HTML5 Browser)

Open [index.html](index.html) directly in Chrome/Firefox on your phone (100% offline, zero internet or CDN needed), or launch it from Termux:

```bash
termux-open ~/termux-fighter/index.html
```

Or serve it locally from Termux:
```bash
cd ~/termux-fighter && python3 -m http.server 8000
# Then open http://localhost:8000 in your phone browser
```

## Run Terminal Version in Termux (Android)

1. Install Python (no `pip` packages needed):
   ```bash
   pkg update && pkg install python
   ```
2. Copy `fighter.py` into Termux (or create it with `nano fighter.py` / `curl`) and run:
   ```bash
   python3 fighter.py
   ```
3. Tip: **Rotate your phone to landscape** or pinch-zoom out slightly if you see the screen-size warning (`64x19` minimum).

### Optional: Touch-Friendly Termux Extra-Keys

To add dedicated movement and attack buttons above your Android keyboard while playing, add this to `~/.termux/termux.properties`:

```properties
extra-keys = [['a','d','w','s','j','k','l','i','u','p']]
```

Then run:

```bash
termux-reload-settings
```

## Controls

### 1P vs AI (Either side works!)
| Action | Keys |
| --- | --- |
| Move Left / Right | `A` / `D` or `←` / `→` |
| Jump | `W` or `↑` or `Space` |
| Crouch | `S` or `↓` |
| Punch | `J` (or `F`) |
| Kick / Low Sweep (`S`+Kick) | `K` (or `G`) |
| Special Move (50% SP) | `L` (or `H`) |
| Block (or hold away) | `I` (or `E`) |
| Dash | `U` (or `Q`) |
| Pause / Menu | `P` / `Esc` |

### 2P Local (Shared Keyboard)
| Action | Player 1 | Player 2 |
| --- | --- | --- |
| Move | `A` / `D` | `←` / `→` |
| Jump / Crouch | `W` / `S` | `↑` / `↓` |
| Punch / Kick / Special | `F` / `G` / `H` | `J` / `K` / `L` |
| Block / Dash | `E` / `Q` | `I` / `U` |

## Run Tests

```bash
python3 tests/test_fighter.py
```
