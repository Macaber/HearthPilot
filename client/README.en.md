[简体中文](README.md) | **English**

# HearthPilot Advisor & Windows Autoplay Client

The overlay supports Hearthstone 37.2.2 Standard. It follows `GameState` and `PowerTaskList` in the official `Power.log` and tracks menu and match state through `LoadingScreen.log`, `Decks.log`, and `GameNetLogger.log`. It displays turn plans, mulligan and Discover recommendations, lethal alerts, win-rate estimates, and inferred opponent decks. On Windows, it also provides optional Win32 `SendInput` automated gameplay and auto-queue (disabled by default).

## Run the Overlay

Use Python 3.10 or later with Tkinter and the .NET 10 SDK. Place the verified `hearthpilot-r12a-eotv3-mild-18k.pt` checkpoint in `checkpoints/`, then run these commands from the repository root. See the [project setup guide](../README.en.md) for prerequisites and checkpoints.

~~~sh
python -m pip install -r requirements.txt
dotnet build exp/Experiment.csproj -c Release
python client/overlay.py
~~~

The overlay uses `config.example.json` by default. Copy it to `config.json` in the same directory to change deck profiles, backend settings, or automation options. The client configures `log.config` and removes the log file size cap in `client.config`. Restart Hearthstone manually if it was already running when the log settings changed. Use the overlay to choose a `Logs` directory or open an existing `.log` file for offline replay.

- `F8` shows or hides the overlay.
- `F9` toggles mouse click-through. Turn it off to drag the title bar, switch profiles, or use the Advice (`建议`) and Win Rate (`胜率`) buttons.
- `F10` (Windows) toggles automated gameplay (`自动打牌`).
- `F11` (Windows) toggles auto-queue (`自动续局`) between matches.

On macOS, install `pyobjc-framework-Cocoa` and `pyobjc-framework-Quartz` to enable native window styling, click-through, and global hotkeys (macOS supports read-only advice and Dry-Run testing only).

## Windows Automation & Safety

Windows automation uses pure `ctypes` Win32 `SendInput` with no extra pip dependencies. You can test action selection and coordinates safely using the overlay's Dry-Run (`演练`) toggle without sending real OS input.

1. **Pre-flight window & layout check**: With Hearthstone open, run:
   ~~~sh
   python -m client.win_input --check
   ~~~
2. **Administrator privilege (UIPI) note**: If Hearthstone or Battle.net runs elevated as Administrator while Python does not, Windows UIPI blocks `SendInput`. Run both at the same privilege level (or launch your terminal as Administrator).
3. **Manual-mouse safety pause**: When `pause_on_user_move` is enabled (default), moving the physical mouse more than `user_interrupt_px` (`120` px) during bot movement immediately releases any held button and pauses autoplay (`F10` to resume).
4. **`automation` settings in `config.json`**:
   - `enabled` / `auto_queue` / `dry_run`: Initial toggles at startup (all `false` by default).
   - `require_foreground` / `auto_focus_window`: Require Hearthstone to be the active foreground window, and optionally focus it before clicking.
   - `auto_queue_deck_slot`: Optional deck slot (`1`–`9` in the first 3×3 Tournament grid, or `"auto"` to match the active profile's `deck_name` against `Decks.log`, or `null` to queue with the currently selected deck).
   - `layout_overrides`: Optional `{"offset_x": 0, "offset_y": 0}` pixel offsets or normalized 4:3 anchor overrides (e.g., `{"end_turn": [0.917, 0.458], "menu_tournament_play": [0.816, 0.801]}`).

## JSON Decision Protocol

The client communicates with `autostone_advisor_bridge.py` over standard input and standard output, one UTF-8 JSON object per line. The backend first sends a message with `status` set to `ready`, then returns one response per request. Each request includes a `type` and game state reconstructed from the logs.

| `type` | Purpose |
| --- | --- |
| `advise` | Recommend an action and the rest of the turn sequence |
| `choose` | Recommend a Discover or Choose One option |
| `mulligan` | Recommend which opening cards to keep |
| `winrate` | Estimate the win probability of the current position |
