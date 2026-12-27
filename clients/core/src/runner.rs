//! The command line both client binaries share.
//!
//! ```text
//! glider-windows --fake [--brain ws://127.0.0.1:8765/v1/session] [--text "..."]
//!                  [--mode dry-run|background|drive] [--private NAME] [--seconds N]
//!                  [--live]
//! ```
//!
//! Dry-run is the default. `--fake` uses the fake backends (fixture frame,
//! scripted accessibility tree, input recorder): nothing on this machine is
//! captured or touched. Without `--fake` the OS backends are used once they
//! exist. A headless client denies every confirmation.

use std::time::{Duration, Instant};

use crate::backend::Backends;
use crate::consent;
use crate::disclosure;
use crate::fakes;
use crate::owner;
use crate::privacy::{CaptureScope, TargetBinding, private_display};
use crate::protocol::{BrainEvent, DEFAULT_BRAIN_URL, Mode};
use crate::session::{ANOTHER_GLIDER, Client, ClientConfig, Confirmer, PointerSink, UserMonitor};
use crate::transport::{Transport, WsTransport};

#[derive(Debug, Clone, PartialEq)]
pub struct Args {
    pub brain: String,
    pub text: Option<String>,
    pub mode: Mode,
    pub private: Option<String>,
    pub fake: bool,
    pub seconds: u64,
    /// Accept the recipients the run names without being asked (real runs
    /// ask in the terminal before the first frame).
    pub yes: bool,
    /// The user agreed to Drive in the app's own consent dialog (the tray).
    /// No command-line flag sets it: the headless client never drives.
    pub drive_consent: bool,
    /// Live mode: the brain's realtime model watches the screen (and, from
    /// the tray, hears the microphone) for `seconds`, or until it is turned
    /// off. The command line sends no audio, as on macOS.
    pub live: bool,
    /// `safety_check` in session.create (SAFETY_CHECKS). None: careful.
    pub safety_check: Option<String>,
    /// `keep_numbers` in session.create: numbers stay on every control
    /// while Live runs (a tray setting).
    pub keep_numbers: bool,
    /// `--live-audio FILE`: a WAV file plays as the microphone in a Live
    /// run (a client that has a file microphone; Windows does), for tests.
    pub live_audio: Option<String>,
}

/// How the brain's safety check may run (session.create `safety_check`):
/// careful checks with the configured model, quick_typing gives one plain
/// typed line in the Private app the offline check, fast_model uses
/// OpenAI's decision model, offline uses the offline check for everything.
/// A brain this launch did not start keeps careful whatever is asked.
pub const SAFETY_CHECKS: [&str; 6] = [
    "smooth",
    "careful",
    "quick_typing",
    "fast_model",
    "offline",
    "never_ask",
];

pub fn parse_args(args: &[String]) -> Result<Args, String> {
    let mut a = Args {
        brain: DEFAULT_BRAIN_URL.into(),
        text: None,
        mode: Mode::DryRun,
        private: None,
        fake: false,
        seconds: 30,
        yes: false,
        drive_consent: false,
        live: false,
        safety_check: None,
        keep_numbers: false,
        live_audio: None,
    };
    let mut it = args.iter();
    while let Some(flag) = it.next() {
        let mut value = || it.next().cloned().ok_or(format!("{flag} needs a value"));
        match flag.as_str() {
            "--brain" => a.brain = value()?,
            "--text" => a.text = Some(value()?),
            "--mode" => a.mode = Mode::parse(&value()?).ok_or("mode is dry-run, background, guide or drive")?,
            "--private" => a.private = Some(value()?),
            "--seconds" => a.seconds = value()?.parse().map_err(|_| "seconds must be a number")?,
            "--fake" => a.fake = true,
            "--yes" => a.yes = true,
            "--live" => a.live = true,
            "--live-audio" => a.live_audio = Some(value()?),
            "--safety-check" => {
                let v = value()?;
                if !SAFETY_CHECKS.contains(&v.as_str()) {
                    return Err(format!("safety check is one of {}", SAFETY_CHECKS.join(", ")));
                }
                a.safety_check = Some(v);
            }
            "--help" | "-h" => return Err(USAGE.into()),
            other => return Err(format!("unknown argument {other}\n{USAGE}")),
        }
    }
    // The command line never drives: only an app with a consent dialog sets
    // Args::drive_consent (the Windows tray does). The drive fixes from the
    // #55 review have run on a real Windows desktop (the tray): Esc twice,
    // takeover while typing, held keys released, points refused outside the
    // Private target, a SendInput cut short by a UAC secure desktop, and
    // input refused before it goes to an app run as administrator (UIPI
    // drops it while SendInput reports it sent). TODO(drive): release on
    // exit is tested only with fakes (any user action to quit is a takeover
    // first).
    if a.mode == Mode::Drive {
        return Err("drive mode needs the app's consent flow, which this headless client does not have".into());
    }
    // Background acts only on a bound app, and only --private binds one: a full
    // screen session would answer every acting line with no_target_app (#1155).
    if a.mode == Mode::Background && a.private.is_none() {
        return Err("background mode acts on one app: add --private APP, for example --private notepad".into());
    }
    if a.text.as_ref().is_some_and(|text| text.trim().is_empty()) {
        return Err("--text needs a non-empty request".into());
    }
    if a.live_audio.is_some() && !a.live {
        return Err("--live-audio plays a file to Live: add --live".into());
    }
    if a.live && a.text.is_some() {
        return Err("--live takes no --text: say it to Live in the app".into());
    }
    Ok(a)
}

pub const USAGE: &str = "usage: --fake [--brain URL] [--text TEXT] [--mode dry-run|background|guide] [--private NAME] [--seconds N] [--yes] [--live [--live-audio FILE.wav]] [--safety-check careful|quick_typing|fast_model|offline]";

/// The fake app instance `--private` binds to in fake runs.
pub const FAKE_TARGET: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const TASK_TIMEOUT: &str = "timed out before the task ended";
/// Brain errors that refuse the request itself: the model has no key, or a
/// scripted demo model was asked to act outside dry-run.
const REFUSED_REQUEST: [&str; 2] = ["missing_key", "dry_run_only"];
/// What a run without `--text` prints: it captured nothing.
pub const NO_SCREEN_SENT: &str = "connected, no screen sent (no --text: connection check only)";
/// Printed for a brain this launch did not start: it holds no token we
/// gave it, so it cannot prove what it is.
pub const NOT_VERIFIED: &str = "brain not verified: this launch did not start the brain";

/// What the run says about the safety check: the one the brain uses, and
/// why it is not the one asked for. None when careful was neither asked for
/// nor changed (the usual run says nothing new).
pub fn safety_check_line(asked: Option<&str>, used: Option<&str>) -> Option<String> {
    let asked = asked.unwrap_or("careful");
    let used = used.unwrap_or("careful");
    if asked == used {
        return (used != "careful").then(|| format!("safety check: {}", safety_check_name(used)));
    }
    let why = match asked {
        "fast_model" => "the brain has no OpenAI key (OPENAI_API_KEY) or keeps the check on this computer",
        _ if used == "careful" => "only the app that started the brain can choose it, or the brain is older",
        _ => "the brain chose another",
    };
    Some(format!(
        "safety check: {} ({} was asked for, but {why})",
        safety_check_name(used),
        safety_check_name(asked)
    ))
}

/// The tray's name for a safety check choice.
pub fn safety_check_name(choice: &str) -> &str {
    match choice {
        "careful" => "careful",
        "quick_typing" => "quick typing",
        "fast_model" => "fast model",
        "offline" => "offline",
        other => other,
    }
}

