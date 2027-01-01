//! The tray app's decisions, OS-neutral and tested on any OS.
//!
//! `glider-tray` sits in the notification area. The talk shortcut
//! (Ctrl+Shift+Space) or a click on the icon opens the Ask window: type a
//! request and press Enter. Each request runs one Drive session with the
//! same runner and backends as `glider-windows`, on a worker thread, and
//! its lines go to the window's log. The Win32 side is `win::tray`.
//!
//! Drive mode moves the real mouse and keyboard. The tray offers it only
//! after the user says yes in its consent dialog (once per run, never saved);
//! the command-line client still refuses it.

use std::ffi::OsString;
use std::path::PathBuf;

use glider_client_core::protocol::{DEFAULT_BRAIN_URL, Mode};
use glider_client_core::runner::{self, Args};
use glider_client_core::safety::{UserEvent, UserEventKind};

use crate::saved_key::NEEDED;

/// The talk shortcut, as shown in the window and the tray menu.
/// Ctrl+Space alone switches the input language on many Windows setups.
pub const HOTKEY_LABEL: &str = "Ctrl+Shift+Space";

/// Opened from the tray menu. The Microsoft Store wants all three within
/// reach: the policy, a way to report what the model said or did, and a way
/// to take the screen-sharing yes back.
pub const PRIVACY_URL: &str = "https://github.com/13pathak/glider/blob/main/PRIVACY.md";
pub const REPORT_URL: &str = "https://github.com/13pathak/glider/issues/new";
pub const CONSENT_FORGOTTEN: &str = "Screen sharing: your yes was taken back, and so was Drive's. \
    A running task stops, and Glider asks again before it shares your screen or drives.";

/// How long one request may run before the tray gives up on it.
pub const TASK_SECONDS: u64 = 120;

/// Push to talk: the microphone rate the brain expects (PCM16 mono).
pub const MIC_RATE: u32 = 24_000;
/// 40 ms of audio per media frame, as on macOS.
pub const CHUNK_BYTES: usize = MIC_RATE as usize * 2 * 40 / 1000;
/// "1": the microphone's sound before the driver changes it (`win::mic`).
pub const RAW_MIC_ENV: &str = "GLIDER_RAW_MIC";
pub const FAST_VOICE_ENV: &str = "GLIDER_FAST_VOICE";

/// A per-user tray preference. Never start a process on login or change
/// the user's speech provider, credentials or consent.
pub fn fast_voice_file(home: &std::path::Path) -> std::path::PathBuf {
    home.join(".glider").join("fast-voice.enabled")
}

pub fn set_fast_voice(home: &std::path::Path, on: bool) -> std::io::Result<()> {
    let path = fast_voice_file(home);
    if on {
        std::fs::create_dir_all(home.join(".glider"))?;
        std::fs::File::create_new(path)?;
    } else {
        std::fs::remove_file(path)?;
    }
    Ok(())
}
/// Held shorter than this, the talk shortcut is a tap: it opens the Ask
/// window and nothing recorded is sent.
pub const TAP_MS: u64 = 300;

/// The longest a confirmation waits for a click before it answers no, as
/// on macOS (Settings > Countdown, 1-10 s). The brain's own countdown (60 s)
/// is only a backstop.
pub const CONFIRM_MAX_S: u64 = 10;
/// Allow ignores clicks for this long after the prompt appears, so a click
/// meant for something else never approves a step the user has not read.
pub const CONFIRM_ARM_MS: u64 = 700;

