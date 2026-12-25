# How Glider should feel

You say what you want, and it happens on the screen in front of you. These are product decisions already made. Don't undo one without asking.

## Speed

- It should feel instant. A one or two second wait before a simple action is too slow.
- Work towards a number. Measure with `make bench-speed`, change one thing, measure again, and keep what helped.

## Getting it right

- Clicking the wrong thing is worse than asking. If two things on the screen match, say so.
- Prefer a named control over screen coordinates.
- "Keep scrolling" keeps going until the user says stop.
- One request gives one action. It never clicks twice for one sentence.

## Simple

- One way of working, not a menu of modes. A new setting needs a strong reason.
- It works in any app. The user shouldn't have to pick one first.
- **Never ask** is the default on Windows, and the user is told so before Glider first takes control. What it still refuses is under Safety in the README.

## On screen

- Glider has its own pointer. It never fights the user for theirs.
- Show state with a small symbol, not a panel of words. Cover as little of the screen as possible.
- Stopping always works, at once: Esc twice, or saying "stop".