/// The binaries' exit code for a run: 0 when the task finished (or there was
/// no task, only a connection check), 3 when another Glider's brain refused
/// the run, 1 with the reason on stderr otherwise.
/// Lines already went to stdout, so a failed task still shows its results.
pub fn exit_code(result: Result<(), String>) -> i32 {
    match result {
        Ok(()) => 0,
        Err(e) => {
            eprintln!("error: {e}");
            if e.starts_with(ANOTHER_GLIDER) {
                ANOTHER_GLIDER_EXIT
            } else {
                1
            }
        }
    }
}

/// The exit code when another Glider's brain refused this run: the Start
/// menu entry tells the user to close that Glider instead of starting a
/// second brain that cannot get the port.
pub const ANOTHER_GLIDER_EXIT: i32 = 3;

pub fn main(client_name: &str, real: fn() -> Result<Backends, String>) -> i32 {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let a = match parse_args(&args) {
        Ok(a) => a,
        Err(e) => {
            eprintln!("{e}");
            return 2;
        }
    };
    let backends = if a.fake {
        fakes::backends(a.private.as_ref().map(|_| FAKE_TARGET)).0
    } else {
        match real() {
            Ok(b) => b,
            Err(e) => {
                eprintln!("{e}");
                return 2;
            }
        }
    };
    let mut hooks = RunHooks::fake();
    if !a.fake {
        hooks.consent = Some(consent::Gate::terminal(a.yes));
    }
    exit_code(run_with_output(client_name, &a, backends, hooks, |line| {
        println!("{line}")
    }))
}

/// What an OS binary adds to [`run`]: the real Private-mode target and the
/// user-input monitor (low-level hooks on Windows).
pub struct RunHooks {
    /// The app instance `--private NAME` binds to.
    pub target: TargetBinding,
    /// User input from the OS monitor. The session owns it and polls it
    /// between brain messages and before every command (Esc twice stops
    /// everything, other input takes over).
    pub user_events: UserMonitor,
    /// The consent step before the first frame. None only for `--fake`
    /// runs, which send the fixture frame, never this computer's screen.
    pub consent: Option<consent::Gate>,
    /// The owner token of the brain this run started itself (Windows starts
    /// the bundled brain). None: the token a launcher put in the environment
    /// for this brain URL, if any (`owner::from_env`).
    pub owner_token: Option<String>,
    /// Asks the user about confirmations (the tray's Allow / No). None: a
    /// client without UI, which denies them.
    pub confirm: Option<Confirmer>,
    /// The app's on-screen pointer (the Windows tray). None: no pointer.
    pub pointer: Option<PointerSink>,
}

impl RunHooks {
    /// The hooks of a `--fake` run: the fake target, no user input, no
    /// consent step.
    pub fn fake() -> Self {
        RunHooks {
            target: FAKE_TARGET,
            user_events: Box::new(Vec::new),
            consent: None,
            owner_token: None,
            confirm: None,
            pointer: None,
        }
    }
}

/// Connect, send one request, answer the brain until the task ends or time is up.
/// A timeout or a task the brain stopped is an error; its lines are dropped
/// (the binaries use [`run_with_output`], which prints them first).
pub fn run(client_name: &str, a: &Args, backends: Backends) -> Result<Vec<String>, String> {
    run_with(client_name, a, backends, RunHooks::fake())
}

/// [`run`] with a real target and a user-input monitor.
pub fn run_with(client_name: &str, a: &Args, backends: Backends, hooks: RunHooks) -> Result<Vec<String>, String> {
    let mut lines = Vec::new();
    run_with_output(client_name, a, backends, hooks, |line| lines.push(line))?;
    Ok(lines)
}

/// [`run_with`] that hands each line to `output` as it comes, so command
/// results and replies stay visible even when the task fails.
pub fn run_with_output(
    client_name: &str,
    a: &Args,
    backends: Backends,
    hooks: RunHooks,
    output: impl FnMut(String),
) -> Result<(), String> {
    run_request(client_name, a, backends, hooks, None::<fn() -> MicRead>, output)
}

/// What the microphone has for a push-to-talk run.
#[derive(Debug, Clone, PartialEq)]
pub enum MicRead {
    /// PCM16 little endian, 24 kHz mono, 20-40 ms.
    Chunk(Vec<u8>),
    /// Nothing new yet; the talk keys are still held.
    Waiting,
    /// The talk keys were let go and every chunk was handed over.
    Released,
    /// The microphone failed; nothing more comes.
    Failed(String),
}

/// A push-to-talk run: connect, stream the microphone while the talk keys
/// are held, then let the brain transcribe it and run the task as for typed
/// text. `a.text` is ignored. An `error` from the brain before any task
/// (no speech heard, no speech-to-text key, still transcribing) ends the run
/// with its message, instead of waiting out `a.seconds`.
pub fn run_voice_with_output(
    client_name: &str,
    a: &Args,
    backends: Backends,
    hooks: RunHooks,
    mic: impl FnMut() -> MicRead,
    output: impl FnMut(String),
) -> Result<(), String> {
    run_request(client_name, a, backends, hooks, Some(mic), output)
}

/// A Live run (`a.live`): the brain's realtime model watches the screen and
/// hears `mic` until it is let go ([`MicRead::Released`]: Live switched off),
/// Esc twice, the brain ends Live, or `a.seconds` pass. Audio goes out only
/// once the brain says Live is on.
pub fn run_live_with_output(
    client_name: &str,
    a: &Args,
    backends: Backends,
    hooks: RunHooks,
    mic: impl FnMut() -> MicRead,
    output: impl FnMut(String),
) -> Result<(), String> {
    if !a.live {
        return Err("not a Live run".into());
    }
    run_request(client_name, a, backends, hooks, Some(mic), output)
}

