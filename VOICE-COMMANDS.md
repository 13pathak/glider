# Voice commands

Glider understands ordinary requests, such as "open YouTube and search for
rain sounds". The commands on this page are the special ones: short phrases
that do one thing at once. They work while **Live voice** is on, on Windows.

With a speech model on your PC, Glider can recognize short commands while
you pause. In Live, scrolling, the grid, the numbers and the next tab start
in the first short pause after the words. If you go on, Glider goes along:
"scroll down ... three posts" moves two more, and what you meant otherwise is
taken back. A click, and anything else, waits for half a second of quiet, or
in push to talk for you to release the talk keys. For dictation and
open-ended requests it uses the full recording. Set `stt_early` to `off` to
disable this head start.

With an online Live connection, your voice and screen still go to the Live
model. Without a downloaded speech model, Glider waits for the online model.

Say a command by itself, then pause. You can say it in other words too: the
ones here are examples.

## Fast Voice

Install a [local speech model](#faster-speech-recognition-on-windows).
While Glider is idle, right-click its Windows tray icon and select **Fast
Voice**. The check mark stays on between launches. Select it again to go
back to standard timing. Fast Voice is off by default.

- The tray starts its local server in the background and warms the installed
  speech model with silence. It can keep about 800 MB in memory until you
  quit or turn Fast Voice off. Warming needs no microphone or screen access.
- Voice uses 20 ms packets. During Live, try saying “scroll down” three
  times, pausing between commands. After two matching examples, the next
  repetition can start after 180 ms of quiet. Scroll up, next or previous
  tab, show grid and show numbers work the same way. The usual speech
  model checks each match. If you continue, Glider adjusts or takes back
  the early action. A wrong match can briefly move the page.
- Glider can look up a browser or named control during the pause. A click
  still waits for the end of the request and goes through the usual checks.
  For push to talk, release **Ctrl+Shift+Space** as you finish speaking.
  The keys must be released before Glider acts.
- The short-command recognizer keeps sound features in memory for this
  Live session only. “Forget my voice” clears these examples and the usual
  learned phrases. Ending Live clears the examples. Fast Voice does not
  change your online providers, shared content or confirmation settings.

For a separately started brain, set `fast_voice = true` at the top level of
your user config. For the complete tray experience use the menu, or set
`GLIDER_FAST_VOICE=1` before starting the tray. An environment override
locks the menu choice. Setting `stt_early = "off"` keeps warmup and smaller
packets but disables recognition and actions during pauses.

## To stop

- Say **"stop"**, or press **Esc twice**. Esc twice stops everything at once.
- Moving the mouse or typing while Glider acts also takes over from it.

## Faster speech recognition on Windows

If you installed the MSI, check for Parakeet in PowerShell. Run the last
line only if `parakeet:v3` is missing.

```powershell
$python = Join-Path $env:ProgramFiles "Glider\brain\python\python.exe"
& $python -I -B -m glider.cli speech-model status
& $python -I -B -m glider.cli speech-model install parakeet:v3
```

Restart Glider Tray after downloading the model. The first command can take
longer while the model loads.

- **Live voice** picks up a downloaded model automatically. Keep your
  existing speech-to-text setting if you use an online Live model.
- **Local push to talk** uses Parakeet when you set `stt = "parakeet:v3"`
  at the top level of `%USERPROFILE%\.config\glider\config.toml` and restart
  the tray. This setting keeps microphone audio local and disables online
  Live voice. Hold **Ctrl+Shift+Space** to speak and release to act.

Background noise: when the local speech model is installed, a small detector
(Silero VAD, about 1 MB, part of Glider) tells a voice from a noise. Typing or
a fan then no longer keeps a command waiting for its end.

If words lose their start, your microphone's driver may remove too much as
noise. Try the sound as it is before that: quit Glider, run `setx
GLIDER_RAW_MIC 1` in PowerShell, and start it again. `setx GLIDER_RAW_MIC 0`
goes back.

## Scrolling

| Say | What happens |
|---|---|
| "Scroll down", "scroll up" | In a feed, the next or the last post goes to the top, whole. Any other page moves nearly a screen. |
| "Scroll down a little" | A small step. |
| "Scroll down three posts" | Several at once, up to 10. |
| "Next post", "previous post" | One post on or back. |
| "Scroll the page", "scroll the page up" | The page itself, when your mouse is on something else that scrolls. |
| "Scroll to the top", "go to the bottom" | The start or the end of the page. |

Right after a scroll, "next", "more" or "again" does the same once more, "a bit
more" goes a small step on, and "up" or "down" is enough for the other way.

### Scroll inside a pop-up or a side panel

On Windows, "scroll down" moves what your mouse is on. Point anywhere at the
pop-up, by hand or with "show grid" and "53 A", and say "scroll down" or "keep
scrolling". You do not need its scroll bar. At its end the page behind it
stays where it is. After Glider clicks a button or a link by its name or
number, "scroll down" is about the page again.

### Keep scrolling

Say it once and the page moves until you say "stop". An article glides slowly.
A feed stops at each post, longer for a long one, and then goes on.

| Say | What happens |
|---|---|
| "Keep scrolling", "keep scrolling up", "auto scroll" | It starts. |
| "Scroll slowly" | It starts at a slower pace. |

| While it moves, say | What happens |
|---|---|
| "Faster", "slower", "much faster" | The pace changes. |
| "Up", "down" | It goes the other way. |
| "Wait" | It pauses. |
| "Go on" | It continues. |
| "Stop" | It ends. |

It also pauses when you move the mouse, click, press a key or change to
another window. Any other command ends it.

### Mouse scroll

| Say | What happens |
|---|---|
| "Mouse scroll" | The mouse goes to the middle of the page. Move it down and the page goes down, move it up and the page goes up: the further from the middle, the faster. In the middle the page rests. |

Click, press a key or say "stop" to end it. "Faster", "slower", "wait" and "go
on" work here too.

## Jump to words on a page

| Say | What happens |
|---|---|
| "Jump to refund policy", "scroll to the comments" | The page scrolls until those words show, wherever on it they are. |
| "Go to the shipping section" | The same. |
| "Find battery life on this page" | The same. |

A heading with the words comes first, then other text from the top down. Say
it again within a minute for the next place. Nothing is clicked or selected.
It works where the page tells Windows its text, as Chrome, Edge and Brave do.
If the words are not on the page, the online model takes over.

### Click a button further down the page

"Click the Subscribe button" also works when the button is out of view. Glider
scrolls the page to it, waits until the page stands still, then clicks. It does
this only for a button, link or field with exactly that name, in a web page or
document on Windows. If several out of view share the name, the page stays
where it is and Glider asks which one you mean.

## Numbers: click anything you can see

| Say | What happens |
|---|---|
| "Show numbers" | Every button, link and field gets a number. |
| "Hide numbers" | They go away. |
| "Always show numbers", "keep the numbers on screen" | They stay, small and faint, so "click 12" works at any time. "Hide numbers" turns this off. |

| While numbers show, say | What happens |
|---|---|
| "Seven", "click seven" | Number 7 is clicked. |
| "Right click seven", "double click seven" | The same with another click. |
| "Cancel" | The numbers go away. |

### Numbers that stay on screen

Tick **Keep numbers on screen in Live** in **Settings**, or say "always show
numbers". It is off until you do, and Glider remembers your choice.

- The numbers are small, in a tint of the page's own colour, and sit just before
  what they belong to, where the page is empty. They turn orange while you
  speak and hide while you scroll.
- In a browser only the page has them. Tabs, bookmarks and the browser's own
  buttons keep theirs out of sight: "show numbers" shows them too. A person in
  a post has one number, not one each for picture, name and handle.
- A button keeps its number for as long as it is there. What scrolls into view
  gets new ones.
- Say "click" with the number: "click 115". A number alone may mean something
  else then.
- There are none over a full-screen video or game, or while Glider scrolls by
  itself.
- "Hide numbers" turns them off, and "always show numbers" on again.

If a number lands on something like Send, Delete or Pay that you did not ask
for, Glider asks you to say "one" first.

## Grid: reach any spot on the screen

For places without a button: a picture, a map or a game.

| Say | What happens |
|---|---|
| "Show grid", "open grid" | Numbered squares cover the screen, each with four lettered parts: A and B at the top, C and D at the bottom. |
| "Hide grid" | They go away. |

Where Glider finds no button, as in a picture, "click 53 A" clicks the middle
of the part. A button on a line belongs to the part that holds most of it, or
to both when they hold about as much.

The grid leaves out a few numbers, such as 8 and 20, because they sound like
others once a letter follows.

| While the grid shows, say | What happens |
|---|---|
| "53 A" | The mouse goes to part A of square 53, onto the button there. |
| "Click 53 A", "double click 53 A", "right click 53 A" | The button in that part is clicked. If there are several, they get numbers: say one. |
| "Click 53 A top left", "53 A bottom" | Exactly that point of the part, whatever is there: top left, top, top right, left, middle, right, bottom left, bottom or bottom right. |
| "53 top left", "click 53 bottom right" | The same, if a letter is not understood. |
| "Forty three" | For something tiny: that square opens, larger, with smaller squares in it. |
| "Twenty five", in the opened square | The mouse goes there. |
| "Click twenty five", in the opened square | The mouse goes there and clicks. |
| "Back" | One grid back. |

## The mouse

| Say | What happens |
|---|---|
| "Move cursor right", "move cursor up a little" | A step, or a small one. |
| "Move cursor far left", "move cursor to the top right corner" | To an edge or a corner. |
| "Move cursor to the center" | To the middle of the screen. |
| "Move cursor down 200 pixels" | Exactly that far. |
| "Click and drag down", "click and drag right 200 pixels" | It holds the button where the mouse is, moves and lets go: for a scroll bar or a slider. |
| "Click here", "double click here", "right click here" | Clicks where the mouse is. |

| Right after a move, say | What happens |
|---|---|
| "Left", "a bit more", "back" | It goes on from there. |
| "Too far" | Half of the way back. |
| "Click" | Clicks there. |
| "Drag it down", "drag it up a little" | It drags from there. |

## Browser commands

| Say, with a browser in front | What happens |
|---|---|
| "New tab" | Opens one. |
| "Next tab", "previous tab", "tab three" | Goes to that tab. |
| "Close this tab" | Closes the tab you see. With Never ask on, it does so at once. |
| "Go to the Gmail tab" | That tab, by words of its name. From another program, the browser window that shows it comes to the front. |
| "Close the YouTube tab" | The same, and you stay on the tab you were on with Never ask on. Otherwise Glider goes to it and asks first. |
| "Reopen the last tab" | Brings back the one you closed. |
| "Go back", "go forward", "reload" | Navigates the current tab. |
| "Open the find bar", "find on this page" | Opens the browser's find bar. |

You can also type the navigation and find commands or use push to talk.
When Windows omits the app name, Glider checks for a web page and an address
bar outside it before using a shortcut.

## Desktops

| Say | What happens |
|---|---|
| "Switch desktop", "next desktop", "previous desktop" | Changes the Windows desktop. |
| "Desktop two" | Goes to that one. |
| "Start menu", "click the Windows button" | Opens the Windows Start menu. |

## Screenshots

| Say | What happens |
|---|---|
| "Take a screenshot" | The whole screen, saved in Pictures > Screenshots and copied. |

For a part of a page, put the mouse where it starts and say "take a screenshot
from here to", then the last few words you want. Both ends must be on the
screen. Gemini finds the words, so this one needs internet.

## Everyday keys, sound and windows

With a speech model on your PC these are done there, without the online model.

| Say | What happens |
|---|---|
| "Copy that", "cut that", "paste", "undo", "redo" | As the keys do. |
| "Select all", "save this file" | The same. |
| "Volume up", "volume down a little", "louder" | 10 points of 100, or 4. "A lot" is 30. |
| "Mute", "unmute" | Presses the mute key, so either word turns the sound off or on again. |
| "Pause the music", "next song", "previous song" | Presses the media keys, for what plays in any app. Pause and resume are one key. |
| "Minimize", "maximize this window" | The window in front. |
| "Switch to Word", "go to the report window" | A window that is open, by its program or its title. |
| "Close Notepad" | Closes its window. Glider asks first, unless Never ask is on. A program may still ask to save. |
| "Show desktop", "press escape" | As the keys do. |

If two windows or tabs have that name, Glider lists them with numbers: say
"two" or "the second one". It never picks one itself. With no such window on
this desktop, the online model looks at what you said.

## Later: wait, and one thing after another

| Say | What happens |
|---|---|
| "After that, open Notepad" | It is done once what Glider does now is over. |
| "Scratch that", "never mind" | Takes back the last thing that waits, or ends the waiting. |

Ask in your own words to wait: "when it says upload complete, click Publish".
Glider watches the window for those words, then does the rest.

- The online model sets up the waiting. From then on your PC looks once a
  second and sends nothing for it.
- Glider looks only while the window it began in is in front. If you go to
  another window it waits for you to come back, so nothing is clicked there.
- It stops after five minutes, or the time you name, up to an hour, and says so.
- Send, Delete, Pay and the like follow your safety setting as always. With
  Never ask, they need your own word for it in the request.
- "Stop" and **Esc twice** end the waiting and clear the list.

## Apps, keys and pages

You can also type these, or say them with push to talk. In Live voice, "open"
an app and zoom are done on the PC. Typing and other keys go to the online
model.

| Say or type | What happens |
|---|---|
| "Open Notepad", "open youtube.com" | Opens an app, a folder or a website. |
| "Type hello" | Types it where the text cursor is. |
| "Press control S" | Presses those keys. |
| "Zoom in", "zoom out" | Larger or smaller. |
| "Undo" | Undoes the last thing. |

## Buttons by their name

Try **"Click the Search button"** or **"Click the Help link"**. Say the word
"button" or "link" for the fastest response in Live on Windows. Glider checks
for a single enabled control on the page with that exact name and role.
Ambiguous requests, sensitive actions and dialogs stay on the usual path.

If your PC hears a name a little wrong ("the seddings button"), Glider takes
the one button or link it can be. If two could be meant, or a number in the
name differs, it does not guess. Apps work the same way: "open notpad" starts
Notepad.

"Click Subscribe", "click Download for Invoice 24" or "like the second post".
If more than one fits, Glider puts numbers on those: say the one you mean.

## Teach it your voice

| Say | What happens |
|---|---|
| "Learn my voice" | Glider names nine commands one by one. Say each as you always do. It takes about a minute, and "cancel" ends it. |
| "Forget my voice" | What it learned is deleted. |

Your PC may write your "show grid" as "sugar grid". Glider then remembers that
this is how you say it, after it heard it twice. It also learns by itself, when Gemini has understood
the same words twice. It learns only these nine commands, never a click, and
the list stays on your PC (`voice-learned.json` in the `.glider` folder).

## When Glider gets it wrong

If you turned on private reports (`glider reports on you/repo`), say "that was
wrong" right after a mistake. Glider marks that moment in the report and does
nothing else. To undo the step, say so as usual.