/// Safety checks are independent of Drive. `kept_safety` picks the one the
/// window opens with: Never ask until the user picks another.
pub const SAFETY_CHOICES: [(&str, &str, &str); 6] = [
    (
        "Smooth (ask before posting, sending, deleting or paying)",
        "smooth",
        "Safety check: smooth. Glider asks you only before something that cannot be taken back: \
         posting, sending, deleting, paying and the like.",
    ),
    (
        "Careful (checks every step)",
        "careful",
        "Safety check: careful. The brain's safety model checks every risky step, about 1-2 s each.",
    ),
    (
        "Quick typing in Private app",
        "quick_typing",
        "Safety check: quick typing. A line typed into a named text box of the Private app gets the \
         instant offline check; Enter, shortcuts, clicks and everything else still go to the safety model.",
    ),
    (
        "Fast model (needs OpenAI key)",
        "fast_model",
        "Safety check: fast model. OpenAI's decision model checks every risky step, so the screen also \
         goes to OpenAI. Needs OPENAI_API_KEY; without it the brain stays careful.",
    ),
    (
        "Offline check (instant, weaker)",
        "offline",
        "Safety check: offline. Only the offline check runs: instant and nothing is sent for it, but it \
         cannot see the screen and misses more. Send, delete and pay buttons still ask you.",
    ),
    (
        "Never ask (can send, delete or pay without approval)",
        "never_ask",
        "Safety check: NEVER ASK. Glider will not ask you before anything, not even posting, sending, \
         deleting or paying, and no model checks its steps. In Live, a Send, Delete or Pay button you did \
         not ask for gets a number instead of a click: say it, or not. Only commands that wipe a disk or similar are \
         still refused. Pick Smooth to be asked before what cannot be undone.",
    ),
];

/// Careful uses the default checks of the brain.
pub fn safety_check(index: usize) -> Option<String> {
    SAFETY_CHOICES
        .get(index)
        .map(|c| c.1)
        .filter(|v| *v != "careful")
        .map(str::to_string)
}

/// The setting for numbers that stay (`kept_safety::numbers_stay`).
pub const KEEP_NUMBERS_LABEL: &str = "Keep numbers on screen in Live (say “click 12”)";
pub fn keep_numbers_line(on: bool) -> &'static str {
    if on {
        "Numbers stay on screen while Live is on. Say “hide numbers” to turn this off."
    } else {
        "Numbers show only when you ask. Say “always show numbers” to keep them on screen."
    }
}

/// Drive consent is session-local and separate from sharing the screen.
pub const DRIVE_CONSENT_TITLE: &str = "Let Glider drive?";
pub const DRIVE_CONSENT_TEXT: &str = "Glider will move your mouse and type on your keyboard. \
    It can work across apps unless you limit it to one app in Settings.\n\n\
    Move your mouse or type to take over. Press Esc twice to stop.\n\n\
    Allow this until Glider quits?";
/// Added while Never ask is picked, which is where a new user starts: this
/// is the only question before Glider acts on its own.
pub const DRIVE_CONSENT_NEVER_ASK: &str = "Safety checks are set to Never ask: Glider will send, post, delete or pay \
    without asking you first. To be asked, choose No and pick Smooth in Settings.\n\n";

/// The Drive question for the picked safety check.
pub fn drive_consent_text(safety: Option<&str>) -> String {
    let note = if safety == Some("never_ask") {
        DRIVE_CONSENT_NEVER_ASK
    } else {
        ""
    };
    let (body, question) = DRIVE_CONSENT_TEXT
        .rsplit_once("\n\n")
        .unwrap_or(("", DRIVE_CONSENT_TEXT));
    format!("{body}\n\n{note}{question}")
}

/// Keep validation in the shared parser. Only the tray can promote a
/// validated request to Drive, and only after the user explicitly agrees.
fn drive_args(text: Option<&str>, private: Option<&str>, consent: bool) -> Result<Args, String> {
    let mut argv = vec![
        "--brain".into(),
        DEFAULT_BRAIN_URL.into(),
        "--seconds".into(),
        TASK_SECONDS.to_string(),
    ];
    if let Some(text) = text {
        let text = text.trim();
        if text.is_empty() {
            return Err("Type a request first.".into());
        }
        argv.extend(["--text".into(), text.into()]);
    }
    if let Some(app) = private.map(str::trim).filter(|s| !s.is_empty()) {
        argv.extend(["--private".into(), app.trim_end_matches(".exe").into()]);
    }
    let mut args = runner::parse_args(&argv)?;
    if !consent {
        return Err("Drive was declined. Nothing started.".into());
    }
    args.mode = Mode::Drive;
    args.drive_consent = true;
    Ok(args)
}

pub fn request_args(text: &str, private: Option<&str>, consent: bool) -> Result<Args, String> {
    drive_args(Some(text), private, consent)
}

