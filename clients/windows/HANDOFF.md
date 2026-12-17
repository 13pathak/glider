# Windows port: handoff notes

Where the Windows tray app stands and what comes next, so a fresh session can
carry on. Read this first, then `clients/windows/README.md` (user-facing
behaviour) and the commits on this branch.

## Where the work lives

- Fork `13pathak/freefall`, branch **`windows/tray-app`**. Never commit to
  `main`: the fork's `main` matches upstream `walidboulanouar/freefall`.
- Commit as the GitHub noreply address (GitHub refuses pushes that expose
  the private email). Set it in the clone's local git config before the
  first commit.
- If upstream is added as a remote, disable pushing to it:
  `git remote set-url --push upstream DISABLED`.
- Start a new session by cloning the fork and checking out the branch:
  `git clone -b windows/tray-app https://github.com/13pathak/freefall.git`.

## How Freefall fits together (short)

- The **brain** (Python, `freefall serve`) plans with a model, checks safety,
  and talks to clients over a loopback WebSocket,
  `ws://127.0.0.1:8765/v1/session`. The protocol is
  `protocol/freefall-protocol.v1.json`.
- **Clients** capture the screen, report state, and carry out input. macOS is
  the main one (Swift, `app/`). Windows and Linux share the Rust core in
  `clients/core`, with the wire types in `clients/protocol`.
- **Modes**:
  - Dry-run: shows what it would do.
  - Background: posts window messages to one app; the pointer never moves.
  - Guide: points and explains, never acts.
  - Drive: real mouse and keyboard through SendInput.

## Build and test setup on this PC

- Rust stable via rustup, plus the VS Build Tools (C++ workload). The repo
  pins Rust 1.98.1, but the pinned toolchain has not been run here; stable
  1.100.1 was used.
