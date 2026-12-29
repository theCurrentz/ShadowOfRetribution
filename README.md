# Shadow of Retribution

A lightweight, zero-dependency **WoW Forever** (`Interface: 16001`) addon for Retribution Paladins.

Tracks **Unsealed Wrath** (`1310735`) Echo stacks with 3-stage segmented crescent arcs that ignite into a full Spell Activation Overlay at 3 stacks, additive rising embers/sparks, Holy Power diamond pips, swap-back & missing-seal combat reminders, unleash shockwaves, and custom holy magic sound effects.

- **Left Arc (default):** Echo of Command (`1311703`) — radiant solar gold & amber
- **Right Arc (default):** Echo of Righteousness (`1311704`) — celestial azure & white-gold
- **Additional Echoes supported:** Fury (`1311701`), Justice (`1311705`), Light, Wisdom, Crusader (name fallback + `/sor probe` confirmation)

## Slash Commands

| Command | Action |
| --- | --- |
| `/sor` | Open configuration window (also listed under Options → AddOns) |
| `/sor test` | Run scripted showcase (`0 → 1 → 2 → 3 → swap → unleash`) with particles & sound |
| `/sor lock` | Unlock/lock symmetric drag positioning with center symmetry guides |
| `/sor opacity <10-100>` | Set overlay opacity (also adjustable via the Opacity slider in `/sor`) |
| `/sor probe` | Print live build info, `C_Secrets.ShouldAurasBeSecret()`, and Echo/Seal buff matches |
| `/sor mute` | Toggle sound effects on/off |
| `/sor reset` | Reset all settings to defaults |

## WoW Forever Safety

- Forever-only TOC trio (`ShadowOfRetribution.toc`, `ShadowOfRetribution_Forever.toc`, `ShadowOfRetribution_Camelot.toc`, `## Interface: 16001`).
- No `COMBAT_LOG_EVENT_UNFILTERED`, no `CombatLogGetCurrentEventInfo`, no legacy `UnitBuff`/`UnitDebuff`, no Blizzard function hooks.
- Checks `C_Secrets.ShouldAurasBeSecret()` and guards aura tables/fields with `issecrettable` and `issecretvalue`; degrades silently without fake unleash bursts if auras are marked secret.
- Non-secure `UIParent` overlay frames with zero idle `OnUpdate` overhead when no stacks or bursts are active.

## Development & Assets

- Run tests:
  ```bash
  lua tests/logic_spec.lua
  lua tests/forever_spec.lua
  ```
- Regenerate procedural `.tga` textures and `.ogg` holy sound effects (stdlib Python + `ffmpeg`):
  ```bash
  python3 scripts/gen_media.py
  ```
- Install symlink into your WoW Forever `AddOns` folder:
  ```bash
  ./scripts/install.sh "/Applications/World of Warcraft/_forever_/Interface/AddOns"
  ```
