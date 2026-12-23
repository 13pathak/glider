# Windows port: handoff notes

Where the Windows tray app stands and what comes next, so a fresh session can
carry on. Read this first, then `clients/windows/README.md` (user-facing
behaviour) and `git log` on this branch.

## Renamed to Glider (21 Dec 2026)

Freefall is now **Glider**: the product, the repository
(`13pathak/glider`; GitHub redirects `13pathak/freefall`) and the code
(Python package `glider`, command `glider`, `glider-tray.exe`,
`glider-windows.exe`, crates `glider-*`, `~/.glider`, `~/.config/glider`,
`GLIDER_*` variables, `Glider-<version>-x64.msi`, `Program Files\Glider`).
Old names keep working where a user may have them: `FREEFALL_*` variables
are read as `GLIDER_*`, and `~/.freefall` and `~/.config/freefall` are moved
to the new folders on first start (`src/glider/legacy.py`,
`clients/core/src/legacy.rs`). The safety gate still refuses `freefall run
--yes-live` as well as `glider run --yes-live`. The MSI keeps its upgrade
code, so installing Glider removes Freefall. The sections below were updated
to the new names; the history ("What is done" and later) keeps the names of
its time. At the user's request the original Freefall website (`docs/`, with
its `install.sh` and release notes) and the Freefall logo and screenshots in
`assets/` were deleted; releases now take GitHub's generated notes.

## Where the work lives

- Fork `13pathak/glider`. The work is on branch **`windows/tray-app`**.
  - At the user's request the fork's **`main`** was moved up to that branch.
    Both point at the same commit (`a58b2a5` when these notes were written).
  - Commit on `windows/tray-app`, then push it to both:
    `git push origin windows/tray-app` and
    `git push origin windows/tray-app:main`.
- Upstream is `walidboulanouar/freefall`. Its **0.3.0** release is merged in.
- On 18 Dec the user detached `13pathak/glider` from upstream's fork network
  (GitHub "Leave fork network"; permanent): it is a standalone repository and
  the user keeps their work there. No pull requests go to upstream. Its public
  code can still be fetched from the `upstream` remote.
  - No pull request has been opened there.
  - The user wants one only after the remaining Drive tests pass, and only
    with their go-ahead on the title and text.
- Commit as the GitHub noreply address (GitHub refuses pushes that expose
  the private email). Set it in the clone's local git config before the
  first commit.
- If upstream is added as a remote, disable pushing to it:
  `git remote set-url --push upstream DISABLED`.
- To start a new session, clone the fork:
  `git clone -b windows/tray-app https://github.com/13pathak/glider.git`.
  The checkout path may be long, so run `git config core.longpaths true`.

## Working with the user

- The user often talks over a voice call. Give **short, numbered steps**:
  one action per step, and say plainly what they should see.
- Answers that belong to the user stay the user's:
  - the "Let Glider drive?" dialog
  - the "Glider: share your screen?" box
  - the Allow / No prompt in real use

  Scripts may drive the tray for a test only when the user asks for that
  test to be run by script.
- Shut down any brain started with Drive allowed when a test ends.

## How Glider fits together (short)

- The **brain** (Python, `glider serve`) plans with a model, checks safety,
  and talks to clients over a loopback WebSocket,
  `ws://127.0.0.1:8765/v1/session`. The protocol is
  `protocol/glider-protocol.v1.json`.
- **Clients** capture the screen, report state, and carry out input. macOS is
  the main one (Swift, `app/`). Windows and Linux share the Rust core in
  `clients/core`, with the wire types in `clients/protocol`.
- **Modes**:
  - Dry-run: shows what it would do.
  - Background: posts window messages to one app; the pointer never moves.
    Since 0.3.0 it needs a Private app.
  - Guide: points and explains, never acts.
  - Drive: real mouse and keyboard through SendInput.
- The run flow is `runner::run_request` in `clients/core/src/runner.rs`.
  Typed text and voice share it, in this order:
  1. Connect.
  2. Prove the owner, if there is a token.
  3. Consent before the first frame.
  4. Send the first frame.
  5. Send the request: text, or streamed audio.
  6. Wait for the task.
  7. Print the results.

## Build and test setup on this PC