/// One run: the typed `a.text`, or with `mic`, what the user says.
fn run_request(
    client_name: &str,
    a: &Args,
    backends: Backends,
    mut hooks: RunHooks,
    mic: Option<impl FnMut() -> MicRead>,
    mut output: impl FnMut(String),
) -> Result<(), String> {
    // Don't submit a task the client would abandon at once.
    if (a.text.is_some() || mic.is_some() || a.live) && a.seconds == 0 {
        return Err(TASK_TIMEOUT.into());
    }
    if a.mode == Mode::Drive && !a.drive_consent {
        return Err("drive mode needs the user's consent in the app".into());
    }
    let mut cfg = ClientConfig::new(client_name);
    cfg.drive_consent = a.mode == Mode::Drive && a.drive_consent;
    // A brain this launch started proves its token before anything is sent
    // (Session::start fails otherwise); any other brain is named unverified.
    cfg.owner_token = hooks.owner_token.clone().or_else(|| owner::from_env(&a.brain));
    let verified = cfg.owner_token.is_some();
    cfg.mode = a.mode;
    cfg.safety_check = a.safety_check.clone();
    cfg.keep_numbers = a.keep_numbers;
    if let Some(name) = &a.private {
        // Select once. Capture still checks the bound instance on every frame.
        let display = if cfg.platform.as_deref() == Some("windows") {
            match backends.capture.displays().as_slice() {
                [] => return Err("no display".into()),
                [only] => only.id,
                displays => private_display(hooks.target, displays, &backends.capture.windows())
                    .ok_or_else(|| format!("no visible window of {name:?} on any display"))?,
            }
        } else {
            1
        };
        cfg.scope = CaptureScope::Private {
            display,
            binding: hooks.target,
            name: name.clone(),
        };
    }
    let t = WsTransport::connect(&a.brain, Duration::from_secs(5))?;
    let mut c = Client::new(cfg, t, backends);
    c.set_user_monitor(hooks.user_events);
    if let Some(ask) = hooks.confirm.take() {
        c.set_confirmer(ask);
    }
    if let Some(pointer) = hooks.pointer.take() {
        c.set_pointer(pointer);
    }
    let created = c.start(Duration::from_secs(5))?;
    output(format!("session {} with {}", created.session, created.brain));
    if verified {
        output("brain verified: it is the brain this launch started".into());
    } else {
        output(format!("{NOT_VERIFIED} at {}", a.brain));
    }
    output(disclosure::line(&created, &disclosure::env_base_url));
    if let Some(line) = safety_check_line(a.safety_check.as_deref(), created.safety_check.as_deref()) {
        output(line);
    }
    // No request, no frame: a bare launch (the Linux menu entry, the Windows
    // Start menu check) only checks the connection and sends no frame. The
    // binaries give such a run the fake backends, so no screen backend (on
    // Wayland, the screen-share dialog) is even opened.
    if mic.is_none() && a.text.is_none() && !a.live {
        output(NO_SCREEN_SENT.into());
        return Ok(());
    }
    // Real runs: the user accepts the recipients before the first frame.
    if let Some(gate) = &mut hooks.consent {
        // A brain on another machine receives the screen itself.
        let mut recipients = disclosure::recipients(&created, &disclosure::env_base_url);
        recipients.extend(disclosure::brain_recipient(&a.brain));
        gate.check(&recipients, &mut output)?;
    }
    let sent = c.capture_once()?;
    for line in log_lines("capture", c.log.drain(..)) {
        output(line);
    }
    if !sent {
        // A refused first capture (Private-mode plan or guard) used to leave
        // no trace: the run exited 0 with nothing on screen (#793).
        output("first capture sent no frame".into());
    }
    let outcome = if a.live {
        live_loop(&mut c, Duration::from_secs(a.seconds), mic, &mut output)
    } else {
        match (mic, &a.text) {
            (Some(mic), _) => stream_audio(&mut c, mic).and_then(|ended| {
                if !ended {
                    return Ok(()); // Esc twice while talking: nothing was sent to transcribe
                }
                let start = Instant::now();
                wait_for_task_with(
                    &mut c,
                    Duration::from_secs(a.seconds),
                    || start.elapsed(),
                    true,
                    &mut output,
                )
            }),
            (None, Some(text)) => c.send_text(text).and_then(|()| {
                let start = Instant::now();
                wait_for_task(&mut c, Duration::from_secs(a.seconds), || start.elapsed())
            }),
            (None, None) => Ok(()),
        }
    };
    // Exit: let go of anything the agent still holds (the Drop does it too,
    // for error paths; this one reports what was released).
    let released = c.release_input();
    for r in &c.results {
        output(format!(
            "{} ok={} {}",
            r.cmd_id,
            r.ok,
            r.error.as_deref().unwrap_or_default()
        ));
    }
    for s in &c.said {
        output(format!("say: {s}"));
    }
    if c.stopped() {
        output("stopped: Esc pressed twice".into());
    }
    if !released.is_empty() {
        output(format!("released: {}", released.join(", ")));
    }
    // Windows Background input refusals, one hint per command (public #900).
    for hint in c.refusal_hints() {
        output(hint);
    }
    // The rest of the session log: capture refusals, brain errors,
    // confirmations and release failures (public #907, #806).
    for line in log_lines("log", c.log.drain(..)) {
        output(line);
    }
    outcome
}

/// Session log lines for the terminal, each with `prefix`. A run whose
/// target stays hidden logs the same refusal on every capture, so repeats
/// in a row print once with a count.
pub fn log_lines(prefix: &str, log: impl IntoIterator<Item = String>) -> Vec<String> {
    let mut runs: Vec<(String, usize)> = Vec::new();
    for line in log {
        match runs.last_mut() {
            Some((last, n)) if *last == line => *n += 1,
            _ => runs.push((line, 1)),
        }
    }
    runs.into_iter()
        .map(|(line, n)| match n {
            1 => format!("{prefix}: {line}"),
            n => format!("{prefix}: {line} (x{n})"),
        })
        .collect()
}

/// Hand the microphone's chunks to the brain until the talk keys are let
/// go, then end the utterance. Ok(false) when the user pressed Esc twice
/// first: the brain gets no `input.audio.end` and transcribes nothing.
fn stream_audio<T: Transport>(c: &mut Client<T>, mut mic: impl FnMut() -> MicRead) -> Result<bool, String> {
    loop {
        c.poll_user()?;
        if c.stopped() {
            return Ok(false);
        }
        match mic() {
            MicRead::Chunk(pcm) => c.send_audio(&pcm)?,
            // Keep reading the brain while the user talks.
            MicRead::Waiting => {
                c.pump(Duration::from_millis(10))?;
            }
            MicRead::Released => {
                c.end_audio()?;
                return Ok(true);
            }
            MicRead::Failed(e) => return Err(format!("microphone: {e}")),
        }
    }
}

/// How long the brain may take to say whether Live started (it connects to
/// the Live model first).
const LIVE_START_WAIT: Duration = Duration::from_secs(30);
/// How long a switched-off Live waits for the brain to confirm it is off.
const LIVE_STOP_WAIT: Duration = Duration::from_secs(3);
/// Command results kept in a long Live run: the last one still names the
/// command a focus report follows (`after_cmd`).
const LIVE_KEEP_RESULTS: usize = 16;
/// Microphone reads per pass: 50 chunks of 40 ms is two seconds of audio,
/// far more than one pass takes.
const LIVE_MIC_READS: usize = 50;
pub const LIVE_ON: &str = "Live is on: it hears you and watches the screen until you turn it off.";
pub const LIVE_OFF: &str = "Live is off.";
pub const LIVE_NO_START: &str = "Live did not start in time";

/// Frames per second for Live: what the brain's model takes, between one
/// every two seconds and two a second (the brain drops unchanged frames).
fn live_frame_every(fps: Option<f64>) -> Duration {
    let fps = fps.filter(|f| f.is_finite() && *f > 0.0).unwrap_or(1.0).clamp(0.5, 2.0);
    Duration::from_secs_f64(1.0 / fps)
}

/// Prints what Live hears and says, one line per utterance: a user
/// transcript grows word by word, so it is printed when final, or when the
/// model starts answering.
#[derive(Default)]
struct LiveLines {
    heard: Option<String>,
}

impl LiveLines {
    fn take(&mut self, out: &mut impl FnMut(String)) {
        if let Some(h) = self.heard.take().filter(|h| !h.trim().is_empty()) {
            out(format!("you: {}", h.trim()));
        }
    }

    fn event(&mut self, e: &BrainEvent, out: &mut impl FnMut(String)) {
        use crate::protocol::brain::Speaker;
        match e {
            BrainEvent::LiveTranscript(t) if t.role == Speaker::User => {
                self.heard = Some(t.text.clone());
                if t.is_final == Some(true) {
                    self.take(out);
                }
            }
            BrainEvent::LiveTranscript(t) => {
                self.take(out);
                if t.is_final == Some(true) && !t.text.trim().is_empty() {
                    out(format!("Glider: {}", t.text.trim()));
                }
            }
            BrainEvent::LiveActivity(a) if a.who == Speaker::Agent && a.active => self.take(out),
            _ => {}
        }
    }
}