pub fn voice_args(private: Option<&str>, consent: bool) -> Result<Args, String> {
    drive_args(None, private, consent)
}

/// How long Live may stay on before it turns itself off: a guard against a
/// Live left on by mistake (the brain keeps the Gemini Live connection going
/// past its own session limits).
pub const LIVE_SECONDS: u64 = 4 * 60 * 60;

/// Continuous voice uses the same Drive session with a longer timeout.
pub fn live_args(private: Option<&str>, drive_consent: bool) -> Result<Args, String> {
    Ok(Args {
        live: true,
        seconds: LIVE_SECONDS,
        ..voice_args(private, drive_consent)?
    })
}

pub const LIVE_CONSENT_TITLE: &str = "Start live voice?";
/// Asked each time Live is turned on: what Live sends, and for how long.
pub const LIVE_CONSENT_TEXT: &str = "Your microphone and screen stay connected to the configured voice model \
    (Gemini Live by default) until you stop. If you selected one app, only its windows are shared.\n\n\
    Glider can move your mouse and type. Anything it hears, including a nearby video, \
    can be taken as a request.\n\n\
    Use Stop or press Esc twice to end the conversation. Start live voice?";

/// Said when Live starts, after the screen disclosure.
pub const LIVE_DISCLOSURE: &str = "Live: the microphone stays on and goes to the brain's Live model \
    until you turn Live off.";

/// Said before a push-to-talk run, after the screen disclosure: where the
/// voice goes.
pub const VOICE_DISCLOSURE: &str = "While you hold the talk shortcut, your voice goes to the brain, \
    which sends it to the speech-to-text service it is set up with (or a speech model on this PC).";

/// Microphone audio in 40 ms pieces (20 ms in Fast Voice). The rest waits for more, or
/// for [`Chunker::flush`] when the keys are let go.
#[derive(Debug, Default)]
pub struct Chunker {
    pending: Vec<u8>,
    fast: bool,
}

impl Chunker {
    pub fn new(fast: bool) -> Self {
        Self {
            fast,
            ..Self::default()
        }
    }

    pub fn push(&mut self, pcm: &[u8]) -> Vec<Vec<u8>> {
        self.pending.extend_from_slice(pcm);
        let size = if self.fast { CHUNK_BYTES / 2 } else { CHUNK_BYTES };
        let whole = self.pending.len() / size * size;
        let out = self.pending[..whole].chunks(size).map(<[u8]>::to_vec).collect();
        self.pending.drain(..whole);
        out
    }

    /// What is left, cut to whole samples.
    pub fn flush(&mut self) -> Option<Vec<u8>> {
        let mut rest = std::mem::take(&mut self.pending);
        rest.truncate(rest.len() / 2 * 2);
        (!rest.is_empty()).then_some(rest)
    }
}

/// After the talk keys are let go: how much audio went to the brain, and
/// for how long the keys were held. The two match when the microphone runs
/// at [`MIC_RATE`].
pub fn recorded_line(bytes: usize, held: std::time::Duration) -> String {
    let seconds = bytes as f64 / (MIC_RATE as f64 * 2.0);
    format!("Recorded {seconds:.1} s of audio (held {:.1} s).", held.as_secs_f64())
}

/// A microphone failure in words the user can act on. `code` is the HRESULT.
pub fn mic_error(code: i32, message: &str) -> String {
    const E_ACCESSDENIED: i32 = 0x8007_0005_u32 as i32;
    const E_NOTFOUND: i32 = 0x8007_0490_u32 as i32;
    const AUDCLNT_E_DEVICE_INVALIDATED: i32 = 0x8889_0004_u32 as i32;
    const AUDCLNT_E_DEVICE_IN_USE: i32 = 0x8889_000A_u32 as i32;
    match code {
        E_ACCESSDENIED => "Windows blocked the microphone. Turn on Settings > Privacy & security > Microphone > \
            \"Let desktop apps access your microphone\" (from the Microsoft Store: the switch next to Glider Voice), \
            then try again."
            .into(),
        E_NOTFOUND => "No microphone found. Plug one in or pick one in Settings > System > Sound > Input.".into(),
        AUDCLNT_E_DEVICE_INVALIDATED => "The microphone was unplugged or switched off.".into(),
        AUDCLNT_E_DEVICE_IN_USE => "Another app is using the microphone exclusively. Close it and try again.".into(),
        _ => format!("microphone error 0x{:08X}: {}", code as u32, message.trim()),
    }
}

