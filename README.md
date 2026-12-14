# Rebel Vehicles for Lambda Wars

A drivable rebel **jeep** and **airboat** for [Lambda Wars](https://store.steampowered.com/app/270370/), as
**sandbox units**. This is a work in progress.

They are not part of any faction's build tree, so they do not appear in Annihilation or other modes. No stock
game files, units or modes are changed: everything here is new files.

## Install

1. Find your Lambda Wars folder (Steam, right click the game, Manage, Browse local files).
2. Copy the `lambdawars` folder from this repository into it. You should end up with:
   - `lambdawars/python/lwjeep/`
   - `lambdawars/python/autorun_once/lwjeep_load.py`
   - `lambdawars/materials/models/gibs/airboat_broken_gibs/airboat001.vmt`
3. Start the game, open a **sandbox** map, click **Units** and spawn **Rebel Jeep** or **Rebel Airboat**.

To uninstall, delete the `lwjeep` folder, `lwjeep_load.py` and `airboat001.vmt`.

The loader runs in every game session and writes `lwjeep_load.log` in the `lambdawars` folder, so look there if
the units are missing. In multiplayer, everyone needs the same files.

## The vehicles

| | Rebel Jeep | Rebel Airboat |
|---|---|---|
| Role | hits hard, breaks lines | harasses and keeps moving |
| Health | 500 | 380 |
| Top speed | 450 | 520 |
| Weapon | tau cannon, range 900 | pulse cannon, range 750 |
| Handling | grips, leans, reverses to close spots | swivels on the spot, reverses, skids |
| Abilities | Tau Charged Shot, Ram Boost | none yet |

Both have a seated rebel driver and a cannon that turns independently of the hull.

## Controls

Right click to move and attack as with any unit. With **Control Unit**:

| Input | Jeep | Airboat |
|---|---|---|
| W / S | drive / reverse | thrust forward / back |
| A / D | steer | swivel (also when stopped) |
| Mouse | aim cannon | aim cannon |
| Left mouse | fire | fire |
| Right mouse | hold to charge, release to fire | |
| Shift | ram boost | |

## Tuning

Most numbers (damage, cooldowns, handling) are constants or class attributes near the top of
[`jeep.py`](lambdawars/python/lwjeep/jeep.py) and [`airboat.py`](lambdawars/python/lwjeep/airboat.py).
Body lean, dust, seats and other looks are in [`visual.py`](lambdawars/python/lwjeep/visual.py).

## How the visuals work

The game always draws units flat, so each vehicle's real model is made invisible and a client-side copy is drawn
in its place. The copy can lean, squat and dive, and it carries the driver. It is cosmetic only: movement,
shooting and hitboxes use the real unit.

## Known limits

- Balance values are first guesses.
- Tested mainly in a sandbox on `hlw_abandoned`, much of it by script. Multiplayer, water maps and tight
  streets are untested.
- The team colour outline stays flat while the body leans.
- The airboat cannon turns further to the right than to the left, because of how the model's gun is mounted.

## Assets

This repository contains only scripts and one small material file. The game does not ship a material for its
wrecked airboat engine, so `airboat001.vmt` points that model at the airboat's own texture. Models, textures,
sounds and effects are the ones that come with the game and are not included here.