/// The Live run after the first frame: start Live, then stream the
/// microphone (once Live is on) and frames, run the commands the model
/// sends, and print what happens as it happens.
fn live_loop<T: Transport>(
    c: &mut Client<T>,
    budget: Duration,
    mut mic: Option<impl FnMut() -> MicRead>,
    output: &mut impl FnMut(String),
) -> Result<(), String> {
    c.live_start()?;
    let start = Instant::now();
    let mut on = false;
    let mut every = live_frame_every(None);
    let mut last_frame = Instant::now();
    let mut printed = 0usize;
    let mut lines = LiveLines::default();
    let mut ended: Option<Result<(), String>> = None;
    let mut stopping: Option<Instant> = None;
    while ended.is_none() {
        c.poll_user()?;
        if c.stopped() {
            // Esc twice: the brain ends Live with the stop it was sent.
            lines.take(output);
            return Ok(());
        }
        if !on && stopping.is_none() && start.elapsed() >= LIVE_START_WAIT {
            return Err(LIVE_NO_START.into());
        }
        if stopping.is_some_and(|t| t.elapsed() >= LIVE_STOP_WAIT) {
            break;
        }
        if stopping.is_none() && start.elapsed() >= budget {
            output("Live: time is up".into());
            c.live_stop()?;
            stopping = Some(Instant::now());
        }
        // What the microphone has (bounded, so a busy microphone never
        // starves the brain): audio goes to Live only while on.
        if let (Some(read), None) = (mic.as_mut(), stopping) {
            for _ in 0..LIVE_MIC_READS {
                match read() {
                    MicRead::Chunk(pcm) if on => c.send_audio(&pcm)?,
                    MicRead::Chunk(_) => {}
                    MicRead::Waiting => break,
                    MicRead::Released => {
                        c.live_stop()?;
                        stopping = Some(Instant::now());
                        break;
                    }
                    MicRead::Failed(e) => {
                        let _ = c.live_stop();
                        return Err(format!("microphone: {e}"));
                    }
                }
            }
        }
        let event = c.pump(Duration::from_millis(10))?;
        if c.stopped() {
            lines.take(output);
            return Ok(());
        }
        let mut acted = false;
        if let Some(e) = &event {
            lines.event(e, output);
            match e {
                BrainEvent::LiveState(s) if s.on => {
                    on = true;
                    every = live_frame_every(s.fps);
                    output(match &s.provider {
                        Some(p) => format!("{LIVE_ON} ({p})"),
                        None => LIVE_ON.into(),
                    });
                }
                BrainEvent::LiveState(s) => {
                    lines.take(output);
                    output(LIVE_OFF.into());
                    ended = Some(match &s.error {
                        Some(e) if !e.is_empty() => Err(format!("Live: {e}")),
                        _ => Ok(()),
                    });
                }
                BrainEvent::Say(s) => output(format!("say: {}", s.text)),
                // The Allow / No prompt held this thread: what the microphone
                // recorded meanwhile is dropped, not sent to Live in a burst.
                BrainEvent::ConfirmRequest(_) => {
                    if let Some(read) = mic.as_mut() {
                        for _ in 0..LIVE_MIC_READS * 10 {
                            if !matches!(read(), MicRead::Chunk(_)) {
                                break;
                            }
                        }
                    }
                }
                BrainEvent::Commands(_) => acted = true,
                _ => {}
            }
        }
        c.said.clear(); // printed above, as they came
        for line in log_lines("log", c.log.drain(..)) {
            output(line);
        }
        for r in &c.results[printed..] {
            output(format!(
                "{} ok={} {}",
                r.cmd_id,
                r.ok,
                r.error.as_deref().unwrap_or_default()
            ));
        }
        printed = c.results.len();
        if printed > LIVE_KEEP_RESULTS {
            c.results.drain(..printed - 1);
            printed = 1;
        }
        // A frame right after an action: the model checks its result on it.
        // And one when the user has scrolled, for the numbers that stay.
        if c.screen_settled() || acted || last_frame.elapsed() >= every {
            c.capture_once()?;
            last_frame = Instant::now();
        }
    }
    // Printed already; the exit print shows only what is left.
    c.results.drain(..printed);
    ended.unwrap_or(Ok(()))
}

/// Answer the brain until the task ends. `Ok` when it is done or the user
/// pressed Esc twice (their own stop, reported as a line); an error when the
/// brain stopped it or `budget` ran out. Polls take the remaining budget, so a
/// huge `--seconds` never overflows an `Instant`.
fn wait_for_task<T: Transport>(
    c: &mut Client<T>,
    budget: Duration,
    elapsed: impl FnMut() -> Duration,
) -> Result<(), String> {
    wait_for_task_with(c, budget, elapsed, false, &mut |_| {})
}