/// Seconds the tray's prompt waits: the brain's countdown, at most
/// [`CONFIRM_MAX_S`], at least 1.
pub fn confirm_seconds(countdown_s: f64) -> u64 {
    if !countdown_s.is_finite() {
        return CONFIRM_MAX_S;
    }
    (countdown_s.floor() as i64).clamp(1, CONFIRM_MAX_S as i64) as u64
}

/// The prompt line: what Glider wants to do, and when it gives up.
pub fn confirm_label(summary: &str, seconds_left: u64) -> String {
    let what: String = summary.trim().chars().take(160).collect();
    format!("Allow this step? Declining in {seconds_left} s.\n{what}")
}

/// The consent question for a dialog: the core's words without the terminal's
/// "Press Enter ..." ending, which a Yes / No box replaces.
pub fn consent_question(question: &str) -> String {
    let body = match question.find(" Press Enter") {
        Some(i) => &question[..i],
        None => question.trim_end(),
    };
    format!("{body}\n\nAccept? Glider asks again only if the recipients change.")
}

/// What Stop feeds the session: Esc twice from the user (tag 0,
/// not the agent's own tag), the same stop the keyboard hooks report.
pub fn stop_events(t: f64) -> Vec<UserEvent> {
    let esc = UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    };
    vec![esc, esc]
}

/// The Python the tray starts its brain with: the MSI's bundled brain
/// (`brain::bundled_python`), else, for a source build, the Python named in
/// `GLIDER_PYTHON` (a venv with the brain installed). None: the tray
/// starts no brain and uses one that already listens, unverified.
pub fn brain_python(bundled: Option<PathBuf>, from_env: Option<OsString>) -> Option<PathBuf> {
    bundled.or_else(|| from_env.filter(|p| !p.is_empty()).map(PathBuf::from))
}

/// The variable a source build names its brain's Python in.
pub const PYTHON_ENV: &str = "GLIDER_PYTHON";

/// Logged when the tray uses a brain it did not start.
pub const UNVERIFIED_BRAIN: &str = "Using the Glider brain already running at this address. \
    The tray did not start it, so it cannot prove it is yours: Drive is refused unless that brain's \
    config allows it (drive_allowed), and a brain another Glider started (one left from an earlier \
    tray, say) refuses this tray altogether. Stop that brain and ask again to let the tray start its own.";

/// Logged when there is no brain Python to start.
pub const NO_BRAIN_PYTHON: &str = "No brain to start here: no bundled brain next to the tray, and \
    GLIDER_PYTHON is not set. Using whatever brain listens, unverified.";

/// A run error that says the brain stopped answering while still running:
/// it took nothing for a while, or (unless `fresh`: the brain was started
/// for this run and may still be loading) a session's handshake timed out.
/// Other handshake failures mean the brain answered.
pub fn brain_is_stuck(error: &str, fresh: bool) -> bool {
    error.starts_with(glider_client_core::transport::STOPPED_READING)
        || (!fresh && error.starts_with("handshake failed") && error.contains("timed out"))
}

/// A run's line saying a stop could not reach the brain because it stopped
/// reading (the session's log, prefixed "log: ").
pub fn brain_not_told(line: &str) -> bool {
    line.strip_prefix("log: ")
        .and_then(|l| l.strip_prefix(glider_client_core::session::BRAIN_NOT_TOLD))
        .is_some_and(|e| e.starts_with(glider_client_core::transport::STOPPED_READING))
}

/// Logged after the tray stopped a brain that stopped answering.
pub const STUCK_BRAIN_STOPPED: &str =
    "The tray stopped its brain, which had stopped answering. The next request starts a new one.";