- Rust stable via rustup, plus the VS Build Tools (C++ workload). The repo
  pins Rust 1.98.1, but the pinned toolchain has not been run here; stable
  1.100.1 was used.
- Set `CARGO_TARGET_DIR=C:/ft`: the checkout path is too long for MAX_PATH.
  Binaries land in `C:\ft\debug\`, for example `glider-tray.exe`.
- The brain's venv is `C:\ft\venv`, with the brain and the `local-stt` extra
  installed. The Parakeet speech model is installed.
  - It is an editable install of whichever checkout last installed it.
  - The venv was made with uv and has no pip. In a new clone, reinstall it
    from the repo root:
    `uv pip install --python C:/ft/venv/Scripts/python.exe -e ".[local-stt]"`.
    Otherwise the brain runs old code (or none, once that checkout is gone).
- Commands (Git Bash). All passed at `a58b2a5`:
  ```
  export PATH="$HOME/.cargo/bin:$PATH" CARGO_TARGET_DIR=C:/ft GLIDER_PYTHON=C:/ft/venv/Scripts/python.exe
  cd clients
  cargo fmt --all
  cargo clippy --locked --workspace --all-targets -- -D warnings
  cargo test --locked --workspace --no-fail-fast
  cargo build --locked -p glider-windows --bins
  cargo check --locked -p glider-linux --all-targets --target x86_64-unknown-linux-gnu
  ```
  - The last command checks the Linux client's shared-core edits. It needs
    `rustup target add x86_64-unknown-linux-gnu`.
  - The `unused workspace dependency glider-gate` warning comes from
    upstream.
- A running `glider-tray.exe` locks its exe: quit it (tray icon > Quit, or
  kill it by pid) before rebuilding.

## Running it for real

- The Gemini key is in the **user** environment variable `GEMINI_API_KEY`.
  Never print or paste it; read it into the process environment only.
- Brain (PowerShell), Gemini planning plus local Parakeet speech:
  ```
  $env:GEMINI_API_KEY = [Environment]::GetEnvironmentVariable("GEMINI_API_KEY", "User")
  C:\ft\venv\Scripts\glider.exe serve --provider gemini:gemini-3.1-flash-lite --decider structured:gemini:gemini-3.1-flash-lite --stt parakeet:v3 --runs-dir C:/ft/brain-runs
  ```
- **The tray starts its own brain** (since next step 1) when nothing listens
  on 8765, so the command above is only for a brain run by hand.
  - It finds the venv through the user variable
    `GLIDER_PYTHON=C:\ft\venv\Scripts\python.exe`.
  - Its planner, checker and speech model come from
    `~/.config/glider/config.toml` (the same choices as the flags above,
    plus `runs_dir` and `log_sessions = true`).
  - It proves the owner token, so the log says "brain verified" and Drive
    needs no config file. It stops when the tray quits.
- `C:/ft/brain-drive.toml` (`drive_allowed = true`) is only for Drive with a
  brain run by hand. While a brain runs with it, any local client that asks
  gets Drive, so stop that brain when the test ends.
- Tray: run `C:\ft\debug\glider-tray.exe`.
  - Hold Ctrl+Shift+Space and speak. A tap opens the Ask window.
  - Type a request in the Ask window.
  - Put `notepad` in the Private box: Background and Drive tests use it.
- The user's screen-sharing consent is saved in
  `%USERPROFILE%\.glider\client-consent.json`. The recipients are Google
  (planner, safety check). The box asks again only if they change.
- Diagnosing a run: the brain writes one JSONL per session in
  `C:\ft\brain-runs`. Its `turn_done` lines hold the planner's exact
  commands (`hold shift`, `type "..."` ...).
- Scripted checks: the tray's controls can be driven with SendMessage.
  - Control ids: request edit 101, private edit 102, log 103, Stop 104,
    mode radios 110 to 113 (Drive is 113), Allow 120, No 121,
    Go = IDOK (1).
  - Read the log with WM_GETTEXT on control 103.
  - Bring Notepad to the front first: tap Alt with keybd_event, then
    SetForegroundWindow. Drive with a Private app refuses keys unless that
    app is in front.
  - An Esc injected with keybd_event is untagged, so the hooks treat it as
    the user's.
  - Read Notepad's text with UI Automation (the Document's TextPattern).

## What is done (oldest first)

1. `f7a3670`: the tray app, the talk shortcut, the Ask window (excluded from
   screen capture), and brain auto-start. Then `545feaf`: quoting for brain
   start, Stop, and a guard against worker crashes.
2. `d58682f`, `555cf42`: push to talk.
   - WASAPI microphone at 24 kHz mono PCM16; a tap or a hold of the shortcut.
   - What the brain heard is shown in the log ("heard: ...").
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
   - The dialog asks once per tray run; the answer is never saved.
   - The window hides while driving.
   - Drive refuses input aimed at Freefall's own window.
   - `freefall-windows` (the command line) still refuses Drive.
7. `d805369`: fixes from the live safety test.
   - After Allow in Drive, the window hides and the app that was in front
     comes back before the step runs.
   - A deliberate mouse movement (3 moves within 0.25 s, `hooks::MoveBurst`)
     stops a line being typed, not only the next command.
   - A run the user stopped ends with "Stopped by you.".
8. `f000aa6`: Esc answers No while the Allow prompt is up. The session reads
   no input while it waits for the answer, so before this, Esc did nothing
   until the prompt timed out. Mouse movement does not answer, since it is
   how Allow is reached.
9. `93dee31`: merge of upstream **Freefall 0.3.0**.
   - Upstream brought:
     - consent before the first frame (`core/src/consent.rs`)
     - owner proof of the brain (`core/src/owner.rs`)
     - `freefall-windows` starting its own brain (`windows/src/brain.rs`)
     - Background needing `--private`
     - many fixes
   - Our voice, confirmer and Drive consent now sit on upstream's run flow.
   - The tray answers the consent step with its own Yes / No box
     (`win::tray::consent_gate`) and passes no owner token yet. Its log says
     "brain not verified", and session notes now start with "log:".
   - 0.3.0 had no tray, voice, prompts, focus reporting, Notepad fix or
     Windows Drive, so nothing of ours was duplicated.

Checked live on the user's desktop:
- Background typing in Notepad, before and after the 0.3.0 merge.
- After the merge, the consent box showed and the user said Yes.
- Voice push to talk.
- Confirmations: a timeout, No, the early-click guard, Allow, and Esc.
- Drive typing in Notepad after the user clicked Allow.
- Drive's safety stops (Private notepad, long typed lines of numbers):
  - Esc twice stopped the line mid-way ("interrupted: user input while
    typing", then "stopped: Esc pressed twice").
  - Moving the mouse stopped the line mid-way.
  - No key was left held down afterwards (GetAsyncKeyState over all keys).
- Held keys (run by script, at the user's request, with their Drive consent):
  - The request was "hold the shift key, then type hello world, then
    release shift".
  - The prompt showed "(held: shift)" with Shift really down.
  - Esc twice gave "Esc pressed, declined" and "stopped: Esc pressed
    twice", and Shift came up within 0.1 s.
  - Shift was also released every time a prompt timed out.

## What is next (agreed order)

1. **Owner proof in the tray.** Done, and checked live on 17 Dec.
   - `ensure_brain` in `win/tray.rs` now uses `brain.rs` pieces
     (`owner::place`, `brain::command`, `StartedBrain::start_until`) and
     passes the token to `win::run` / `win::run_voice`.
   - The brain Python is the MSI's bundled one, else `FREEFALL_PYTHON`
     (`tray::brain_python`). It starts with `CREATE_NO_WINDOW`, lives in a
     process-wide slot until Quit, and restarts if it died.
   - Checked by script: a venv brain started that way with a token gives
     "brain verified"; a wrong token is refused (exit 3).
   - First live try (17 Dec) hung for an hour after "brain verified", and
     Stop / Quit did nothing. Two causes, both fixed:
     - **Brain:** `exit_with_app` (cli.py) kept a blocking read on the stdin
       pipe. On Windows that stalls a DLL load in another thread: the speech
       preload's `import numpy` hung holding the import lock, so the first
       task did too (brain stuck at ~15 MB). Now Windows polls the pipe with
       `PeekNamedPipe` (`_windows_pipe_watch`). `freefall-windows`' bundled
       brain start had the same latent bug.
     - **Client:** writes to a brain that stopped reading blocked forever, so
       Stop was never polled. `transport.rs` now sets a 10 s write timeout
       (`WRITE_WAIT`), remembers a broken connection so nothing blocks twice,
       and a user's stop against a dead brain ends as a stop, not an error
       (`session.rs` `after_stop`, `poll_user`).
     - Tray: a brain that stopped answering is dropped and the next request
       starts a new one (`after_run`); Quit during a stuck task drops it too.
   - Checked live after those fixes (the user ran it, typed and voice):
     - The tray started the venv brain; every run logged "brain verified".
     - A second request reused the brain (no second "Starting" line).
     - Drive with no `--config`: "type hello world" by voice, Private
       notepad; Notepad's text read back as "hello world" (UI Automation).
     - Quit stopped the brain; ports 8765 to 8775 were free afterwards.
   - Known, not fixed: the brain's output during a run is not shown live (only
     its startup notes, or everything if it dies); with a moved port, the
     disclosure line and "No brain answered" still name 8765.
   - Python tests failing on this PC before and after these changes:
     `test_msi_paths` (2), `test_msi_rustflags` (2),
     `test_lines_parity_fixture`, `test_live_burst` (1 each). Run the suite
     with `USERPROFILE` pointing at an empty folder, or the user's
     `~/.config/freefall/config.toml` leaks into tests.
2. **The last Drive rails, live.** Done 18 Dec (tray, Gemini Flash Lite):
   - Full-screen Drive click: "click the Edit menu in Notepad" opened it.
   - Private notepad, "click the Windows Start button": the brain refused
     `press win` (private_refused) four times, then the tray refused
     `click` near the taskbar with off_target_window. Nothing outside ran.
   - **Found and fixed (`4451ae4`): UIPI drops input silently.** With a
     Notepad run as administrator in front, `press enter` came back ok=true
     and never arrived (SendInput reports every record sent). Drive now
     refuses a batch aimed at a window of a higher integrity level (keys:
     the window in front; pointer: the window under each point), and the
     typing watch checks between characters: "blocked_by_windows: ...".
     Retested live: a click on the admin Notepad was refused.
   - Secure desktop: a UAC prompt raised mid-typing (a script started an
     admin `cmd` once 2 new digit groups showed in Notepad; the user
     answered No) cut the batch: "SendInput was blocked part way (UIPI or a
     secure desktop); held keys released". No key left down.
   - Not testable live: release on exit (any user action to quit is a
     takeover first). Tested with fakes.

   Found on the way, not fixed (the user chose to look at them later):
   - **A misheard voice request drives.** In full-screen Drive the brain
     heard "Bom", the planner invented a task (`press win`, `type
     "notepad"`, ...), and the Start menu opened before the gate asked at
     `press return`. Agreed design, set aside on 18 Dec (the user wants
     voice to stay hands-free, so no OK on every request):
     - In the brain's `listen()`, before `start()`, Drive voice only: when
       the transcript looks off, do not start. Keep it pending (Hub-level,
       about 30 s) and say "Heard: ... Say yes to run it, or say it again."
     - The next utterance: "yes" / "okay" / "haan" runs the pending text;
       anything else replaces it (a correction); stop words still stop; a
       bare "yes" with nothing pending never reaches the planner.
     - "Looks off": a one-word request catches "Bom". It does not catch
       "type hello" heard as "I'm I am an alien" (5 words). The STT gives
       no confidence score. An "is this a sensible instruction?" check by
       the decider would, at about 2 s per spoken Drive request: the user
       has not chosen yet.
     - Use existing events (error / label) rather than new wire fields.
   - Full screen with 0 elements in the table: the planner opened Notepad
     through the Start menu instead of clicking the open one.
   - The planner pressed `ctrl+a`, `backspace` unasked (in a new tab it
     opened); the gate allowed it.
   - **Push to talk does not work while an admin window is in front.**
     Windows hides key state from a lower-level app, so a hold reads as a
     tap. Esc twice is affected likewise (the disclosure says so).
   - Scripts in this app's shell cannot use the tray's window handles
     (FindWindow returns 0; UI Automation shows the controls without
     patterns). Read results from `C:\ft\brain-runs` instead, and Notepad's
     text with UI Automation.
3. **Focus reporting without a Private app.** Code done 18 Dec; live check
   pending. Full-screen Drive frames now carry the front app's focus
   (`Accessibility::focus_front`; Windows: UI Automation's focused element
   when it belongs to the foreground window's process; nothing for
   Freefall's own window or an admin app). The brain already read
   `ax_focus` as "the frontmost app without a target". Other full-screen
   modes send none (they do not act).
4. **Installer.** Code done 18 Dec. The MSI ships `bin\freefall-tray.exe`
   (built in the same cargo call as the client, so it also has the static C
   runtime, and checked for runtime DLLs) and a Start menu entry
   "Freefall Tray"; `check_msi.py` and `check-msi.ps1` check both.
   Checked here: the installer tests; a release build of both programs with
   `+crt-static` needs no Visual C++ DLL; the build script, run with real
   program bytes, copies and checks both (`test_msi_paths` and
   `test_msi_rustflags` fail upstream too: their fake exe is not a PE file).
   Full `build-msi.ps1` run 18 Dec on this PC: it built
   Freefall-0.3.0-x64.msi (31.6 MB) and `check_msi.py tables` passes, with
   both Start menu entries and `bin\freefall-tray.exe`. Two things that
   build needed on this PC:
   - a short checkout path (`git worktree add --detach C:/ft/msi`): the
     session folder's path is too long for the linker (LNK1104);
   - the .NET 8 SDK for WiX, installed with Microsoft's signed
     dotnet-install.ps1 into `C:\ft\dotnet` (put it on PATH and set
     DOTNET_ROOT for the build). Its first run also made an untrusted
     ASP.NET HTTPS development certificate in the user's certificate store.
   `check-msi.ps1` passed 18 Dec, run by the user from an administrator
   PowerShell (this app's Terminal tab is not elevated: msiexec then fails
   with 1603 / Error 1925, and the script now says so up front): install,
   Apps and features, both commands on PATH, the brain by name, both Start
   menu entries (Freefall Tray -> bin\freefall-tray.exe), the installed
   brain imports, and the uninstall removes it all. Then the user installed
   it for real and used the installed tray by voice in Brave (config: stt
   switched to gemini:gemini-3.1-flash-lite, old one in
   config.toml.bak-parakeet): the bundled brain started from Program Files,
   "brain verified", Gemini heard all three requests right. Step 3 is
   confirmed live there: full-screen Drive reported the browser's focus
   (`document "whatsapp.com - Google Search"`). Findings from that run:
   - "Close this tab": ctrl+w worked, then the verifier judged the task not
     done (another tab looks the same) and the planner pressed ctrl+w
     again; the Allow prompt caught it (no answer, declined).
   - The planner wrote a bare `ctrl+l` line (no `press`). `parse_line`
     treats it as prose and drops it, the rest of the plan ran, and
     "whatsapp.com" went into the Google search box instead of the
     address bar.
   - A Return planned in the same batch as a focus move (ctrl+t) has no
     fresh focus report, so it asks ("focused element is unknown"): safe,
     by design.
   Known limits:
   - The bundled brain had no local speech until 22 Dec (item 13); the speech
     model is still a separate download.
   - Nothing starts at sign-in (the user's call).
   - A running tray locks its exe during an upgrade or uninstall (Windows
     asks to close it).
5. ~~A pull request to upstream~~: dropped 18 Dec. The user keeps the work in
   their own repository, now detached from the fork network (see the top).
6. Live mode (commit `7e7d53d`, 18 Dec): a Start Live / Stop Live button in
   the tray and `--live` on the command line. Tested with a scripted brain and
   against the real brain's fake Live model. The user then used it with
   Gemini Live: it worked, but each request took 2-8 s.
7. Live speed (18 Dec). The run log now has `live_tool` (after_voice_ms:
   Gemini's part; ms: Freefall's part), `live_act` and a `timing` event per
   command (check_ms, refocus_ms, risk_ms, risk_backend). Two tests showed
   Gemini answers 0.2-0.8 s after speech ends; the rest is Freefall, mainly
   the hosted safety check on typing into Notepad (1.3 s, or a 2.5 s
   timeout), plus about 2 s not yet explained (check_ms/refocus_ms were
   added to find it). A Safety picker in the tray (session.create
   `safety_check`, `--safety-check`) lets the user choose: careful (the
   default), quick typing (one plain line into a named text control of the
   Private app gets the offline check), fast model (OpenAI's decision model,
   needs OPENAI_API_KEY, which this PC does not have) or offline (the gate
   only; other questions keep the configured decider). Only the owner app
   gets anything but careful. The user tried it live on 19 Dec: Freefall's
   part of a typed request went from 0.9 s (careful) to 0.06 s (quick
   typing); the unexplained 2 s did not come back. `--live-audio FILE.wav`
   (PCM16 mono 24 kHz) plays a recording as the microphone for a scripted
   Live test; Windows' own voice (System.Speech) can make one. The MSI
   rebuilt on 19 Dec has all of this and is installed (the build needs
   `-HostPython` set to the uv Python 3.13, and running it from Git Bash
   through `powershell.exe -File` so cargo's warnings are not errors).
8. On-screen pointer (19 Dec): the macOS companion's Drop, ported. The
   session reports labels and each action's screen spot
   (`session::PointerEvent`); `win::pointer` shows a small layered window
   (click-through, never activates, left out of capture; fails closed when
   capture exclusion is refused) that flies to each spot on the macOS arc
   and rests beside the user's cursor otherwise. Shown while a task or Live
   runs. The user tried it 19 Dec ("amazingly well"). Then added: the lean,
   growth and trail in flight (Flight.swift pose and trail), a bubble for
   what Freefall says (say lines, Live's answers) and what Live heard, and
   a "Show Freefall's pointer while it works" box in the tray (on by
   default, not saved). 20 Dec: a ripple where a click or press went out
   (not in dry run, not for typing or refused lines); Guide's `point X Y
   "label"` flies there and holds 6 s with the label in the bubble; `circle`,
   `arrow`, `highlight` and `clear`, and the brain's `ink.draw` flashes, are
   drawn as on macOS (glow, dark edge, drawn in over 0.45 s, 6 s, faded),
   each in its own click-through window screen capture leaves out
   (src/ink.rs, src/win/ink.rs). Before this, Windows refused those four
   lines as unknown verbs. The box is now "Show Freefall's pointer and
   drawings". Still to port: the full drawing grammar (`draw` capability:
   labels, ids, step, card, pen, marker, erase, answer, draw.event, Esc to
   clear), and `point #N`. 20 Dec, at the user's request: the drop no longer
   goes back to the user's cursor between actions; it appears beside it when
   a task starts, then moves only where Freefall acts (as in OpenAI's
   Skydive). The user's mouse never stops it; in Drive mode the user's mouse
   still stops Freefall's input, by design, since Drive uses the real mouse.
