# Submitting Glider to the Microsoft Store

The Store name is **Glider Voice**. The Store signs the package, so people who
install from there never see "Windows protected your PC". Everything below
happens in [Partner Center](https://partner.microsoft.com/dashboard/apps-and-games/overview).

## Before you submit

1. Check that the [privacy policy](https://github.com/13pathak/glider/blob/main/PRIVACY.md)
   opens and says what you want it to say. You are its publisher.
2. Get the package: open the latest
   [CI run](https://github.com/13pathak/glider/actions/workflows/ci.yml) on
   `main` whose **msi** job is green (that job installs and runs the package),
   download **glider-store-package** and unzip it once. Upload the
   `.msix` inside as it is. It is unsigned on purpose.
3. Add [the listing picture](store/glider-request.png) under Desktop
   screenshots. Glider hides its window from screen capture, so a new picture
   needs a build whose window is not excluded. PNG, at least 1366 x 768, with
   no private windows in it.
4. Turn on Issues in the repository's settings. The support link and Glider's
   "Report a problem" menu both open them.
5. Make a Gemini API key only for Microsoft's testers, with a low spending
   limit. Delete it once the app is approved.

## The submission, page by page

| Page | What to enter |
|---|---|
| Pricing and availability | Free, all markets. To try the Store install yourself first, choose **Private audience** under Visibility. |
| Properties | Category **Productivity**. Privacy policy `https://github.com/13pathak/glider/blob/main/PRIVACY.md`. Website `https://github.com/13pathak/glider`. Support `https://github.com/13pathak/glider/issues`. It accesses personal information: **yes**. If a declaration about live generative AI is listed, tick it. |
| Age ratings | Answer the questions as they are. Glider shows no content of its own, but it can open any site. |
| Packages | The `.msix`. |
| Store listing (English) | The texts below and the picture. |
| Submission options | Why it needs `runFullTrust`, below. The box appears once the package is uploaded. |
| Additional Testing Information | The notes for certification, below. Add the testers' key under Credentials with the name `Gemini key`. |

Microsoft's own checklist:
[Store readiness for MSIX apps](https://learn.microsoft.com/en-us/windows/apps/publish/store-readiness-checklist).

## Texts to paste

### Description

> Glider Voice needs an API key from an AI service such as Google Gemini or
> OpenRouter, or an AI model running on your own PC. The service may charge you
> for using it. You paste a Gemini key once, in Glider's Settings.
>
> Talk to your Windows PC, and Glider does it. Say or type what you want, such
> as "open a new tab and go to x.com" or "open the invoices folder". Glider
> looks at the screen, finds the right button, and clicks, types and scrolls
> for you.
>
> Things you can say in Live voice:
> - "Show numbers" puts a number on each button and link. "Click 12" clicks it.
> - "Show grid" covers the screen with numbered squares. "Click 53 A" clicks the
>   button there.
> - "Keep scrolling" moves the page until you say "stop".
> - "Mouse scroll" lets you steer the page with the mouse.
> - "Next tab", "new tab" and "close this tab" work in your browser.
>
> Glider uses live generative AI. An AI model decides each step from your
> request and a picture of your screen, and it can make mistakes. Watch what it
> does.
>
> You stay in charge:
> - Glider asks before it shares your screen and before it takes your mouse and
>   keyboard.
> - After that, Glider does not ask again: it can post, send, delete or pay on
>   its own. To be asked before each of those, open Settings and set Safety
>   checks to Smooth.
> - Press Esc twice to stop at any time.
> - Limit it to one app, and only that app's windows are shared.
>
> Your screen, your requests and your voice go only to the AI service you
> choose. Glider has no account, no ads and no tracking. It is open source.
> Reports of what Glider heard and did are off. If you turn them on, they go to
> a private GitHub repository of your own.
>
> To report something the AI said or did, right-click Glider's icon near the
> clock and choose "Report a problem or a bad answer".

### Short description

> Talk to your Windows PC. An AI looks at the screen and clicks, types and
> scrolls for you.

### What's new in this version

> Since 0.5.0:
> - "Click 65 A" on the grid clicks the button in that square, and "click 65 A
>   top left" clicks an exact point.
> - Numbers can stay on screen: tick "Keep numbers on screen in Live" in
>   Settings, or say "always show numbers".
> - "Scroll down" works inside pop-ups and side panels.
> - "Click and drag down" holds the mouse button, for scroll bars and sliders.

### Search terms

> voice control, AI assistant, voice assistant, hands free, automation,
> accessibility, screen assistant

### Why it needs runFullTrust

> Glider Voice is a desktop (Win32) app that operates other apps when the user
> asks it to. It reads the controls of the app in front through Windows UI
> Automation, sends mouse and keyboard input with SendInput, and watches for
> Esc pressed twice so the user can stop it at any time. It also starts its own
> bundled Python process. None of this works in an app container. Glider asks
> the user before it shares the screen and before it controls the mouse and
> keyboard.

### Notes for certification

They go on the Additional Testing Information page. The key does not go in the
notes: add it there under Credentials, named `Gemini key`. Never commit it here.

> The app uses live generative AI. The description says so, and
> users can report content from the tray icon's menu.
>
> The API key is for an AI model service. It is not financial information, and
> it is optional: Glider also works with a local model (Ollama) and no key.
>
> Safety checks start on "Never ask": after the user allows screen sharing and
> mouse control, Glider acts without asking again. The question about mouse
> control says so, the window shows "Never ask" in red, and the description
> says it. Settings > Safety checks > Smooth asks before it posts, sends,
> deletes or pays.
>
> To test:
> 1. Start Glider Voice from the Start menu. Its window opens, and its icon
>    is in the notification area.
> 2. Click Settings, paste the value of "Gemini key" from the Credentials list on
>    this page into Gemini key, and click Save.
> 3. Open Notepad. Press Ctrl+Shift+Space, type "type hello" and press Enter.
> 4. Choose Yes to both questions. Glider types "hello" in Notepad. Do not test
>    on a PC with real accounts signed in, because it acts without asking.
> 5. For voice, click Live voice, choose Yes, and say "open a new tab".
> Press Esc twice to stop at any time.

## What may come back from review

- **Policy 10.8.3.** It says apps from an individual account cannot require
  "financial information", and its examples include "API secret keys". A
  reviewer may count an AI key as one. The notes above answer that. If they
  still refuse, the way round is a Company account, which is a new account
  with a new product identity: change it in `AppxManifest.xml`.

- **Never ask as the default.** A reviewer may find it unsafe that an AI can
  send, delete or pay without asking on a new install. The notes and the
  description say it openly. If they refuse, make Smooth the default again:
  `DEFAULT` in `clients/windows/src/kept_safety.rs`.

## The next version

Raise the version everywhere `tests/test_version.py` and
`tests/test_windows_msix.py` check, merge, and submit the new package as an
update. Store users get it automatically.