/// The last line of a run in the log.
pub fn outcome_line(result: &Result<(), String>, user_stopped: bool) -> String {
    match result {
        // The runner ends a run the user stopped (Esc twice, a spoken
        // "stop") without an error; it is still not done.
        Ok(()) if user_stopped => "Stopped by you.".into(),
        Ok(()) => "Done.".into(),
        Err(e) if e.starts_with("cannot reach the brain") => format!(
            "No brain answered at {DEFAULT_BRAIN_URL} ({e}). Start one with `glider serve`, \
             or set {PYTHON_ENV} to a Python with the brain installed so the tray starts its own, then ask again."
        ),
        // Nothing ran: say what to do, not that something stopped.
        Err(e) if e == NEEDED => e.clone(),
        Err(e) => format!("Stopped: {e}"),
    }
}

/// A run's line saying the user stopped it (the runner's wording).
pub fn is_user_stop(line: &str) -> bool {
    line.starts_with("stopped: ") || line == "heard: stop"
}

/// The Ask window's log: the newest lines, Windows line endings, capped so
/// the edit control never grows without end.
#[derive(Debug, Default)]
pub struct Log {
    lines: Vec<String>,
}

impl Log {
    pub const MAX_LINES: usize = 500;

    pub fn push(&mut self, line: &str) {
        // One entry per physical line, so the cap counts what is shown.
        for part in line.split(['\r', '\n']).filter(|p| !p.is_empty()) {
            self.lines.push(part.to_string());
        }
        let over = self.lines.len().saturating_sub(Self::MAX_LINES);
        self.lines.drain(..over);
    }

    pub fn text(&self) -> String {
        self.lines.join("\r\n")
    }

    pub fn len(&self) -> usize {
        self.lines.len()
    }

