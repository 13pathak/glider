https://github.com/user-attachments/assets/710df94d-ae09-4e48-9273-92467d970a35

<h1 align="center">
  <img src="assets/glider.svg" width="128" height="128" alt=""><br>
  Glider
</h1>

<p align="center"><b>Talk to your Windows PC. It sees the screen and does it.</b></p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="License: MIT"></a>
  <a href="https://github.com/13pathak/glider/releases/latest"><img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4?logo=windows" alt="Windows 10 and 11"></a>
</p>

<p align="center">
  <a href="#voice-commands">Voice commands</a> ·
  <a href="#install">Install</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#safety">Safety</a> ·
  <a href="PRIVACY.md">Privacy</a>
</p>

Glider is a voice and screen assistant for Windows. It sits in the
notification area. You say (or type) what you want, such as "open a new tab
and go to x.com", "like the top post" or "open the 10th Pre-Board folder",
and it watches the screen, finds the right control and clicks, types and
scrolls for you. The Windows tray uses Drive for every request. It asks
permission before taking control of your mouse and keyboard.

It works with the model you choose: Google Gemini, OpenAI, Anthropic,
OpenRouter or a model on your own machine.

> Glider began as a fork of Freefall,
> [walidboulanouar/freefall](https://github.com/walidboulanouar/freefall)
> (MIT), and is now a standalone Windows-first project. The macOS app was
> removed; the brain and the Linux client are kept. Coming from Freefall?
> Glider replaces it when installed, moves `~/.freefall` and
> `~/.config/freefall` to `~/.glider` and `~/.config/glider` on first start,
> and still reads `FREEFALL_*` variables as `GLIDER_*`.

## What you can do with it

- **Type a request.** Click the Swift in the system tray or tap
  **Ctrl+Shift+Space**. Type a task and press **Enter** or click **Run task**.
- **Push to talk.** Hold **Ctrl+Shift+Space** anywhere, speak, and release.
- **Live voice.** Select **Live voice** to keep talking while Glider works.
  Say "stop", click **End voice** or press **Esc twice** to finish.
- **[Fast Voice](VOICE-COMMANDS.md#fast-voice).** With a local speech model
  installed, right-click the Windows tray icon while idle and select **Fast
  Voice**. It warms speech at startup and speeds up repeated short commands.
  Select it again to return to standard timing.
- **Limit access.** By default Drive can work across apps. To restrict it
  to one app, open **Settings** and enter its executable name, such as
  `notepad.exe`. The footer shows the current scope.
- **Follow along.** Glider has its own orange pointer. It shows where Glider
  acts, and [the symbol in it](#what-the-pointer-shows) what it is doing.
  Reopen the window to see everything that was said and done under
  **Activity** or click **Stop**.

## Voice commands

You can ask for anything in your own words. The commands below are the special
ones: short phrases that do one thing at once. Turn on **Live voice**, say one
by itself, then pause. Other wordings work too.

With a [speech model on your PC](VOICE-COMMANDS.md#faster-speech-recognition-on-windows),
Glider can start recognizing a command while you pause. Scrolling, the grid,
the numbers and the next tab start at once, and are taken back if you meant
something else. Clicks and everything else wait for you to finish. Local commands can work offline. When Live is connected
to an online model, it still shares your voice and screen with that model.
The [full guide](VOICE-COMMANDS.md) explains each command.

### Stop

Say **"stop"** or press **Esc twice**.

### Numbers: click anything you can see

| Say | What happens |
|---|---|
| "Show numbers" | Every button, link and field gets a number. |
| "Hide numbers" | They go away. |
| "Always show numbers", "keep the numbers on screen" | They stay, small and faint, so "click 12" works at any time. "Hide numbers" turns this off. |

| While numbers show, say | What happens |
|---|---|
| "Seven", "click seven" | Clicks number 7. |
| "Right click seven", "double click seven" | The same with another click. |
| "Cancel" | The numbers go away. |

### Grid: reach any spot on the screen

| Say | What happens |
|---|---|
| "Show grid", "open grid" | Numbered squares cover the screen, each with parts A, B, C and D. |
| "Hide grid" | They go away. |

| While the grid shows, say | What happens |
|---|---|
| "53 A" | Moves the mouse to part A of square 53. |
| "Click 53 A", "double click 53 A", "right click 53 A" | Clicks the button in that part. |
| "Click 53 A top left", "53 A bottom" | Exactly that point of the part. |
| "53 top left", "click 53 bottom right" | Parts A and D by their place, if a letter is not understood. |
| "Forty three" | Opens that square, larger, with smaller squares in it. |
| "Twenty five", "click twenty five" | In the opened square: goes there, or clicks there. |
| "Back" | One grid back. |

### Scrolling

| Say | What happens |
|---|---|
| "Scroll down", "scroll up" | The next or the last post, or nearly a screen. |
| "Scroll down a little" | A small step. |
| "Scroll down three posts" | Several at once, up to 10. |
| "Next post", "previous post" | One post on or back. |
| "Scroll the page", "scroll the page up" | The page, when your mouse is on a pop-up or a side panel. Otherwise "scroll down" moves what the mouse is on. |
| "Scroll to the top", "go to the bottom" | The start or the end of the page. |
| "Keep scrolling", "keep scrolling up", "auto scroll" | The page moves until you say "stop". |
| "Scroll slowly" | The same, at a slower pace. |
| "Mouse scroll" | The page follows your mouse: below the middle it goes down, above it up. |

| While it moves, say | What happens |
|---|---|
| "Faster", "slower", "much faster" | Changes the pace. |
| "Up", "down" | Goes the other way. |
| "Wait", "go on" | Pauses, and continues. |
| "Stop" | Ends it. |

### Jump to words on a page

| Say | What happens |
|---|---|
| "Jump to refund policy", "scroll to the comments" | The page goes to those words, a heading first. Say it again for the next place. |
| "Go to the shipping section" | The same. |
| "Find battery life on this page" | The same. |

### Mouse

| Say | What happens |
|---|---|
| "Click here", "double click here", "right click here" | Clicks where the mouse is. |
| "Move cursor right", "move cursor up a little" | A step, or a small one. |
| "Move cursor far left", "move cursor to the top right corner" | To an edge or a corner. |
| "Move cursor to the center" | To the middle of the screen. |
| "Move cursor down 200 pixels" | Exactly that far. |
| "Click and drag down", "click and drag right 200 pixels" | Holds the button from where the mouse is: a scroll bar, a slider. |

| Right after a move, say | What happens |
|---|---|
| "Left", "a bit more", "back" | Goes on from there. |
| "Too far" | Half of the way back. |
| "Click" | Clicks there. |
| "Drag it down", "drag it up a little" | Drags from there. |

### Browser commands, desktops and screenshots

| Say | What happens |
|---|---|
| "New tab", "close this tab" | Opens or closes a tab. |
| "Next tab", "previous tab", "tab three" | Goes to that tab. |
| "Go to the Gmail tab", "close the YouTube tab" | That tab, by words of its name. |
| "Reopen the last tab" | Brings back the one you closed. |
| "Go back", "go forward", "reload" | Navigates the current browser tab. |
| "Open the find bar", "find on this page" | Opens the browser's find bar. |
| "Switch desktop", "next desktop", "previous desktop", "desktop two" | Changes the Windows desktop. |
| "Start menu", "click the Windows button" | Opens the Windows Start menu. |
| "Take a screenshot" | Saves the whole screen in Pictures > Screenshots and copies it. |

For a part of a page, put the mouse where it starts and say "take a screenshot
from here to", then the last few words you want.

### Everyday keys, sound and windows

| Say | What happens |
|---|---|
| "Copy that", "cut that", "paste", "undo", "redo" | As the keys do. |
| "Select all", "save this file" | The same. |
| "Volume up", "volume down a little", "louder" | 10 points of 100, or 4. "A lot" is 30. |
| "Mute", "unmute" | Turns the sound off, or on again. |
| "Pause the music", "next song", "previous song" | For what plays, in any app. |
| "Minimize", "maximize this window" | The window in front. |
| "Switch to Word", "go to the report window" | A window that is open, by its program or its title. |
| "Close Notepad" | Closes its window. Glider asks first, unless Never ask is on. |
| "Show desktop", "press escape" | As the keys do. |

If two windows or tabs have that name, Glider lists them: say the number.

### Later: wait, and one thing after another

| Say | What happens |
|---|---|
| "After that, open Notepad" | It is done once what Glider does now is over. |
| "Scratch that", "never mind" | Takes back the last thing that waits, or ends the waiting. |

Ask in your own words to wait: "when it says upload complete, click Publish".
Glider watches the window for those words, then does the rest.

### Apps, keys and pages

You can also type these, or say them with push to talk.

| Say or type | What happens |
|---|---|
| "Open Notepad", "open youtube.com" | Opens an app, a folder or a website. |
| "Type hello" | Types it where the text cursor is. |
| "Press control S" | Presses those keys. |
| "Zoom in", "zoom out" | Larger or smaller. |
| "Undo" | Undoes the last thing. |

### Buttons by their name

In Live on Windows, try **"Click the Search button"** or **"Click the Help link"**.
With a speech model on your PC, Glider can act as soon as it hears the whole
command and verifies one exact match on the page. The usual safety checks apply.

"Click Subscribe", "click Download for Invoice 24" or "like the second post".
If more than one fits, Glider puts numbers on those: say the one you mean.

### Teach it your voice

| Say | What happens |
|---|---|
| "Learn my voice" | Glider names nine commands one by one. Say each as you always do. It takes about a minute, and "cancel" ends it. |
| "Forget my voice" | What it learned is deleted. |

### When Glider gets it wrong

With private reports on (`glider reports on you/repo`), "that was wrong" marks
the mistake in the report. It does not undo anything.

## What the pointer shows

<p align="center">
  <img src="assets/pointer-symbols.png" width="760" alt="Glider's pointer in nine states: listening, hearing you, working it out, acting, needs you, paused, moving, clicked here, and something to read">
</p>

| You see | It means | What you can do |
|---|---|---|
| **Three short bars** | Live voice is on and Glider is listening. | Say what you want, such as "scroll down". |
| **Bars that move** | It hears you. | Finish your sentence. |
| **Three dots** | It is working out what you asked for, or looking for the button. | Wait a moment. |
| **Lightning bolt** | It is clicking, typing, scrolling or pressing keys. | Watch. Press **Esc twice** to stop it. |
| **Yellow, exclamation mark** | It needs your permission for the next step. | Choose **Allow** or **No**. |
| **Yellow, two bars** | The task was stopped. | Ask for something new. |
| **A trail of dots** | The pointer is moving to where it acts next. | |
| **A ring at the tip** | It clicked there. | |
| **Words beside it** | A question, a problem or an answer. | Read it, and answer if it asks. |

The pointer is not your mouse: clicks go through it, and it is never in a
screenshot. To hide it, open **Settings** and clear **Show Glider’s pointer
and drawings**.

## Picking a button on a web page

Keep the page in front and name the visible
button and its item. Try “Click Download for Invoice 24”, “Click Add to
cart on the second row”, “Like the second post”, or “Like @bob's post”.
Glider matches these direct requests locally using the browser's Windows
accessibility controls. It counts visible items, including disabled and
already-liked ones. When two items fit, give a more specific label or a
position. On a feed, a quote such as “Like the post about morning trains”
needs to match the visible text.

The Windows client checks the foreground app, document, item and button
again after the safety check, then invokes the control once. If the post
already shows a liked state, Glider leaves it alone. If it cannot verify
the new state, check the page before trying again.

This requires a matching brain and client. Direct requests use English
action phrases. The browser must expose named buttons or links and, for
item-specific requests, article, row, list item or cell boundaries. Some
custom interfaces and canvases lack these details. More complex tasks can
still use screenshot coordinates where no named control is available.

## Install

**From the Microsoft Store:** [Glider Voice](https://apps.microsoft.com/detail/9P93X65752BG).
It installs without a SmartScreen warning. The Store can be a few versions
behind the installer below.

**Or download the newest version:** get `Glider-<version>-x64.msi` from
[Releases](https://github.com/13pathak/glider/releases/latest) and run it,
then follow steps 5 and 6 below. The installer is not code-signed yet, so
Windows SmartScreen says "Windows protected your PC": click **More info**,
then **Run anyway**. `SHA256SUMS` on the release lets you check the file
(`Get-FileHash Glider-<version>-x64.msi`).

**Or build it** from this repository on the PC (about 10 minutes):

1. Install [Rust](https://rustup.rs), Python 3.13 and the .NET SDK (for WiX).
2. Clone the repository to a short path, for example `C:\ft\glider`
   (long paths break the Rust linker):

   ```powershell
   git clone https://github.com/13pathak/glider.git C:\ft\glider
   ```

3. Build the MSI:

   ```powershell
   cd C:\ft\glider
   powershell -ExecutionPolicy Bypass -File clients/windows/packaging/build-msi.ps1 -HostPython "C:\path\to\python.exe"
   ```

4. Run `clients\windows\packaging\out\Glider-0.5.4-x64.msi`. To update,
   quit Glider Tray and run the new MSI: it replaces the installed Glider.
5. Start **Glider Tray** from the Start menu.
6. Click **Settings**, paste a [Google Gemini key](https://aistudio.google.com/apikey)
   and click **Save**. That one key covers typed requests, push to talk and
   Live. Windows Credential Manager keeps it, encrypted. For another service,
   see [Models](#models).

The installer bundles everything the brain needs (its own Python), so nothing
else is installed on the PC.

## How it works

```mermaid
flowchart LR
    V[Your voice] --> B
    S[Screen<br/>changed frames only] --> B
    B[Brain<br/>model, safety gate, tasks] -->|one command per line| C
    C[Windows app<br/>tray, pointer, input] --> W[Your apps]
    W -->|controls via UI Automation| C
    C -->|fresh frames| S
    U[You: Esc twice,<br/>mouse or keyboard] -.->|stop| C
```

- **The Windows app** (`clients/windows`, Rust) captures the screen, reads
  the controls of the app in front through Windows UI Automation, records the
  microphone, shows the tray window and the pointer, and carries out clicks,
  typing and scrolling.
- **The brain** (`src/glider`, Python, `glider serve`) runs on the same
  PC on a loopback WebSocket. It talks to the model, checks every step with
  the safety gate and keeps the task list. The tray starts it and proves it
  is its own brain before acting on anything it sends.
- **Finding the right control is fast.** Most targets are matched by name
  against the app's own control list in about 50 ms, with no model call. Only
  when that fails does a quick chooser model pick from the closest
  candidates, and only then does a vision model read a screenshot (about
  5 s). Page controls win over the browser's toolbar and extension buttons,
  and an exact name ("New tab") wins over a longer one ("New Tab Redirect").

## Live voice

Live keeps one realtime model connected (Gemini Live by default). It hears
you continuously, sees the screen about once a second while you talk and acts
through tools: `act` runs commands, `find` locates a control, `check` asks
whether something is done, `say` shows a short message, `draw` points things
out, and `task` hands long jobs to the regular planner.

Glider keeps Live on a short leash, because realtime models act fast and
sometimes too often:

- **No repeated steps.** If Live sends the step that just worked again
  before you speak (a second "new tab", the same address typed again), it is
  not run; after three tries Live is told to stop and wait for you.
- **One scroll per request, by what is on the page.** In a feed "scroll down"
  or "next post" puts the next post at the top, whole; an article moves nearly
  a screen, so you keep your place. "Scroll down two posts", "a little" and
  "scroll to the top" work too. Live scrolls on only when you ask.
- **A pop-up or a side panel under the mouse (Windows).** Point at it once, by
  hand or with "show grid" and "53 A", and "scroll down" and "keep scrolling"
  stay inside it. At its end the page behind it stays where it is. "Scroll the
  page" goes back to the page.
- **Keep scrolling (Windows).** Say "keep scrolling" once and the page moves
  until you say "stop": an article glides, a feed stops at each post. "Faster",
  "slower", "wait", "go on" and "up" work meanwhile. A click, a key or your
  hand on the mouse pauses it. After "mouse scroll" the page follows the mouse
  instead: below the middle it goes down, above it up. The brain turns the
  wheel for both itself, a little at a time.
- **Windows desktops.** "Switch desktop", "next desktop" or "desktop 2".
- **Screenshots.** "Take a screenshot" saves the whole screen; "take a
  screenshot from here to *the last words*" saves that part of a page, from
  the mouse pointer down, as wide as its column. Both ends must be on the
  screen. The picture goes to Pictures > Screenshots and the clipboard, not
  to any service, and Glider's pointer and numbers are not in it.
- **The mouse by direction (Windows).** "Move cursor right", "a little to the
  left", "far right", "to the top left corner", "to the center" or "200 pixels
  down". Right after a move the direction is enough: "a bit more", "left",
  "back". "Too far" goes half of the way back, and again half of that.
- **Any spot on the screen (Windows).** "Show grid" covers the screen with
  numbered squares, each with four lettered parts. "53 A" puts the mouse on
  that part and "click 53 A" clicks the button there; when there are several,
  they get numbers. "Click 53 A top left" clicks exactly that point. For
  something tiny, say a number alone: its square opens, magnified, as a finer
  grid, and a second number gets within about 10 pixels. "Back" goes one grid
  back. "Click here", "double click here" and "right click here" click where
  the mouse is. All of it is done on your PC and works without internet.
- **Browser keys, not toolbar clicks.** New tab is Ctrl+T, the address bar
  Ctrl+L, back Alt+Left; a click aimed at the new-tab button is turned into
  Ctrl+T, so it never lands on an extension.
- **Names, not guessed positions.** Live must name what it clicks
  (`click @"Like"`). A guessed screen position is refused, and the refusal
  lists the named controls near that spot so the retry is right.
- **Tabs stay open.** Pop-ups and compose boxes are closed with Escape, never
  with the close-tab shortcut, unless you ask to close a tab.

Live turns itself off after 4 hours.

## Safety

- **Say "show numbers".** In Live, every button, link and field gets a
  number: say "seven" to click number 7, "right click seven", or "hide
  numbers". To have them there all the time, tick **Keep numbers on screen
  in Live** in **Settings** or say "always show numbers". When Glider is not
  sure which button you mean, it numbers just those. Numbers work offline with a
  [downloaded speech model](VOICE-COMMANDS.md#faster-speech-recognition-on-windows).
- **Press Esc twice to stop.** Glider releases any keys it holds. Moving
  the mouse or typing lets you take over.
- **Drive permission.** The tray asks "Let Glider drive?" before your first
  task. Choosing **No** cancels the request. **Yes** lasts until Glider quits.
  Screen sharing has a separate prompt.
- **Safety checks** are under **Settings**. Glider starts with **Never ask**,
  also after an update; pick another choice there to be asked. Glider
  remembers what you pick.

  | Choice | Asks you before |
  |---|---|
  | Smooth | posting, sending, deleting, paying and similar buttons, and Enter in a chat box |
  | Careful | every risky step, checked by the safety model (1 to 2 s each) |
  | Quick typing | like Careful, but plain typing into a named box of the Private app is checked instantly |
  | Fast model | every risky step, checked by OpenAI's decision model (needs `OPENAI_API_KEY`) |
  | Offline | only the offline rules: instant, weaker |
  | **Never ask** (default) | nothing: Glider posts, sends, deletes, pays and closes windows on its own. In Live, a Send, Delete or Pay button you did not ask for gets a number to say instead of a click. Disk-wiping and similar commands are still refused |

- **Allow / No prompts**, in the choices that ask, show over your apps with a
  10 s countdown. No answer is a no, Esc is a no, and Allow ignores clicks in
  its first 0.7 s.
- **Password fields** are never read or sent.

## What leaves your PC

The [privacy policy](PRIVACY.md) has the full list.

- **To your model provider:** the screen (changed frames only), the text of
  the controls of the app in use, and your request. In Live, your voice and
  the screen go to the Live model the whole time Live is on.
- **Before the first frame** Glider names who will receive your screen and
  asks. It asks again whenever that list changes. To take your yes back,
  right-click the tray icon and choose **Stop sharing and ask me again**.
- **Limit to one app** in **Settings** shares only that app's windows and
  blacks out the rest of the screen.
- **Private reports, only if you turn them on.** `glider reports on you/repo`
  sends a timeline of what Glider heard and did to a private GitHub repository
  of yours, to find out later what went wrong. Off by default.
- **Nothing else.** There is no telemetry. Run logs stay on the PC and
  record timings, step types, key names and error kinds, never what you typed
  or the names on screen. The Glider window and
  pointer are left out of every screen capture.

## Models

One `vendor:model` string picks each model, in the brain's config
(`%USERPROFILE%\.config\glider\config.toml`) or `GLIDER_*` variables.

| What | Setting | Examples |
|---|---|---|
| Planner | `provider` | `gemini:<model>`, `openai:<model>`, `anthropic:<model>`, `openrouter:<model id>`, `ollama:<model>` |
| Live model | `live_provider` | `gemini-live:<model>` (default), `openai-realtime:<model>` |
| Screenshot fallback for lookups | `grounder` | `gemini-computer-use:<model>`, or `""` for none |
| Speech to text (push to talk) | `stt` | `gemini:<model>`, `openai:gpt-4o-mini-transcribe`, `parakeet:v3` (on this PC, no key) |
| Safety and quick decisions | `decider` | `openai:gpt-6-luna`, `structured:<provider>`, `local` |

The Gemini key saved in the tray's **Settings** sets the planner to
`gemini:gemini-3.8-flash` and speech to text to `gemini:gemini-3.5-flash-lite`
where you name nothing else. The benchmark has not measured that planner yet.
Other keys come from **user** environment variables (`OPENAI_API_KEY`,
`ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, ...). Glider
writes no key to a file. A local model (Ollama, LM
Studio, vLLM) keeps everything on the PC.

## Command line

The installer also puts `glider-windows` on PATH, for scripted runs:

```powershell
glider-windows --text "open notepad and type hello" --mode dry-run
glider-windows --text "type hello" --mode background --private notepad
```

The brain has its own command line (`glider serve`, `glider doctor`,
`glider replay runs\`, `glider mcp` for use from other agents such as
Claude Code). See `glider --help`.

## Develop

```
src/glider/        the brain (Python): models, Live, lookups, safety gate
clients/core/        the shared client core (Rust): session, privacy, runner
clients/windows/     the Windows app: tray, pointer, capture, input, UI Automation
clients/linux/       the Linux client (preview)
clients/protocol/    wire types; the spec is protocol/glider-protocol.v1.json
tests/               brain tests, offline
```

```powershell
python -m pytest -q                                     # brain tests (offline)
cargo test --manifest-path clients/Cargo.toml --workspace --exclude glider-linux
```

[clients/windows/README.md](clients/windows/README.md) describes the Windows
app in detail.
[CONTRIBUTING.md](CONTRIBUTING.md) has the rules that keep Glider safe to
run on people's machines; report security problems privately
([SECURITY.md](SECURITY.md)).

## License

MIT. See [LICENSE](LICENSE). Glider is built on Freefall by Walid Boulanouar
and contributors ([walidboulanouar/freefall](https://github.com/walidboulanouar/freefall));
the Windows tray, pointer, Live work and the other changes in this repository
are by its maintainers here.
