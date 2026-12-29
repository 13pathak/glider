# Glider privacy policy

Last updated: 25 December 2026

This policy covers Glider for Windows, including "Glider Voice" in the
Microsoft Store. It is published by Ram Krishan Pathak, who is "we" below.

**In short:** Glider sends your screen, your requests and, when you speak to
it, your voice to the AI service you set it up with, so that the service can
work out what to do. We run no server and receive none of it. Glider has no
account, no ads, no analytics and no telemetry. You can have it send reports
to a private GitHub repository of your own. That is off unless you turn it on.

## What Glider sends, and when

Glider sends nothing until you give it a request or turn on Live voice, and
have said yes to sharing your screen.
It then sends to the AI service you chose:

| What | When |
|---|---|
| **Pictures of your screen.** The whole main screen, or only one app if you set **Limit to one app**. They show whatever is visible: messages, names, documents. | While a request runs. In Live voice, about once a second until you end it. |
| **Text of the app in use:** its name and the names and text of its buttons, links and fields. | While a request runs, and in Live voice. |
| **Your request,** typed or as it was heard, and what Glider did so far for it. | While a request runs. |
| **Your voice.** | While you hold Ctrl+Shift+Space, if you set up an online speech service. In Live voice, all the time until you end it. That includes other people and sounds the microphone picks up. |
| **Notes you wrote** for an app, if you made any. | When that app is in use. |

Glider does not read the contents of password fields. A password that is
visible on the screen, for example after you click "show password", is in the
picture like everything else you can see. Glider's own window and pointer are
left out of the pictures.

Everything goes over an encrypted connection, except to an AI model that runs
on your own computer, which never leaves it.

## Who receives it

Only the AI services in your own settings. Before the first picture is sent,
Glider names the ones that handle requests, speech and safety checks, and it
asks again when that list changes. Live voice has a question of its own every
time you start it. It uses Google's Gemini Live unless you set up another
service.

| Service | Used for | Its rules |
|---|---|---|
| Google (Gemini API) | Requests and speech, once you save a Gemini key in Glider's Settings or choose Gemini in your configuration. Live voice, unless you chose another service. Finding a button on the screen during Live voice, whichever service you chose for it, unless you turned that off (`grounder = ""`) | [Terms](https://ai.google.dev/gemini-api/terms), [privacy](https://policies.google.com/privacy) |
| OpenRouter, and the maker of the model you pick there | Requests, if you gave Glider an OpenRouter key and chose no other service | [Privacy](https://openrouter.ai/privacy) |
| OpenAI | Requests, speech, Live voice or safety checks, if you chose it | [Privacy](https://openai.com/policies/privacy-policy) |
| Anthropic | Requests, if you chose it | [Privacy](https://www.anthropic.com/legal/privacy) |
| Another service or a server of your own | What you chose it for | Its own |

You use these services with your own key, under your own agreement with them.
They decide how long they keep what they receive. **With a free Gemini API
key, Google says it may use what you send to improve its products, and that
people may read it.** With a paid one it says it does not use it that way. Do
not use a free key with anything private on the screen.

We do not sell or share your information, because we never have it.

Two more connections are made only when you ask for them. Downloading a speech
model fetches it from Hugging Face. The command-line update check asks GitHub
for the newest release. Like any website, they see your internet address.
Neither gets your screen, voice or requests.

### Private reports, if you turn them on

`glider reports on <owner/name>` makes Glider send a report of each session to
a private GitHub repository that you own. It is off for everyone until then,
and nothing is kept for it either. We cannot see these reports.

- **In a report:** the words Glider heard while Live voice or push to talk was
  on, which can include other people and sounds; the kind of each step
  ("click", "scroll"), shortcut names, whether it worked and how long it took;
  the kinds of errors; Glider's version.
- **Left out:** pictures, sound, API keys, text Glider typed, window titles and
  the names of controls. What you dictate is replaced by the number of words,
  as in "type [4 words]", and so is everything said about a password or a PIN.
  Glider recognizes dictation by the words around it, so a sentence can slip
  through. Do not turn reports on if that would matter. Talk that Glider hears
  in a language with another alphabet is replaced by the number of words too,
  and so are the words of a page that you ask Glider to select.
- **Before each upload** Glider asks GitHub whether the repository is private,
  and sends nothing if it is not. `glider reports show` prints what is waiting.
- **Deleting:** each upload replaces the repository's history and leaves out
  reports marked as reviewed. GitHub can keep removed data for some time.
  `glider reports off` stops it and deletes the token and unsent reports from
  your PC. Delete the repository to remove the rest.
- [GitHub's privacy statement](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement)
  applies to what is stored there.

## What stays on your computer

- **Glider's folder,** `.glider` in your user folder: which services you
  agreed to share the screen with, the safety check you picked, notes you wrote
  for apps, and speech models you downloaded. The folder `.config\glider` holds your settings, if you
  wrote any.
- **Screenshots you ask for,** in Pictures > Screenshots and on the clipboard.
- **The key you save in Settings** is kept in Windows Credential Manager,
  encrypted for your Windows account, on this PC only. Glider never shows it
  again and never writes it to a file or a log. Keys you set yourself as
  Windows environment variables stay there. Glider sends each key only to its
  own service.
- **Pictures of the screen, your voice and your requests are not saved.** They
  are in memory while Glider works. If you turn on session logs, which are off
  unless you do, they record times, kinds of steps, key names and errors.
  Private reports, also off unless you turn them on, wait in `.glider\reports`
  until they are sent.

Windows protects the files as it does the rest of your user folder. Glider
does not encrypt them.

## Your choices

- **Stop at any time:** press Esc twice, or choose **Stop** or **End voice**.
- **Take back your yes:** right-click Glider's icon near the clock and choose
  **Stop sharing and ask me again**.
- **Be asked first:** Glider starts out not asking before it sends, posts,
  deletes or pays, and what it sends or posts goes to the app or site it is
  using. To be asked each time, set **Safety checks** to **Smooth** in
  **Settings**.
- **Share less:** in **Settings**, limit Glider to one app.
- **Share nothing:** set Glider up with a model on your own computer.
- **Microphone:** turn it off for Glider in Windows Settings > Privacy &
  security > Microphone.
- **Remove your key:** choose **Remove** in **Settings**.
- **Delete what Glider kept:** remove your key, then delete the folders
  `.glider` and `.config\glider` in your user folder. Uninstalling Glider
  leaves all of these. If Glider is already gone, the key is in Windows'
  Credential Manager under Windows Credentials, as `Glider/GEMINI_API_KEY`.
- **What an AI service kept:** ask that service. We cannot see or delete it.

## Children

Glider is not made for children, and Google requires people who use the Gemini
API to be 18 or older.

## Changes and questions

Changes to this policy appear on this page with a new date, and its
[history](https://github.com/13pathak/glider/commits/main/PRIVACY.md) shows
every earlier version. For questions, or to report something the AI said or
did, [open an issue](https://github.com/13pathak/glider/issues/new). Issues are
public, so leave out anything private.