/// [`wait_for_task`]; with `voice`, the first task's title is what the brain
/// heard (printed as "heard: ..."), and an error or a spoken "stop" before
/// any task ends the run at once.
fn wait_for_task_with<T: Transport>(
    c: &mut Client<T>,
    budget: Duration,
    mut elapsed: impl FnMut() -> Duration,
    voice: bool,
    output: &mut impl FnMut(String),
) -> Result<(), String> {
    let mut last_frame = Duration::ZERO;
    let mut task_seen = false;
    loop {
        let remaining = budget.saturating_sub(elapsed());
        if remaining.is_zero() {
            break;
        }
        c.poll_user()?;
        if c.stopped() {
            return Ok(());
        }
        let event = c.pump(remaining.min(Duration::from_millis(100)))?;
        if c.stopped() {
            return Ok(()); // Esc twice while a batch ran
        }
        match event {
            Some(BrainEvent::Error(e)) if voice && !task_seen => return Err(e.message),
            // A spoken "stop": the brain stops whatever ran and starts nothing.
            Some(BrainEvent::Label(l)) if voice && !task_seen && l.label == "Paused" => {
                output("heard: stop".into());
                return Ok(());
            }
            Some(BrainEvent::TaskUpdated(t)) => {
                if voice && !task_seen {
                    output(format!("heard: {}", t.title));
                }
                task_seen = true;
                match t.state.as_str() {
                    "done" => return Ok(()),
                    "stopped" => return Err("task stopped".into()),
                    _ => {}
                }
            }
            // The brain refused the request before any task existed: no task
            // will ever end, so stop now with its words instead of waiting
            // out --seconds and saying "timed out".
            Some(BrainEvent::Error(e)) if REFUSED_REQUEST.contains(&e.code.as_str()) => return Err(e.message),
            _ => {}
        }
        // A read can cross both the refresh interval and the task timeout.
        let now = elapsed();
        if now >= budget {
            break;
        }
        if now.saturating_sub(last_frame) >= Duration::from_secs(1) {
            c.capture_once()?;
            last_frame = elapsed();
        }
    }
    Err(TASK_TIMEOUT.into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn log_lines_prefix_each_line_and_count_repeats() {
        // public #907: a hidden Private-mode target logs one refusal per
        // capture; the exit print says it once with a count.
        let log = [
            "no frame: NoTargetWindow",
            "no frame: NoTargetWindow",
            "brain error x: y",
            "no frame: NoTargetWindow",
        ];
        assert_eq!(
            log_lines("log", log.map(String::from)),
            [
                "log: no frame: NoTargetWindow (x2)",
                "log: brain error x: y",
                "log: no frame: NoTargetWindow",
            ]
        );
        assert!(log_lines("capture", Vec::new()).is_empty());
    }

    /// A scripted brain for Live: answers session.create, then `live.start`
    /// with `on`, runs `script` (events to send once Live is on), and turns
    /// Live off when the client sends `live.stop`. Returns the audio payloads
    /// it got and the events the client sent, in order.
    fn live_brain(
        brain: crate::transport::MemTransport,
        on: serde_json::Value,
        script: Vec<(&'static str, serde_json::Value)>,
    ) -> std::thread::JoinHandle<(Vec<Vec<u8>>, Vec<String>)> {
        use crate::media::{self, MediaKind};
        use crate::protocol::encode;
        use crate::transport::{Incoming, Transport};
        let mut brain = brain;
        std::thread::spawn(move || {
            let mut audio = Vec::new();
            let mut events = Vec::new();
            let mut n = 1;
            let mut say = |brain: &mut crate::transport::MemTransport, kind: &str, data: &serde_json::Value| {
                n += 1;
                brain.send_text(encode(kind, Some("s_1"), 0.0, n, data)).unwrap();
            };
            let deadline = Instant::now() + Duration::from_secs(10);
            while Instant::now() < deadline {
                let Ok(Some(m)) = brain.recv(Duration::from_millis(50)) else {
                    continue;
                };
                match m {
                    Incoming::Binary(b) => {
                        let (kind, _, _, payload) = media::decode(&b).unwrap();
                        if kind == MediaKind::AudioIn {
                            audio.push(payload.to_vec());
                        }
                    }
                    Incoming::Text(t) => {
                        let v: serde_json::Value = serde_json::from_str(&t).unwrap();
                        let kind = v["type"].as_str().unwrap().to_string();
                        events.push(kind.clone());
                        match kind.as_str() {
                            "session.create" => say(
                                &mut brain,
                                "session.created",
                                &serde_json::json!({"session": "s_1", "brain": "test"}),
                            ),
                            "live.start" => {
                                say(&mut brain, "live.state", &on);
                                for (k, d) in &script {
                                    say(&mut brain, k, d);
                                }
                            }
                            "live.stop" => {
                                say(&mut brain, "live.state", &serde_json::json!({"on": false}));
                                return (audio, events);
                            }
                            _ => {}
                        }
                    }
                    Incoming::Closed => break,
                }
            }
            (audio, events)
        })
    }

    fn live_client(transport: crate::transport::MemTransport) -> Client<crate::transport::MemTransport> {
        let mut c = Client::new(ClientConfig::new("test"), transport, fakes::backends(None).0);
        c.start(Duration::from_secs(5)).unwrap();
        c
    }

    #[test]
    fn live_streams_audio_only_once_on_prints_whole_lines_and_stops_when_switched_off() {
        use crate::transport::mem_pair;
        use serde_json::json;
        use std::cell::{Cell, RefCell};
        use std::rc::Rc;

        let (transport, brain) = mem_pair();
        let brain = live_brain(
            brain,
            json!({"on": true, "provider": "fake:fixture", "fps": 2, "audio_rate": 24000}),
            vec![
                ("live.activity", json!({"who": "user", "active": true})),
                (
                    "live.transcript",
                    json!({"role": "user", "text": "type hel", "final": false}),
                ),
                (
                    "live.transcript",
                    json!({"role": "user", "text": "type hello", "final": false}),
                ),
                ("live.activity", json!({"who": "agent", "active": true})),
                (
                    "live.transcript",
                    json!({"role": "agent", "text": "Typing", "final": false}),
                ),
                (
                    "live.transcript",
                    json!({"role": "agent", "text": "Typing hello", "final": true}),
                ),
            ],
        );
        let mut c = live_client(transport);
        let live_on = Rc::new(Cell::new(false));
        let lines = Rc::new(RefCell::new(Vec::<String>::new()));
        let (on, out) = (live_on.clone(), lines.clone());
        let mut output = move |l: String| {
            if l.starts_with(LIVE_ON) {
                on.set(true);
            }
            out.borrow_mut().push(l);
        };
        // Two chunks before Live is on (never sent), three after, then off.
        let mut early = 2;
        let mut sent = 0;
        let started = Instant::now();
        let mic = move || {
            if early > 0 {
                early -= 1;
                return MicRead::Chunk(vec![9, 9]);
            }
            // Long enough for a frame or two at the brain's 2 fps.
            if !live_on.get() || started.elapsed() < Duration::from_millis(1200) {
                return MicRead::Waiting;
            }
            if sent < 3 {
                sent += 1;
                return MicRead::Chunk(vec![1, 0]);
            }
            MicRead::Released
        };
        let result = live_loop(&mut c, Duration::from_secs(30), Some(mic), &mut output);
        let (audio, events) = brain.join().unwrap();
        assert_eq!(result, Ok(()));
        assert_eq!(audio, vec![vec![1u8, 0]; 3], "only audio sent after live.state on");
        assert!(
            events.iter().any(|e| e == "media.frame.meta"),
            "frames go out: {events:?}"
        );
        let live: Vec<&String> = events.iter().filter(|e| e.starts_with("live.")).collect();
        assert_eq!(live, ["live.start", "live.stop"]);
        let lines = lines.borrow();
        let shown: Vec<&str> = lines.iter().map(String::as_str).collect();
        assert!(shown.contains(&"you: type hello"), "{shown:?}");
        assert!(shown.contains(&"Glider: Typing hello"), "{shown:?}");
        assert!(!shown.iter().any(|l| l.contains("type hel\n") || *l == "you: type hel"));
        assert_eq!(shown.last(), Some(&LIVE_OFF));
        assert!(
            shown
                .iter()
                .any(|l| l.starts_with(LIVE_ON) && l.contains("fake:fixture"))
        );
    }

    #[test]
    fn live_that_cannot_start_says_why_and_sends_no_audio() {
        use crate::transport::mem_pair;
        use serde_json::json;

        let (transport, brain) = mem_pair();
        let brain = live_brain(brain, json!({"on": false, "error": "no GEMINI_API_KEY"}), vec![]);
        let mut c = live_client(transport);
        let mic = || MicRead::Chunk(vec![1, 0]);
        let result = live_loop(&mut c, Duration::from_secs(30), Some(mic), &mut |_| {});
        drop(c); // closes the brain's side
        let (audio, _) = brain.join().unwrap();
        assert_eq!(result, Err("Live: no GEMINI_API_KEY".into()));
        assert!(audio.is_empty());
    }

    #[test]
    fn live_ends_when_its_time_is_up_and_runs_without_a_microphone() {
        use crate::transport::mem_pair;
        use serde_json::json;

        let (transport, brain) = mem_pair();
        let brain = live_brain(brain, json!({"on": true, "fps": 1}), vec![]);
        let mut c = live_client(transport);
        let mut lines = Vec::new();
        let result = live_loop(&mut c, Duration::from_millis(300), None::<fn() -> MicRead>, &mut |l| {
            lines.push(l)
        });
        let (audio, events) = brain.join().unwrap();
        assert_eq!(result, Ok(()));
        assert!(audio.is_empty());
        assert!(events.contains(&"live.stop".to_string()));
        assert!(lines.contains(&"Live: time is up".to_string()), "{lines:?}");
    }

    #[test]
    fn live_frames_follow_the_brains_rate_within_bounds() {
        assert_eq!(live_frame_every(Some(1.0)), Duration::from_secs(1));
        assert_eq!(live_frame_every(Some(10.0)), Duration::from_millis(500));
        assert_eq!(live_frame_every(Some(0.1)), Duration::from_secs(2));
        assert_eq!(live_frame_every(None), Duration::from_secs(1));
        assert_eq!(live_frame_every(Some(f64::NAN)), Duration::from_secs(1));
    }

    #[test]
    fn the_live_flag_parses_and_refuses_text() {
        let args = |v: &[&str]| parse_args(&v.iter().map(|s| s.to_string()).collect::<Vec<_>>());
        assert!(args(&["--fake", "--live"]).unwrap().live);
        assert!(!args(&["--fake"]).unwrap().live);
        assert!(args(&["--live", "--text", "hi"]).is_err());
    }

    #[test]
    fn the_safety_check_flag_takes_only_known_choices() {
        let args = |v: &[&str]| parse_args(&v.iter().map(|s| s.to_string()).collect::<Vec<_>>());
        assert_eq!(args(&["--fake"]).unwrap().safety_check, None);
        for c in SAFETY_CHECKS {
            assert_eq!(args(&["--safety-check", c]).unwrap().safety_check.as_deref(), Some(c));
        }
        assert!(args(&["--safety-check", "none"]).is_err());
        assert!(args(&["--safety-check"]).is_err());
    }

    #[test]
    fn live_audio_needs_live() {
        let args = |v: &[&str]| parse_args(&v.iter().map(|s| s.to_string()).collect::<Vec<_>>());
        assert!(args(&["--live-audio", "a.wav"]).is_err());
        let a = args(&["--live", "--live-audio", "a.wav"]).unwrap();
        assert_eq!(a.live_audio.as_deref(), Some("a.wav"));
    }

    #[test]
    fn the_run_says_which_safety_check_the_brain_uses_and_why_not_the_asked_one() {
        assert_eq!(safety_check_line(None, None), None);
        assert_eq!(safety_check_line(Some("careful"), Some("careful")), None);
        assert_eq!(
            safety_check_line(Some("offline"), Some("offline")).as_deref(),
            Some("safety check: offline")
        );
        let no_key = safety_check_line(Some("fast_model"), Some("careful")).unwrap();
        assert!(no_key.starts_with("safety check: careful (fast model was asked for"));
        assert!(no_key.contains("OPENAI_API_KEY"));
        // An older brain sends no safety_check: it is careful.
        let old = safety_check_line(Some("quick_typing"), None).unwrap();
        assert!(old.starts_with("safety check: careful (quick typing was asked for"));
    }

    #[test]
    fn a_session_with_an_owner_token_needs_the_brains_matching_proof() {
        use crate::protocol::{encode, ev};
        use crate::transport::{Incoming, mem_pair};
        use serde_json::{Value, json};

        let token = "k".repeat(64);
        // `answer`: what the brain puts in owner_proof for the nonce it got.
        let start = |answer: fn(&str, &str) -> Option<String>| {
            let (transport, mut brain) = mem_pair();
            let brain_token = token.clone();
            let brain_side = std::thread::spawn(move || {
                let Ok(Some(Incoming::Text(create))) = brain.recv(Duration::from_secs(5)) else {
                    panic!("no session.create");
                };
                let create: Value = serde_json::from_str(&create).unwrap();
                let data = &create["data"];
                let nonce = data["owner_nonce"].as_str().unwrap().to_string();
                assert_eq!(nonce.len(), 64);
                assert_eq!(
                    data["owner_proof"].as_str().unwrap(),
                    owner::proof(&brain_token, owner::Role::App, &nonce),
                    "the client proves the token, never sends it"
                );
                assert!(!create.to_string().contains(&brain_token));
                let mut created = json!({"session": "s_1", "brain": "test"});
                if let Some(p) = answer(&brain_token, &nonce) {
                    created["owner_proof"] = p.into();
                }
                brain
                    .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
                    .unwrap();
            });
            let mut cfg = ClientConfig::new("test");
            cfg.owner_token = Some(token.clone());
            let mut c = Client::new(cfg, transport, fakes::backends(None).0);
            let result = c.start(Duration::from_secs(5)).map(|_| ());
            brain_side.join().unwrap();
            result
        };
        assert_eq!(start(|t, n| Some(owner::proof(t, owner::Role::Brain, n))), Ok(()));
        let not_ours = Err(crate::session::NOT_OURS.to_string());
        assert_eq!(start(|_, _| None), not_ours, "a brain without the token");
        // The app's proof sent back (a replay) is not the brain's.
        assert_eq!(start(|t, n| Some(owner::proof(t, owner::Role::App, n))), not_ours);
    }

    #[test]
    fn nothing_the_brain_sends_before_its_proof_is_acted_on() {
        use crate::protocol::{encode, ev};
        use crate::transport::{Incoming, mem_pair};
        use serde_json::{Value, json};

        let token = "k".repeat(64);
        let (transport, mut brain) = mem_pair();
        let brain_token = token.clone();
        let brain_side = std::thread::spawn(move || {
            let Ok(Some(Incoming::Text(create))) = brain.recv(Duration::from_secs(5)) else {
                panic!("no session.create");
            };
            let create: Value = serde_json::from_str(&create).unwrap();
            let nonce = create["data"]["owner_nonce"].as_str().unwrap().to_string();
            // Before session.created: a click, an element query and a
            // confirmation. A brain that is not ours must not get any of them run.
            let click = json!({"cmds": [{"cmd_id": "c_1", "line": "click 10 10", "mode": "background"}]});
            brain
                .send_text(encode(ev::COMMANDS, Some("s_1"), 0.0, 1, &click))
                .unwrap();
            let query = json!({"query_id": "q_1"});
            brain
                .send_text(encode(ev::AX_QUERY, Some("s_1"), 0.0, 2, &query))
                .unwrap();
            let confirm = json!({"confirm_id": "k_1", "summary": "send it", "countdown_s": 5.0});
            brain
                .send_text(encode(ev::CONFIRM_REQUEST, Some("s_1"), 0.0, 3, &confirm))
                .unwrap();
            let proof = owner::proof(&brain_token, owner::Role::Brain, &nonce);
            let created = json!({"session": "s_1", "brain": "test", "owner_proof": proof});
            brain
                .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 4, &created))
                .unwrap();
            // Everything the client sent after its session.create.
            let mut sent = Vec::new();
            while let Ok(Some(Incoming::Text(t))) = brain.recv(Duration::from_millis(300)) {
                sent.push(t);
            }
            sent
        });
        let (backends, h) = fakes::backends(Some(FAKE_TARGET));
        let mut cfg = ClientConfig::new("test");
        cfg.owner_token = Some(token);
        cfg.mode = Mode::Background;
        cfg.confirm = crate::safety::ConfirmPolicy::Approve;
        let mut c = Client::new(cfg, transport, backends);
        let created = c.start(Duration::from_secs(5)).unwrap();
        assert_eq!(created.session, "s_1");
        drop(c);
        let sent = brain_side.join().unwrap();
        assert!(sent.is_empty(), "nothing went back to the brain: {sent:?}");
        assert!(h.posted.borrow().is_empty(), "no input was posted");
        assert!(h.ax_reads.borrow().is_empty(), "no element table was read");
    }

    #[test]
    fn a_brain_that_serves_another_glider_is_named_plainly() {
        use crate::session::ANOTHER_GLIDER;
        assert_eq!(exit_code(Err(ANOTHER_GLIDER.into())), ANOTHER_GLIDER_EXIT);
        assert_eq!(exit_code(Err("cannot reach the brain: refused".into())), 1);
    }

    fn s(v: &[&str]) -> Vec<String> {
        v.iter().map(|x| x.to_string()).collect()
    }

    /// What a stub brain received: frames, and the kinds of text messages.
    struct Received {
        frames: usize,
        kinds: Vec<String>,
    }

    /// A WebSocket brain on a free loopback port that answers
    /// `session.created` with `created` and ends any task at once.
    fn stub_brain(created: serde_json::Value) -> (String, std::thread::JoinHandle<Received>) {
        use crate::protocol::{encode, ev};
        use tungstenite::Message;

        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("ws://{}/v1/session", listener.local_addr().unwrap());
        let handle = std::thread::spawn(move || {
            let (stream, _) = listener.accept().unwrap();
            stream.set_read_timeout(Some(Duration::from_secs(10))).unwrap();
            let mut ws = tungstenite::accept(stream).unwrap();
            let mut got = Received {
                frames: 0,
                kinds: Vec::new(),
            };
            while let Ok(msg) = ws.read() {
                match msg {
                    Message::Binary(_) => got.frames += 1,
                    Message::Text(text) => {
                        let v: serde_json::Value = serde_json::from_str(&text).unwrap();
                        let kind = v["type"].as_str().unwrap_or_default().to_string();
                        let reply = match kind.as_str() {
                            ev::SESSION_CREATE => Some(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created)),
                            ev::INPUT_TEXT_APPEND => {
                                let task = serde_json::json!({"task_id": 1, "state": "done", "title": "t"});
                                Some(encode(ev::TASK_UPDATED, Some("s_1"), 1.0, 2, &task))
                            }
                            _ => None,
                        };
                        got.kinds.push(kind);
                        if let Some(reply) = reply {
                            ws.send(Message::text(reply)).unwrap();
                        }
                    }
                    Message::Close(_) => break,
                    _ => {}
                }
            }
            got
        });
        (url, handle)
    }

    fn anthropic_brain() -> serde_json::Value {
        serde_json::json!({
            "session": "s_1", "brain": "glider/0.2",
            "provider": "anthropic:claude-sonnet-5", "decider": "local", "stt": "off", "voice_local": false
        })
    }

    /// The hooks of a real run, with a consent gate that answers `answers`
    /// in order and records each question.
    fn real_hooks(
        path: &std::path::Path,
        answers: &[Option<&str>],
    ) -> (RunHooks, std::rc::Rc<std::cell::RefCell<Vec<String>>>) {
        let asked = std::rc::Rc::new(std::cell::RefCell::new(Vec::new()));
        let log = asked.clone();
        let mut answers: Vec<Option<String>> = answers.iter().rev().map(|a| a.map(String::from)).collect();
        let gate = consent::Gate::new(
            Some(path.to_path_buf()),
            false,
            Box::new(move |q: &str| {
                log.borrow_mut().push(q.to_string());
                answers.pop().flatten()
            }),
        );
        let hooks = RunHooks {
            consent: Some(gate),
            ..RunHooks::fake()
        };
        (hooks, asked)
    }

    fn consent_file(name: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!("glider-runner-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        dir.join(consent::FILE)
    }

    #[test]
    fn a_bare_launch_connects_and_sends_no_frame() {
        // The Linux menu entry runs `glider` with no arguments: it used to
        // send one full-screen frame before looking at --text.
        let (url, brain) = stub_brain(anthropic_brain());
        let a = parse_args(&s(&["--brain", &url])).unwrap();
        let path = consent_file("bare");
        let (hooks, asked) = real_hooks(&path, &[]);
        let mut out = Vec::new();
        run_with_output("test", &a, fakes::backends(None).0, hooks, |l| out.push(l)).unwrap();
        let got = brain.join().unwrap();
        assert_eq!(got.frames, 0, "{out:?}");
        assert_eq!(got.kinds, [crate::protocol::ev::SESSION_CREATE]);
        assert!(
            out.iter().any(|l| l.starts_with("connected, no screen sent")),
            "{out:?}"
        );
        assert!(asked.borrow().is_empty(), "nothing to consent to");
    }

    #[test]
    fn a_real_run_names_the_recipients_and_waits_for_a_yes_before_the_first_frame() {
        let path = consent_file("ask");
        let args = |url: &str| parse_args(&s(&["--brain", url, "--text", "hi", "--seconds", "5"])).unwrap();

        // No one answers (no terminal): no frame, no request.
        let (url, brain) = stub_brain(anthropic_brain());
        let (hooks, asked) = real_hooks(&path, &[None]);
        let err = run_with_output("test", &args(&url), fakes::backends(None).0, hooks, |_| {}).unwrap_err();
        let got = brain.join().unwrap();
        assert!(err.starts_with("no screen sent"), "{err}");
        assert_eq!(got.frames, 0);
        assert_eq!(got.kinds, [crate::protocol::ev::SESSION_CREATE]);
        assert!(asked.borrow()[0].contains("to Anthropic"), "{:?}", asked.borrow());
        assert!(!path.exists());

        // Enter: the frame and the request go out, and the yes is kept.
        let (url, brain) = stub_brain(anthropic_brain());
        let (hooks, _) = real_hooks(&path, &[Some("\n")]);
        let mut out = Vec::new();
        run_with_output("test", &args(&url), fakes::backends(None).0, hooks, |l| out.push(l)).unwrap();
        let got = brain.join().unwrap();
        assert!(got.frames >= 1, "{out:?}");
        assert!(out.contains(&"consent: accepted for Anthropic".to_string()), "{out:?}");

        // The same recipients on the next run: no question.
        let (url, brain) = stub_brain(anthropic_brain());
        let (hooks, asked) = real_hooks(&path, &[]);
        run_with_output("test", &args(&url), fakes::backends(None).0, hooks, |_| {}).unwrap();
        assert!(brain.join().unwrap().frames >= 1);
        assert!(asked.borrow().is_empty());

        // A hosted safety check adds OpenAI: ask again before any frame.
        let mut more = anthropic_brain();
        more["decider"] = "openai:gpt-6-luna".into();
        let (url, brain) = stub_brain(more);
        let (hooks, asked) = real_hooks(&path, &[Some("n\n")]);
        let err = run_with_output("test", &args(&url), fakes::backends(None).0, hooks, |_| {}).unwrap_err();
        assert_eq!(err, "no screen sent: you did not accept");
        assert_eq!(brain.join().unwrap().frames, 0);
        assert!(asked.borrow()[0].contains("OpenAI is new"), "{:?}", asked.borrow());
        let _ = std::fs::remove_dir_all(path.parent().unwrap());
    }

    #[test]
    fn yes_is_a_flag() {
        assert!(parse_args(&s(&["--yes"])).unwrap().yes);
        assert!(!parse_args(&s(&[])).unwrap().yes);
    }

    #[test]
    fn a_refused_request_ends_at_once_with_the_brains_words() {
        use crate::protocol::{encode, ev};
        use crate::transport::mem_pair;
        use serde_json::json;

        let cases = [
            (
                "glider-windows/0.2",
                "missing_key",
                "No key for OpenRouter. Run setx OPENROUTER_API_KEY <your key> in a terminal, then start Glider again.",
            ),
            (
                "glider-linux/0.2",
                "missing_key",
                "No key for OpenRouter. Run export OPENROUTER_API_KEY=<your key>, then start Glider from that terminal.",
            ),
            (
                "glider-linux/0.2",
                "dry_run_only",
                "The demo model only runs in dry run.",
            ),
        ];
        for (client, code, message) in cases {
            let (transport, mut brain) = mem_pair();
            let mut c = Client::new(ClientConfig::new(client), transport, fakes::backends(None).0);
            let created = json!({"session": "s_1", "brain": "test"});
            brain
                .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
                .unwrap();
            c.start(Duration::from_secs(1)).unwrap();
            let error = json!({"code": code, "message": message});
            brain.send_text(encode(ev::ERROR, Some("s_1"), 1.0, 2, &error)).unwrap();
            // The clock stands still for a few reads: without the fix the
            // loop waits out the whole budget and says "timed out".
            let budget = Duration::from_secs(30);
            let mut clock = [0, 0, 0, 0].into_iter().map(Duration::from_secs);
            let outcome = wait_for_task(&mut c, budget, || clock.next().unwrap_or(budget));
            assert_eq!(outcome, Err(message.to_string()), "{client} {code}");
        }
    }

    #[test]
    fn refresh_only_while_the_task_is_pending() {
        use crate::protocol::{encode, ev};
        use crate::transport::mem_pair;
        use serde_json::json;

        let check = |states: &[&str], seconds, expected, frames| {
            let (transport, mut brain) = mem_pair();
            let (backends, h) = fakes::backends(Some(FAKE_TARGET));
            let mut cfg = ClientConfig::new("test");
            cfg.scope = CaptureScope::Private {
                display: 1,
                binding: FAKE_TARGET,
                name: "Fixture".into(),
            };
            let mut c = Client::new(cfg, transport, backends);
            let created = json!({"session": "s_1", "brain": "test"});
            brain
                .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
                .unwrap();
            c.start(Duration::from_secs(1)).unwrap();
            c.capture_once().unwrap();
            for (i, state) in states.iter().enumerate() {
                let task = json!({"task_id": 1, "state": state, "title": "test"});
                brain
                    .send_text(encode(ev::TASK_UPDATED, Some("s_1"), 1.0, i as u64 + 2, &task))
                    .unwrap();
            }
            // The first read reaches the one-second refresh boundary.
            let budget = Duration::from_secs(seconds);
            let mut clock = [0, 1, 1, 1].into_iter().map(Duration::from_secs);
            let outcome = wait_for_task(&mut c, budget, || clock.next().unwrap_or(budget));
            assert_eq!(outcome, expected);
            assert_eq!(*h.grabs.borrow(), frames);
            assert_eq!(h.ax_reads.borrow().len(), frames as usize);
        };
        check(&["done"], u64::MAX, Ok(()), 1);
        check(&["stopped"], 2, Err("task stopped".into()), 1);
        check(&["active"], 1, Err(TASK_TIMEOUT.into()), 1);
        check(&["active", "done"], 2, Ok(()), 2);
    }

    #[test]
    fn dry_run_is_the_default_and_drive_is_refused() {
        let a = parse_args(&s(&["--fake", "--text", "hi"])).unwrap();
        assert_eq!(
            (a.mode, a.fake, a.brain.as_str()),
            (Mode::DryRun, true, DEFAULT_BRAIN_URL)
        );
        assert!(parse_args(&s(&["--text", "  "])).is_err());
        assert!(parse_args(&s(&["--mode", "drive"])).is_err());
        assert!(
            parse_args(&s(&["--mode", "background"]))
                .unwrap_err()
                .contains("--private"),
            "full screen binds no app, so background could never act"
        );
        for mode in ["dry-run", "guide"] {
            assert!(parse_args(&s(&["--mode", mode])).is_ok(), "{mode} needs no --private");
        }
        assert!(parse_args(&s(&["--mode"])).is_err());
        assert!(parse_args(&s(&["--bogus"])).is_err());
        assert_eq!(
            parse_args(&s(&["--mode", "background", "--private", "FixtureApp"]))
                .unwrap()
                .private
                .as_deref(),
            Some("FixtureApp")
        );
    }

    fn voice_client() -> (Client<crate::transport::MemTransport>, crate::transport::MemTransport) {
        let (transport, brain) = crate::transport::mem_pair();
        let (backends, _h) = fakes::backends(None);
        (Client::new(ClientConfig::new("test"), transport, backends), brain)
    }

    #[test]
    fn voice_streams_chunks_in_order_then_ends_the_utterance() {
        use crate::media::{self, MediaKind};
        use crate::transport::Incoming;

        let (mut c, mut brain) = voice_client();
        let mut reads = vec![
            MicRead::Chunk(vec![1, 0, 2, 0]),
            MicRead::Waiting,
            MicRead::Chunk(vec![3, 0]),
            MicRead::Released,
        ]
        .into_iter();
        assert_eq!(stream_audio(&mut c, || reads.next().unwrap()), Ok(true));
        let mut got = Vec::new();
        while let Some(m) = brain.recv(Duration::ZERO).unwrap() {
            got.push(m);
        }
        let audio: Vec<_> = got
            .iter()
            .filter_map(|m| match m {
                Incoming::Binary(b) => Some(media::decode(b).map(|(k, _, seq, p)| (k, seq, p.to_vec())).unwrap()),
                _ => None,
            })
            .collect();
        assert_eq!(
            audio,
            vec![
                (MediaKind::AudioIn, 1, vec![1, 0, 2, 0]),
                (MediaKind::AudioIn, 2, vec![3, 0])
            ]
        );
        let Some(Incoming::Text(end)) = got.last() else {
            panic!("the utterance ends with an event: {got:?}")
        };
        let end: serde_json::Value = serde_json::from_str(end).unwrap();
        assert_eq!(end["type"], "input.audio.end");
        assert_eq!(end["data"], serde_json::json!({}), "the schema allows no fields");
    }

    #[test]
    fn voice_refuses_odd_pcm_and_reports_a_failed_mic() {
        let (mut c, _brain) = voice_client();
        let mut odd = vec![MicRead::Chunk(vec![1, 2, 3])].into_iter();
        assert!(stream_audio(&mut c, || odd.next().unwrap()).is_err());
        let (mut c, _brain) = voice_client();
        let mut failed = vec![MicRead::Failed("access denied".into())].into_iter();
        assert_eq!(
            stream_audio(&mut c, || failed.next().unwrap()),
            Err("microphone: access denied".into())
        );
    }

    #[test]
    fn esc_twice_while_talking_sends_nothing_to_transcribe() {
        use crate::safety::{UserEvent, UserEventKind};

        let (mut c, mut brain) = voice_client();
        let esc = UserEvent {
            kind: UserEventKind::KeyDown { escape: true },
            tag: 0,
            t: 1.0,
        };
        let mut once = Some(vec![esc, esc]);
        c.set_user_monitor(Box::new(move || once.take().unwrap_or_default()));
        assert_eq!(stream_audio(&mut c, || MicRead::Chunk(vec![0, 0])), Ok(false));
        // The stop itself is reported; no audio and no input.audio.end go out.
        while let Some(m) = brain.recv(Duration::ZERO).unwrap() {
            match m {
                crate::transport::Incoming::Text(t) => assert!(!t.contains("input.audio.end"), "{t}"),
                other => panic!("nothing but events after Esc twice: {other:?}"),
            }
        }
    }

    #[test]
    fn a_voice_run_says_what_was_heard_or_why_nothing_started() {
        use crate::protocol::{encode, ev};
        use serde_json::json;

        let run = |event: &str, data: serde_json::Value| {
            let (mut c, mut brain) = voice_client();
            brain.send_text(encode(event, Some("s_1"), 0.0, 1, &data)).unwrap();
            let mut lines = Vec::new();
            let mut clock = [0, 0].into_iter().map(Duration::from_secs);
            let budget = Duration::from_secs(5);
            let r = wait_for_task_with(&mut c, budget, || clock.next().unwrap_or(budget), true, &mut |l| {
                lines.push(l)
            });
            (r, lines)
        };
        let task = json!({"task_id": 1, "state": "done", "title": "scroll down"});
        assert_eq!(
            run(ev::TASK_UPDATED, task),
            (Ok(()), vec!["heard: scroll down".to_string()])
        );
        let none = json!({"code": "audio", "message": "No speech heard"});
        assert_eq!(run(ev::ERROR, none), (Err("No speech heard".into()), vec![]));
        let stop = json!({"label": "Paused"});
        assert_eq!(run(ev::LABEL_UPDATED, stop), (Ok(()), vec!["heard: stop".to_string()]));
    }

    #[test]
    fn drive_without_the_apps_consent_is_refused_before_anything_connects() {
        let mut a = parse_args(&s(&["--brain", "ws://127.0.0.1:9/v1/session", "--text", "go"])).unwrap();
        a.mode = Mode::Drive;
        let err = run_with("t/0", &a, crate::fakes::backends(None).0, RunHooks::fake()).unwrap_err();
        assert!(err.contains("consent"), "{err}");
    }
}