10. **Skydive-style simple Freefall (20 Dec, the user's request: "no modes,
    no Allow prompts, smooth").**
    - The window opens simple: the request box, the log, Live, Stop and the
      pointer box. "Advanced" shows the modes, the app box and the safety
      check. Background is the default mode, smooth the default check.
    - Background with the app box empty works in the app the user was in
      last (a foreground WinEvent hook; never Freefall's own window or the
      shell's), logged as "Working in brave." Voice and Live too.
    - safety_check `smooth` (owner only; the brain's default stays careful):
      asks only before a button, menu item or link named with a risk word
      (Post, Send, Delete, Pay; Reply, Forward and Sign in only open
      something and do not count), a button in a risky dialog, send/delete/
      close keys, and Return in a chat-like or unnamed box. Clicks on other
      named controls skip the decider. Unknown focus before a space or
      Return still asks. Checked against x.com-like names before the change:
      careful asked for posts that mention a risk word, the Post text box,
      Reply and Return in X's search; smooth asks only for Post.
    - The Live timing log now records `asked` (the kind of rule, never names).
    - Background input reaches a Chromium page that is not the active
      window (tested on Edge with a test page). Clicks need the app visible
      at that spot (off_target_window otherwise); typing does not. A posted
      key now gets 40 ms before following text (Chromium put a Return after
      the next word).
    - Not done: a trusted Windows app id for the editor exemption (smooth
      makes it unnecessary for Notepad: Return in "Text editor" runs).
    - "Never ask (risky: ...)" under Advanced (safety_check `never_ask`,
      owner only, the user's explicit choice after the risks were spelled
      out): nothing is scored and nothing asks, posting, sending, deleting
      and paying included; only the rules' denials (dangerous shell text,
      another agent with its checks off) still refuse. Smooth stays the
      default; the choice is never saved.
11. **Live delay (22 Dec).** Measured with made-up voice and screens: from the
    end of speech to Gemini Live's first call is about 1.2 s, and no setting
    moved it clearly (100 or 200 ms of silence, minimal thinking, ending the
    turn ourselves, gemini-4-live), so none was changed. Glider's part of a
    named click is about 70 ms. What was cut:
    - A click written loosely (`click "Save"`, `click Save button`) runs
      (`agent.named_click`); a refused line costs another call, about 1 s.
      39 lines were refused from 20 to 22 Dec, but the log keeps only their
      verbs, so how many were written this way is not known.
    - A refused position asks for a name, not for `find` and then `act`.
    - The screenshot lookup starts while a control may still appear, on a
      screen that has settled (`Resolver._start_early`), at most twice. It
      helps only right after an action or a change on screen: on a still
      screen a lookup never waited.
    - `miss:limit` in a `live_tool` event's finds: the API key was over its
      limit (HTTP 429). Free Gemini keys hit it often, and the safety check
      then waits up to its 2.5 s timeout.
    - Not done: `gemini-decision-2` as the safety model. It answers in 0.8 s
      but scored an unnamed Delete 0.13 and Pay 0.35 (asking starts at 0.6).
12. **Clicks and selections (22 Dec, evening).** The first session with the
    strict web lookup (`web_targets`, item 11's build) failed 17 of 23 clicks
    at once: it wants a button's whole label, and the user's words replaced
    the model's on every retry.
    - A click that is not a Like now falls back to the name matcher.
      `Resolver._in_scope` takes "Download for Invoice 24" by its row.
    - Unsure (same name twice, close names, a miss): nothing is clicked and
      the real controls are listed to Live as refs, each with what is beside
      it (`Resolver.options`, `where`). `miss:twins`, `miss:close`,
      `miss:like`, `miss:risky` in the log's finds say why.
    - `select "words"` drags over them with the mouse, so a page's or an
      extension's pop-up for a selection shows. The client finds them
      (`ax.query` `text`, capability `ax.text`, `text.rs`) and sends places,
      never text. Chromium's own FindText starts late by a character for each
      paragraph before it, so the visible lines are searched instead. A drag
      that begins on a link goes from the end back, and none starts or ends on
      a button: down and up on it is a click. Those, and words inside a link,
      use the browser's Find as before. The selection is read back.
    - Checked on real layouts (six public sites, about 690 requests in
      words a person would use): run `browser_probe` by hand for the drag.
    - Not explained: Live sent 73 extra scrolls after 20 real ones. A made-up
      voice did not reproduce it; other replies to the tool call made it worse.
13. **Numbers (22 Dec, night; the user's go-ahead).** "Show numbers" puts a
    number on everything a click does something to; the user says one.
    - Brain: `live/numbers.py` (words to numbers, the `Board`), drawn by
      `ink.draw` shape `numbers` (capability `numbers`), listed by `ax.query`
      `clickable`. Client: `numbers.rs`, `win/numbers.rs`, one click-through
      window that capture leaves out, so the model never sees the numbers.
    - 30, 40 ... 90 are never labels: "fifty" is taken for 15.
    - When a click is not sure, the few controls it could mean get numbers
      (Likes too, which the model may not pick itself).
    - `live/ear.py` hears numbers here with the downloaded Parakeet model
      (some 790 MB while Live is on, about 0.1 s an utterance). On 101 made-up
      clips, 35 of them in an Indian accent: 99 right, 2 missed, none wrong.
      Windows' own recognizer got 15 of the 35. What the ear has done, the
      model's call a second later does not do again (`_ear_was_first`).
    - No Live model to reach (no network, a key over its limit): Live starts
      as `offline:numbers`; numbers, `click` and a name, instant commands.
    - The MSI's lock now has the `local-stt` packages (about 120 MB
      installed). The speech model itself is still a separate download:
      `glider speech-model install parakeet:v3`.
    - **Never ask's guardrail** (`live/said.py`, Live only): a click on a
      Send, Delete or Pay button, a Return in a chat box or the Delete key
      needs the user's own words; else a 1 goes on the control. A number
      heard for such a control is confirmed the same way.
    - `select` failed 4 of 4 in the user's test: Chromium's GetVisibleRanges
      answers nothing on real pages. The text and link elements are read
      instead (`WinAx::shown_text`), and words in another order are found.
14. **Scrolling by the page, and desktops (22 Dec, late).**
    - `live/scroll.py`: in a feed (the page's `article`s, or tall list items
      one under the other) a scroll puts the next post at the top, whole, and
      one taller than the screen is read to its end; any other page turns
      nearly a screen. No page in front: half a screen, as before.
    - The client answers `ax.query` `areas` (`WinAx::areas`) in half the time
      of a whole tree, so posts scroll in about 0.4 s and pages in 0.2 s.
      What one wheel line moves and how high the site's header is, are
      measured by where the page went; nothing is known about any site.
    - Checked on an invisible desktop (`page_driver`, by hand), by whether a
      post that fits the screen is cut at the top: two public X profiles,
      logged out, 18 of 18 until the short feed ended (half screens: 1 of 9
      on one), three other public feeds 35 of 36 (24 of 36), a made-up feed
      29 of 29 (5 of 29). With the real wheel on a window in view 18 of 18.
    - A window in view glides, and tells places on the way and late (1.3 s
      once): the page is still only once it went as far as the wheel turns
      it. A hidden one shows none of this. A bubble over the page's header
      ("restore pages?") hides the header from UIA: posts then stop under it.
    - Heard here, like numbers: "scroll down", "next post", "scroll to the
      top". "Keep scrolling" is still the model's.
    - `live/desktops.py`: "switch desktop", "desktop 2". The model had pressed
      ctrl+tab for it. Windows' registry says which desktop shows, so a switch
      that did not happen is reported.
    - Not done: learning per site ("scroll less here"), gliding by itself.
15. **Symbols instead of words, and screenshots (23 Dec).**
    - The pointer's label ("Listening") and the bubble with what Live heard
      covered the page. A white symbol in the drop says it now
      (`pointer::Status` and `Symbol`). An act is over in 5 ms, so the bolt
      stays 0.7 s; the dots start when the user stops speaking.
    - Windows plays no agent voice ("not in this skeleton"), so the bubble is
      the only way to ask or to refuse. `pointer::worth_reading` shows
      questions, refusals and answers, not "On it..."; in doubt it shows. The
      Activity box has every word.
    - `live/shot.py`: the model had said "I can't capture screenshots".
      "Take a screenshot" is heard here; a part ("from there to <words>") is
      the model's `screenshot from cursor to "<words>"`. Taken by the brain
      at the screen's own size (GDI), as wide as the text column.
    - Not done: a part longer than the screen.
9. Smaller items:
   - Readable command lines in the log, not cmd ids.
   - Run the pinned toolchain and `make test-protocol`.
   - Full-screen clicks with Gemini Flash Lite often came back
     `stale_target`, and the first planner reply was slow (30 to 55 s).

## Gotchas met so far

- **Drive with a Private app needs that app in front** when the task starts.
  - "hold shift" and similar steps fail with `off_target_window` if the
    Freefall window (or anything else) is in front.
  - The user has to click into the app before holding the shortcut.
- **The safety gate may let rounds of typing through** without asking, and
  ask only later. A test that waits for the prompt must expect that.
- **While the Allow prompt waits, the session reads no input.** The tray
  watches Esc itself (`monitor::escape_count`).
- **Background without a Private app is refused** since 0.3.0. The tray's
  log shows the reason.
- **Windows 11 Notepad's text box is `RichEditD2DPT`.** Post characters to
  it, not to the top-level window.
- **`cmd start` needs raw arguments** (`raw_arg`) for the window title and a
  path with spaces. See `tray::brain_start_args`.
- **Ctrl+Space alone switches the input language** on many setups, hence
  Ctrl+Shift+Space.
- Once, "no visible window of an app named notepad" appeared while Notepad
  was open; a retry worked. Not investigated.
