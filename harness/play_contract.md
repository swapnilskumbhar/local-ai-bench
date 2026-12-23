

## How your game is played and tested

The harness plays your game through `window.game`. Positions are in metres with y pointing up, speeds in m/s, angles in degrees.

- `game.missions`: array of mission ids.
- `game.controls(mission)`: array of `{key, does}`. `key` is a `KeyboardEvent.code` such as `"ArrowUp"` or `"Space"`, `does` says in a few words what it does. Add `view: true` to keys that only change the view. List only keys for flying, and leave out menu keys such as start and retry.
- `game.start(mission, seed)`: starts that mission at once, skipping menus. Wind, start position and everything else that varies must come only from `seed`, never from `Math.random()` or the clock.
- `game.manual`: while this is `true` your own animation loop must neither advance nor draw. The harness then calls the next two.
- `game.step(dt)`: advances the game, including the camera, by `dt` seconds. The same mission, seed, keys and steps must always give exactly the same flight.
- `game.render()`: draws the current moment, with the HUD.
- `game.autopilot()`: the array of keys a perfect player would hold right now. It only suggests keys and changes nothing. It must be able to win every mission with the same controls a player has. When it asks for no keys, return `[]`.
- `game.state()`: a fresh object
  `{status: "flying" | "landed" | "crashed", reason, t, x, y, z, vx, vy, vz, tilt, fuel, target: {x, y, z, radius}, screen: {ship, target}, hud}`
  - `x, y, z` is the point of the ship that touches down or is caught. In a perfect landing it meets `target`. `target` moves if the landing place moves, and `radius` is how far off is still safe.
  - `t` is seconds since the start, `tilt` is degrees away from upright, `fuel` goes from 1 to 0, and `reason` is a short explanation of a crash.
  - `screen.ship` and `screen.target` are `[x, y]` in page pixels, or `null` when behind the camera.
  - `hud` holds what the player can read on screen, for example `{"height": "120 m", "wind": "5 m/s from the left"}`.

Listen for keys with `keydown` and `keyup` on `window`, using `event.code`.

Two tools play the game for you:
- `test_flight` flies one mission and returns a report and pictures. With `pilot: "self"` the pilot is another copy of you that has not seen the code, only the screen, the HUD and the controls. The game waits while it thinks. `"autopilot"` uses your `game.autopilot()`, `"human"` is your autopilot with a person's slow reactions and mistakes, `"idle"` touches nothing.
- `playtest` checks the rules above, then sends many simulated players through each mission and compares how often they land with the targets.

Work in a loop: fly, read the report, fix, and fly the same mission and seed again to see whether the fix worked. The job is done when `playtest` passes on all missions with your latest files and you have flown every mission yourself at least once. Final scoring uses seeds you have not seen.
