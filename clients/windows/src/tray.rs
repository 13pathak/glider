//! The tray app's decisions, OS-neutral and tested on any OS.
//!
//! `freefall-tray` sits in the notification area. The talk shortcut
//! (Ctrl+Shift+Space) or a click on the icon opens the Ask window: type a
//! request, pick a mode, press Enter. Each request runs one session with the
//! same runner and backends as `freefall-windows`, on a worker thread, and
//! its lines go to the window's log. The Win32 side is `win::tray`.
//!
//! Drive mode is not offered: the core refuses it until the consent flow
//! exists (`clients/core/src/runner.rs`, TODO(drive)).

use std::path::{Path, PathBuf};

use freefall_client_core::protocol::{DEFAULT_BRAIN_URL, Mode};
use freefall_client_core::runner::{self, Args};
use freefall_client_core::safety::{UserEvent, UserEventKind};

/// The talk shortcut, as shown in the window and the tray menu.
/// Ctrl+Space alone switches the input language on many Windows setups.
pub const HOTKEY_LABEL: &str = "Ctrl+Shift+Space";

/// How long one request may run before the tray gives up on it.
pub const TASK_SECONDS: u64 = 120;

/// The modes the tray offers, in the order of its radio buttons.
pub const MODES: [(Mode, &str); 3] = [
    (Mode::DryRun, "Dry-run (shows what it would do)"),
    (Mode::Background, "Background (acts inside the app, pointer stays put)"),
    (Mode::Guide, "Guide (explains and points, never acts)"),
];

/// The runner's arguments for one request typed in the Ask window. Goes
/// through the runner's own parser, so the tray can never ask for something
/// the command line would refuse (drive mode, a blank request).
pub fn request_args(text: &str, mode: Mode, private: Option<&str>) -> Result<Args, String> {
    let text = text.trim();
    if text.is_empty() {
        return Err("Type a request first.".into());
    }
    let mut args = vec![
        "--brain".to_string(),
        DEFAULT_BRAIN_URL.to_string(),
        "--text".to_string(),
        text.to_string(),
        "--mode".to_string(),
        mode_flag(mode).to_string(),
        "--seconds".to_string(),
        TASK_SECONDS.to_string(),
    ];
    if let Some(app) = private.map(str::trim).filter(|a| !a.is_empty()) {
        args.push("--private".into());
        args.push(app.trim_end_matches(".exe").to_string());
    }
    runner::parse_args(&args)
}

fn mode_flag(mode: Mode) -> &'static str {
    match mode {
        Mode::DryRun => "dry-run",
        Mode::Background => "background",
        Mode::Guide => "guide",
        Mode::Drive => "drive",
    }
}

/// What the Stop button feeds the session: Esc twice from the user (tag 0,
/// not the agent's own tag), the same stop the keyboard hooks report.
pub fn stop_events(t: f64) -> Vec<UserEvent> {
    let esc = UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    };
    vec![esc, esc]
}

/// Where the MSI puts the brain launcher relative to the tray app
/// (`<install>\bin\freefall-tray.exe`, `<install>\freefall-brain.cmd`),
/// nearest first. A source build has neither and expects `freefall serve`.
pub fn brain_launchers(exe: &Path) -> Vec<PathBuf> {
    let Some(dir) = exe.parent() else { return Vec::new() };
    let mut out = vec![dir.join(BRAIN_LAUNCHER)];
    if let Some(install) = dir.parent() {
        out.push(install.join(BRAIN_LAUNCHER));
    }
    out
}

const BRAIN_LAUNCHER: &str = "freefall-brain.cmd";

/// cmd.exe's arguments to start the launcher in its own minimized window,
/// as freefall.cmd does: `start "<title>" /min "<launcher>"`. Passed raw:
/// the C runtime's `\"` escaping means nothing to cmd. A path with a quote
/// (not a legal Windows file name) is refused rather than spliced in.
pub fn brain_start_args(launcher: &Path) -> Result<String, String> {
    let path = launcher.to_string_lossy();
    if path.contains('"') {
        return Err(format!("refusing a brain launcher path with a quote: {path}"));
    }
    Ok(format!(r#"/d /c start "Freefall brain" /min "{path}""#))
}

/// The last line of a run in the log.
pub fn outcome_line(result: &Result<(), String>) -> String {
    match result {
        Ok(()) => "Done.".into(),
        Err(e) if e.starts_with("cannot reach the brain") => format!(
            "No brain answered at {DEFAULT_BRAIN_URL} ({e}). Start one with `freefall serve`, \
             or open Freefall from the Start menu (the MSI) so its brain starts, then ask again."
        ),
        Err(e) => format!("Stopped: {e}"),
    }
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
    use freefall_client_core::safety::{Decision, InputArbiter};

    #[test]
    fn a_request_becomes_the_runners_arguments() {
        let a = request_args("  open notepad ", Mode::Background, None).unwrap();
        assert_eq!(a.text.as_deref(), Some("open notepad"));
        assert_eq!(a.mode, Mode::Background);
        assert_eq!(a.brain, DEFAULT_BRAIN_URL);
        assert_eq!(a.seconds, TASK_SECONDS);
        assert!(!a.fake, "the tray uses the real backends");
        assert_eq!(a.private, None);
    }

    #[test]
    fn private_mode_takes_the_executable_name() {
        let a = request_args("hi", Mode::DryRun, Some(" notepad.exe ")).unwrap();
        assert_eq!(a.private.as_deref(), Some("notepad"));
        let blank = request_args("hi", Mode::DryRun, Some("  ")).unwrap();
        assert_eq!(blank.private, None);
    }

    #[test]
    fn blank_requests_and_drive_are_refused() {
        assert!(request_args("   ", Mode::DryRun, None).is_err());
        assert!(
            request_args("go", Mode::Drive, None).is_err(),
            "drive waits for consent"
        );
        assert!(MODES.iter().all(|(m, _)| *m != Mode::Drive));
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
    fn the_brain_launcher_is_looked_up_next_to_the_install() {
        let exe = Path::new("C").join("Freefall").join("bin").join("freefall-tray.exe");
        let found = brain_launchers(&exe);
        assert_eq!(
            found,
            vec![
                Path::new("C").join("Freefall").join("bin").join("freefall-brain.cmd"),
                Path::new("C").join("Freefall").join("freefall-brain.cmd"),
            ]
        );
        assert!(brain_launchers(Path::new("")).is_empty());
    }

    #[test]
    fn the_brain_starts_in_its_own_minimized_window() {
        let launcher = Path::new(r"C:\Program Files\Freefall\freefall-brain.cmd");
        assert_eq!(
            brain_start_args(launcher).unwrap(),
            r#"/d /c start "Freefall brain" /min "C:\Program Files\Freefall\freefall-brain.cmd""#
        );
        assert!(brain_start_args(Path::new(r#"C:\a"&calc&"\b.cmd"#)).is_err());
    }

    #[test]
    fn outcomes_say_what_to_do_next() {
        assert_eq!(outcome_line(&Ok(())), "Done.");
        assert!(outcome_line(&Err("cannot reach the brain: connection refused".into())).contains("freefall serve"));
        assert_eq!(outcome_line(&Err("task stopped".into())), "Stopped: task stopped");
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
