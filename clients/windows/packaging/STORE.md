# Submitting Glider to the Microsoft Store

The Store name is **Glider Voice**. The Store signs the package, so people who
install from there never see "Windows protected your PC". Everything below
happens in [Partner Center](https://partner.microsoft.com/dashboard/apps-and-games/overview).

## Before you submit

1. Merge the change, so that the privacy policy address below works.
2. Get the package: open the latest green
   [CI run](https://github.com/13pathak/glider/actions/workflows/ci.yml) on
   `main`, download **glider-store-package** and unzip it once. Upload the
   `.msix` inside as it is. It is unsigned on purpose.
3. Take one to four screenshots of Glider at work, as PNG, at least
   1366 x 768. Leave private windows out of them.
4. Make a Gemini API key only for Microsoft's testers, with a low spending
   limit. Delete it once the app is approved.

## The submission, page by page

| Page | What to enter |
|---|---|
| Pricing and availability | Free, all markets. To try the Store install yourself first, choose **Private audience** under Visibility. |
| Properties | Category **Productivity**. Privacy policy `https://github.com/13pathak/glider/blob/main/PRIVACY.md`. Website `https://github.com/13pathak/glider`. Support `https://github.com/13pathak/glider/issues`. It accesses personal information: **yes**. If a declaration about live generative AI is listed, tick it. |
| Age ratings | Answer the questions as they are. Glider shows no content of its own, but it can open any site. |
| Packages | The `.msix`. |
| Store listing (English) | The texts below and your screenshots. |
| Submission options | The two texts below: why it needs `runFullTrust`, and the notes for certification. |

Microsoft's own checklist:
[Store readiness for MSIX apps](https://learn.microsoft.com/en-us/windows/apps/publish/store-readiness-checklist).

## Texts to paste

### Description

> Glider Voice needs an API key from an AI service such as Google Gemini or
> OpenRouter, or an AI model running on your own PC. The service may charge you
> for using it. You set the key as a Windows environment variable.
>
> Talk to your Windows PC, and Glider does it. Say or type what you want, such
> as "open a new tab and go to x.com" or "open the invoices folder". Glider
> looks at the screen, finds the right button, and clicks, types and scrolls
> for you.
>
> Glider uses live generative AI. An AI model decides each step from your
> request and a picture of your screen, and it can make mistakes. Watch what it
> does.
>
> You stay in charge:
> - Glider asks before it takes your mouse and keyboard, and before it posts,
>   sends, deletes or pays, unless you turn that off.
> - Press Esc twice to stop at any time.
> - Limit it to one app, and only that app's windows are shared.
>
> Your screen, your requests and your voice go only to the AI service you
> choose. Glider has no account, no ads and no tracking. It is open source.
>
> To report something the AI said or did, right-click Glider's icon near the
> clock and choose "Report a problem or a bad answer".

### Short description

> Talk to your Windows PC. An AI looks at the screen and clicks, types and
> scrolls for you.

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

Put the testers' key in place of `KEY`. Never commit it here.

> The app uses live generative AI. The description says so, and
> users can report content from the tray icon's menu.
>
> The API key is for an AI model service. It is not financial information, and
> it is optional: Glider also works with a local model (Ollama) and no key.
>
> To test:
> 1. In a Command Prompt, run:
>    setx GEMINI_API_KEY KEY
>    setx GLIDER_PROVIDER gemini:gemini-3.1-flash-lite
>    setx GLIDER_STT gemini:gemini-3.1-flash-lite
> 2. Start Glider Voice from the Start menu. It opens in the notification area.
> 3. Open Notepad. Press Ctrl+Shift+Space, type "type hello" and press Enter.
> 4. Choose Yes to both questions. Glider types "hello" in Notepad.
> 5. For voice, click Live voice, choose Yes, and say "open a new tab".
> Press Esc twice to stop at any time.

## What may come back from review

- **Policy 10.8.3.** It says apps from an individual account cannot require
  "financial information", and its examples include "API secret keys". A
  reviewer may count an AI key as one. The notes above answer that. If they
  still refuse, the way round is a Company account, which is a new account
  with a new product identity: change it in `AppxManifest.xml`.
- **Setting the key.** Glider has no screen for entering a key, so a new user
  has to set an environment variable. A reviewer may find that too hard to
  use (policies 10.1.1 and 10.4).

## The next version

Raise the version everywhere `tests/test_version.py` and
`tests/test_windows_msix.py` check, merge, and submit the new package as an
update. Store users get it automatically.