    pub fn is_empty(&self) -> bool {
        self.lines.is_empty()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use glider_client_core::safety::{Decision, InputArbiter};

    #[test]
    fn a_request_becomes_the_runners_arguments() {
        let a = request_args("  open notepad ", Some("notepad"), true).unwrap();
        assert_eq!(a.text.as_deref(), Some("open notepad"));
        assert_eq!(a.mode, Mode::Drive);
        assert_eq!(a.brain, DEFAULT_BRAIN_URL);
        assert_eq!(a.seconds, TASK_SECONDS);
        assert!(!a.fake, "the tray uses the real backends");
        assert_eq!(a.private.as_deref(), Some("notepad"));
        assert!(!a.yes, "the tray asks its own consent, never --yes");
    }

    #[test]
    fn private_mode_takes_the_executable_name() {
        let a = request_args("hi", Some(" notepad.exe "), true).unwrap();
        assert_eq!(a.private.as_deref(), Some("notepad"));
        let blank = request_args("hi", Some("  "), true).unwrap();
        assert_eq!(blank.private, None);
    }

    #[test]
    fn blank_requests_are_refused_and_drive_needs_consent() {
        assert!(request_args("   ", None, true).is_err());
        for app in [None, Some("notepad")] {
            assert!(request_args("go", app, false).is_err());
            assert!(voice_args(app, false).is_err());
            assert!(live_args(app, false).is_err());
            for a in [
                request_args("go", app, true),
                voice_args(app, true),
                live_args(app, true),
            ] {
                let a = a.unwrap();
                assert_eq!(
                    (a.mode, a.drive_consent, a.private.as_deref()),
                    (Mode::Drive, true, app)
                );
                assert!(!a.yes);
            }
        }
        // The command line still never drives.
        assert!(runner::parse_args(&["--mode".into(), "drive".into()]).is_err());
    }

    #[test]
    fn the_drive_question_says_when_nothing_more_will_be_asked() {
        assert_eq!(drive_consent_text(Some("smooth")), DRIVE_CONSENT_TEXT);
        assert_eq!(drive_consent_text(None), DRIVE_CONSENT_TEXT);
        let never = drive_consent_text(Some("never_ask"));
        assert!(never.contains("delete or pay without asking you first"));
        assert!(never.ends_with("Allow this until Glider quits?"), "{never}");
    }

    #[test]
    fn the_consent_question_drops_the_terminal_instructions() {
        let q = consent_question(
            "Glider sends your screen ... to gemini. No screen is sent before you accept. \
             Press Enter to accept, or type n and Enter to stop: ",
        );
        assert!(q.starts_with("Glider sends your screen ... to gemini. No screen is sent before you accept."));
        assert!(!q.contains("Press Enter") && q.contains("Accept?"));
    }

    #[test]
    fn stop_is_esc_twice_from_the_user() {
        let mut arbiter = InputArbiter::new();
        let decisions: Vec<_> = stop_events(10.0)
            .into_iter()
            .map(|e| arbiter.observe(e, true))
            .collect();
        assert_eq!(decisions.last(), Some(&Decision::KillAll));
    }

    #[test]
    fn the_bundled_brain_comes_first_then_glider_python() {
        let bundled = PathBuf::from(r"C:\Glider\brain\python\python.exe");
        let venv = OsString::from(r"C:\ft\venv\Scripts\python.exe");
        assert_eq!(brain_python(Some(bundled.clone()), Some(venv.clone())), Some(bundled));
        assert_eq!(brain_python(None, Some(venv.clone())), Some(PathBuf::from(venv)));
        assert_eq!(brain_python(None, Some(OsString::new())), None, "blank is unset");
        assert_eq!(brain_python(None, None), None);
    }

    #[test]
    fn voice_args_carry_drive_and_private_app_but_no_text() {
        let a = voice_args(Some("notepad.exe"), true).unwrap();
        assert_eq!(
            (a.mode, a.text.as_deref(), a.private.as_deref()),
            (Mode::Drive, None, Some("notepad"))
        );
        assert_eq!(a.seconds, TASK_SECONDS);
    }

    #[test]
    fn live_args_are_a_voice_run_that_stays_on() {
        let a = live_args(Some("notepad.exe"), true).unwrap();
        assert!(a.live && a.text.is_none());
        assert_eq!((a.private.as_deref(), a.seconds), (Some("notepad"), LIVE_SECONDS));
        assert!(LIVE_CONSENT_TEXT.contains("Gemini Live") && LIVE_CONSENT_TEXT.contains("Esc twice"));
    }

    #[test]
    fn fast_voice_preserves_every_sample_in_20_ms_chunks_and_a_final_tail() {
        let pcm: Vec<_> = (0..=255).cycle().take(4962).collect();
        let mut c = Chunker::new(true);
        let mut packets: Vec<_> = pcm.chunks(389).flat_map(|part| c.push(part)).collect();
        assert_eq!(packets.len(), 5);
        assert!(packets.iter().all(|p| p.len() == 960));
        packets.push(c.flush().unwrap());
        assert_eq!(packets.concat(), pcm);
        assert_eq!(c.flush(), None);
    }

    #[test]
    fn fast_voice_preference_is_opt_in_and_reversible() {
        let home = std::env::temp_dir().join(format!("glider-fast-voice-{}", std::process::id()));
        std::fs::create_dir(&home).unwrap();
        assert!(!fast_voice_file(&home).exists());
        set_fast_voice(&home, true).unwrap();
        assert!(fast_voice_file(&home).is_file());
        set_fast_voice(&home, false).unwrap();
        assert!(!fast_voice_file(&home).exists());
        std::fs::remove_dir(home.join(".glider")).unwrap();
        std::fs::remove_dir(home).unwrap();
    }

    #[test]
    fn audio_goes_out_in_40_ms_chunks_and_the_tail_on_release() {
        assert_eq!(CHUNK_BYTES, 1920);
        let mut c = Chunker::default();
        assert!(c.push(&[1; 1000]).is_empty());
        let out = c.push(&[2; 3000]);
        assert_eq!(out.len(), 2);
        assert!(out.iter().all(|ch| ch.len() == CHUNK_BYTES));
        assert_eq!(out[0][..1000], [1; 1000]);
        assert_eq!(c.flush().map(|t| t.len()), Some(4000 - 2 * CHUNK_BYTES));
        assert_eq!(c.flush(), None);
        c.push(&[5; 3]);
        assert_eq!(c.flush(), Some(vec![5, 5]), "whole samples only");
    }

    #[test]
    fn the_recorded_line_compares_audio_with_hold_time() {
        assert_eq!(
            recorded_line(48_000 * 2, std::time::Duration::from_millis(2_040)),
            "Recorded 2.0 s of audio (held 2.0 s)."
        );
    }

    #[test]
    fn safety_choices_are_the_runners_and_careful_sends_nothing() {
        let values: Vec<&str> = SAFETY_CHOICES.iter().map(|c| c.1).collect();
        assert_eq!(values, runner::SAFETY_CHECKS);
        // Careful sends nothing.
        assert_eq!(safety_check(0).as_deref(), Some("smooth"));
        assert_eq!(safety_check(1), None);
        assert_eq!(safety_check(2).as_deref(), Some("quick_typing"));
        assert_eq!(safety_check(4).as_deref(), Some("offline"));
        assert_eq!(safety_check(5).as_deref(), Some("never_ask"));
        assert_eq!(safety_check(9), None);
        for (label, _, said) in SAFETY_CHOICES {
            assert!(label.len() <= 64, "{label} fits the box");
            assert!(said.starts_with("Safety check: "));
        }
    }

    #[test]
    fn confirmations_wait_at_most_ten_seconds_and_say_what_they_allow() {
        assert_eq!(confirm_seconds(60.0), CONFIRM_MAX_S);
        assert_eq!(confirm_seconds(3.7), 3);
        assert_eq!(confirm_seconds(0.0), 1);
        assert_eq!(confirm_seconds(f64::NAN), CONFIRM_MAX_S);
        assert_eq!(
            confirm_label(" press return (send) ", 7),
            "Allow this step? Declining in 7 s.\npress return (send)"
        );
        assert!(confirm_label(&"x".repeat(500), 1).len() < 200);
    }

    #[test]
    fn microphone_errors_say_what_to_do() {
        assert!(mic_error(0x8007_0005_u32 as i32, "Access is denied.").contains("Let desktop apps access"));
        assert!(mic_error(0x8007_0490_u32 as i32, "").contains("No microphone"));
        assert_eq!(
            mic_error(0x8000_4005_u32 as i32, " boom "),
            "microphone error 0x80004005: boom"
        );
    }

    #[test]
    fn outcomes_say_what_to_do_next() {
        assert_eq!(outcome_line(&Ok(()), false), "Done.");
        assert_eq!(outcome_line(&Ok(()), true), "Stopped by you.");
        assert!(is_user_stop("stopped: Esc pressed twice") && is_user_stop("heard: stop"));
        assert!(!is_user_stop("heard: stop the music") && !is_user_stop("Stopped: task stopped"));
        assert!(
            outcome_line(&Err("cannot reach the brain: connection refused".into()), false).contains("glider serve")
        );
        assert_eq!(
            outcome_line(&Err("task stopped".into()), false),
            "Stopped: task stopped"
        );
    }

    #[test]
    fn a_brain_that_stopped_answering_is_recognised() {
        use glider_client_core::session::BRAIN_NOT_TOLD;
        use glider_client_core::transport::STOPPED_READING;
        let stopped_reading =
            format!("{STOPPED_READING} (it took nothing for 10.0 s; it may be hung), so this run ends");
        assert!(brain_is_stuck(&stopped_reading, true) && brain_is_stuck(&stopped_reading, false));
        let timed_out = "handshake failed: IO error: timed out";
        assert!(brain_is_stuck(timed_out, false));
        assert!(
            !brain_is_stuck(timed_out, true),
            "a brain still loading gets another chance"
        );
        assert!(
            !brain_is_stuck("handshake failed: HTTP error: 403", false),
            "it answered"
        );
        assert!(!brain_is_stuck("task stopped", false) && !brain_is_stuck("cannot reach the brain: refused", false));
        assert!(brain_not_told(&format!("log: {BRAIN_NOT_TOLD}{stopped_reading}")));
        assert!(!brain_not_told(&format!("log: {BRAIN_NOT_TOLD}peer gone")));
        assert!(!brain_not_told(&stopped_reading));
    }

    #[test]
    fn the_log_keeps_the_newest_lines() {
        let mut log = Log::default();
        assert!(log.is_empty());
        log.push("a\nb");
        assert_eq!(log.text(), "a\r\nb");
        for i in 0..Log::MAX_LINES + 10 {
            log.push(&format!("line {i}"));
        }
        assert_eq!(log.len(), Log::MAX_LINES);
        assert!(log.text().ends_with(&format!("line {}", Log::MAX_LINES + 9)));
        assert!(!log.text().contains("\r\nb\r\n"));
    }
}