- The checkout path is long, so:
  - `git config core.longpaths true`
  - set `CARGO_TARGET_DIR=C:/ft`. Binaries land in `C:\ft\debug\`, for
    example `freefall-tray.exe`.
- The brain's venv is `C:\ft\venv`, with the brain and the `local-stt` extra
  installed. The Parakeet speech model is installed.
- Commands (Git Bash). Each runs on its own and passed at `262197c`:
  ```
  export PATH="$HOME/.cargo/bin:$PATH" CARGO_TARGET_DIR=C:/ft FREEFALL_PYTHON=C:/ft/venv/Scripts/python.exe
  cd clients
  cargo fmt --all
  cargo clippy --locked --workspace --all-targets -- -D warnings
  cargo test --locked --workspace
  cargo build --locked -p freefall-windows --bins
  cargo check --locked -p freefall-linux --all-targets --target x86_64-unknown-linux-gnu
  ```
  The last one checks the Linux client's shared-core edits. It needs
  `rustup target add x86_64-unknown-linux-gnu`.
- A running `freefall-tray.exe` locks its exe: quit it (tray icon > Quit)
  before rebuilding.

## Running it for real

- The Gemini key is in the **user** environment variable `GEMINI_API_KEY`.
  Never print or paste it; read it into the process environment only.
- Brain (PowerShell), Gemini planning plus local Parakeet speech:
  ```
  $env:GEMINI_API_KEY = [Environment]::GetEnvironmentVariable("GEMINI_API_KEY", "User")
  C:\ft\venv\Scripts\freefall.exe serve --provider gemini:gemini-3.1-flash-lite --decider structured:gemini:gemini-3.1-flash-lite --stt parakeet:v3 --runs-dir C:/ft/brain-runs
  ```
- **For Drive only**, add `--config C:/ft/brain-drive.toml`. That file holds
  just `drive_allowed = true`. While a brain runs with it, any local client
  that asks gets Drive, so stop that brain when you are done.
- Tray: run `C:\ft\debug\freefall-tray.exe`.
  - Hold Ctrl+Shift+Space and speak. A tap opens the Ask window.
  - A typed request goes in the Ask window.
  - Put `notepad` in the Private box to share only Notepad.
- Scripted checks: the tray's controls can be driven with SendMessage.
  - Control ids: request edit 101, private edit 102, log 103, Stop 104,
    mode radios 110 to 113, Allow 120, No 121, Go = IDOK (1).
  - Read the log with WM_GETTEXT on control 103.
  - Never answer the Drive consent dialog by script: that click must be the
    user's.

## What is done (commits on the branch, oldest first)

1. `f7a3670`: the tray app, the talk shortcut, the Ask window (excluded from
   screen capture), and brain auto-start. Then `545feaf`: quoting for brain
   start, Stop, and a guard against worker crashes.
2. `d58682f`, `555cf42`: push to talk.
   - WASAPI microphone at 24 kHz mono PCM16; a tap or a hold of the shortcut.
   - What the brain heard is shown in the log.
3. `abdd161`: Background typing reaches Windows 11 Notepad. Posted WM_CHAR
   now goes to the app's single text box (`winlist::only_text_box`), not its
   top-level window.
4. `535b0a5`: in Private mode the client reports the target's focused
   control (`client.state ax_focus`, via UI Automation), so the safety gate
   allows typing text with spaces.
5. `44273f0`: confirmation prompts. Risky steps show "Allow this step?" with
   Allow and No and a countdown.
   - No answer in 10 s is a no.
   - Allow ignores clicks in its first 0.7 s.
   - The core has a `Confirmer` hook; the command-line client still denies.
6. `262197c`: Drive mode, behind a "Let Freefall drive?" dialog.
   - The dialog asks once per run; the answer is never saved.
   - The window hides while driving.
   - Drive refuses input aimed at Freefall's own window.
   - `freefall-windows` (the command line) still refuses Drive.
7. `d805369`: fixes from the live safety test.
   - After Allow in Drive, the window hides and the app that was in front
     comes back before the step runs. Before, the step was refused as
     "Freefall's own window".
   - A deliberate mouse movement (3 moves within 0.25 s, `hooks::MoveBurst`)
     stops a line being typed, not only the next command.
   - A run the user stopped ends with "Stopped by you." instead of "Done.".
8. `f000aa6`: Esc answers No while the Allow prompt is up. The session reads
   no input while it waits for the answer, so before this, Esc did nothing
   until the prompt timed out. Mouse movement does not answer, since it is
   how Allow is reached.

Checked live on the user's desktop:
- Background typing in Notepad.
- Voice push to talk.
- Confirmation timeout, No, the early-click guard and Allow.
- Drive typing a sentence in Notepad after the user clicked Allow.
- Drive's safety stops (Private notepad, long typed lines of numbers):
  - Esc twice stopped the line mid-way ("interrupted: user input while
    typing", then "stopped: Esc pressed twice").
  - Moving the mouse stopped the line mid-way (after `d805369`).
  - No key was left held down afterwards (GetAsyncKeyState over all keys).
- Held keys (after `f000aa6`, run by script with the user's Drive consent):
  - "hold the shift key, then type hello world, then release shift".
  - The prompt showed "(held: shift)" with Shift really down.
  - Esc twice gave "Esc pressed, declined" and "stopped: Esc pressed
    twice", and Shift came up within 0.1 s.
  - Shift was also released every time a prompt timed out.

9. Merge of upstream **Freefall 0.3.0** (consent before the first frame,
   owner proof of the brain, the Windows client starting its own brain,
   Background needing `--private`). Our voice, confirmer and Drive consent
   now sit on upstream's run flow (`runner::run_request`). The tray answers
   the new consent step with its own Yes / No box (`win::tray::consent_gate`)
   and passes no owner token yet.
   Checked live after the merge: the consent box appeared, the user said
   Yes (kept in `~/.freefall/client-consent.json`, recipients: Google), and
   a Background "type merged" in Private notepad landed.

## What is next (in rough order)

1. **The rest of Drive's safety rails, live.** Esc twice, mouse takeover
   and the release of held keys passed on a real desktop. Still tested only
   with fakes:
   - A SendInput batch that Windows cuts short (UIPI, a secure desktop).
   - Drive clicks in full screen. Only Private-mode typing was tried.

   The TODO(drive) note in `clients/core/src/runner.rs` lists them.
2. **Focus reporting without a Private app.** Today `ax_focus` is sent only in
   Private mode (`report_focus` in `clients/core/src/session.rs`). In full
   screen, the gate asks before every typed text with a space.
3. **Installer.** `clients/windows/packaging` (Freefall.wxs) does not ship
   `freefall-tray.exe` yet. Add it, a Start-menu entry, and maybe start at
   sign-in.
4. **Owner proof in the tray.** Since 0.3.0 the core implements owner proof
   (`core/src/owner.rs`), and `freefall-windows` starts its brain with a
   token (`windows/src/brain.rs`). The tray still starts the brain its own
   way and passes no token, so Drive still needs `drive_allowed`. Switch the
   tray to `brain.rs` and pass `owner_token`; then Drive works without a
   config file.
5. Smaller items:
   - Readable command lines in the log, not cmd ids.
   - Run the pinned toolchain and `make test-protocol`.
   - Full-screen clicks with Gemini Flash Lite often came back
     `stale_target`, and the first planner reply was slow (30 to 55 s).

## Gotchas met so far

- Drive with a Private app needs that app in front when the task starts:
  "hold shift" etc. fail with `off_target_window` if the Freefall window
  (or anything else) is in front. Click into the app before the shortcut.
- The safety gate may let several rounds of typing through without asking
  and ask only later; a test that waits for the prompt must expect that.

- Windows 11 Notepad's text box is `RichEditD2DPT`: post characters to it,
  not to the top-level window.
- `cmd start` needs raw arguments (`raw_arg`) for the window title and a path
  with spaces. See `tray::brain_start_args`.
- Ctrl+Space alone switches the input language on many setups, hence
  Ctrl+Shift+Space.
- Once, "no visible window of an app named notepad" appeared while Notepad
  was open; a retry worked. Not investigated.
