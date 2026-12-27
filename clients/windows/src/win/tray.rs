//! The tray app's Win32 side: a notification-area icon, the talk shortcut
//! (RegisterHotKey), and the Ask window (request, optional Private
//! app, log, Stop). Each request runs one session on a worker thread with
//! the real backends; lines come back through a channel and a posted
//! message. The decisions are in [`crate::tray`], tested on any OS.
//!
//! The Ask window is excluded from capture (WDA_EXCLUDEFROMCAPTURE), so the
//! brain never sees Glider's own window in a frame.

use std::cell::{Cell, RefCell};
use std::os::windows::process::CommandExt;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, Sender, TryRecvError, channel};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use glider_client_core::consent::{self, Gate};
use glider_client_core::owner::{self, Place};
use glider_client_core::protocol::ConfirmRequest;
use glider_client_core::protocol::DEFAULT_BRAIN_URL;
use glider_client_core::runner::{self, MicRead};
use glider_client_core::session::{Confirmer, PointerEvent, PointerSink};
use windows::Win32::Foundation::{HWND, LPARAM, LRESULT, POINT, WPARAM};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::HiDpi::{AdjustWindowRectExForDpi, GetDpiForWindow};
use windows::Win32::UI::Input::KeyboardAndMouse::{
    EnableWindow, GetAsyncKeyState, MOD_CONTROL, MOD_NOREPEAT, MOD_SHIFT, RegisterHotKey, SetFocus, UnregisterHotKey,
    VK_CONTROL, VK_SPACE,
};
use windows::Win32::UI::Shell::{
    NIF_ICON, NIF_MESSAGE, NIF_TIP, NIM_ADD, NIM_DELETE, NOTIFYICONDATAW, Shell_NotifyIconW, ShellExecuteW,
};
use windows::Win32::UI::WindowsAndMessaging::*;
use windows::core::{PCWSTR, w};

use super::credential;
use super::mic::Mic;
use crate::brain::{self, StartedBrain};
use crate::saved_key;
use crate::tray::{self, Chunker, HOTKEY_LABEL, Log, TAP_MS};

mod panel;

const WM_TRAY: u32 = WM_APP + 1;
const WM_WORKER: u32 = WM_APP + 2;
const HOTKEY_ID: i32 = 1;

const ID_GO: i32 = 1; // IDOK: Enter in the window presses Go
const ID_CANCEL: i32 = 2; // IDCANCEL: Esc in the window hides it
const ID_REQUEST: i32 = 101;
const ID_PRIVATE: i32 = 102;
const ID_LOG: i32 = 103;
const ID_STOP: i32 = 104;
const ID_LIVE: i32 = 105;
const ID_SAFETY: i32 = 106;
const ID_SHOW_POINTER: i32 = 107;
const ID_SETTINGS: i32 = 108;
const ID_KEY: i32 = 109;
const ID_KEY_SAVE: i32 = 110;
const ID_KEY_REMOVE: i32 = 111;
const ID_KEY_PAGE: i32 = 112;
const ID_KEEP_NUMBERS: i32 = 113;
const ID_ALLOW: i32 = 120;
const ID_DENY: i32 = 121;
const TIMER_CONFIRM: usize = 2;

const MENU_ASK: usize = 1;
const MENU_QUIT: usize = 2;
const MENU_FORGET: usize = 3;
const MENU_PRIVACY: usize = 4;
const MENU_REPORT: usize = 5;
const MENU_FAST: usize = 6;

const BST_CHECKED: usize = 1;
// Edit control messages (CommCtrl.h; not worth the Controls feature).
const EM_SETSEL: u32 = 0x00B1;
const EM_SCROLLCARET: u32 = 0x00B7;
/// Posted by a second launch: open the Ask window of the tray already running.
const WM_SHOW_ASK: u32 = WM_APP + 3;
/// CreateProcess flag: a console program (the brain's Python) gets no window.
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// The brain this tray started: it serves the tray only (owner proof) and
/// lives until the tray quits, so the speech model loads once. Shared by the
/// task threads; one task runs at a time.
struct TrayBrain {
    started: StartedBrain,
    url: String,
    token: String,
}

static BRAIN: Mutex<Option<TrayBrain>> = Mutex::new(None);
static FAST_VOICE: AtomicBool = AtomicBool::new(false);
static CANCEL_WARMUP: AtomicBool = AtomicBool::new(false);

/// What the worker thread reports.
enum Worker {
    Line(String),
    /// The talk shortcut was only tapped: open the Ask window instead.
    Tapped,
    /// A hold, never a tap, can ask the UI thread to authorize a voice request.
    Voice(Sender<Option<runner::Args>>),
    /// The talk shortcut was let go in Drive: hide the window before the
    /// agent starts moving the mouse.
    Released,
    /// The brain asks before a risky step: show Allow / No until `seconds`
    /// run out, then answer no.
    Confirm {
        summary: String,
        seconds: u64,
        reply: Sender<bool>,
    },
    Finished(Result<(), String>),
    /// For the on-screen pointer: a status label or where an action lands.
    Pointer(PointerEvent),
}

/// The confirmation on screen: who waits for the answer, and when.
struct Pending {
    reply: Sender<bool>,
    /// The window in front when the prompt appeared (the app being worked
    /// on). Clicking Allow brings this window forward; in Drive the app
    /// goes back in front before the step runs.
    front: isize,
    /// The Esc count when the prompt appeared: one more Esc answers no.
    escapes: u64,
    summary: String,
    shown: Instant,
    deadline: Instant,
}

/// What the recording thread tells the voice worker.
enum MicMsg {
    /// Held past the tap threshold: a voice request follows.
    Held,
    Tapped,
    /// A line for the log (seconds recorded against seconds held).
    Note(String),
    Read(MicRead),
}

#[derive(Clone, Copy)]
struct Ui {
    window: HWND,
    request: HWND,
    private: HWND,
    log: HWND,
    go: HWND,
    stop: HWND,
    live: HWND,
    safety: HWND,
    show_pointer: HWND,
    keep_numbers: HWND,
    settings: HWND,
    heading: HWND,
    key_label: HWND,
    key: HWND,
    key_save: HWND,
    key_remove: HWND,
    key_page: HWND,
    private_label: HWND,
    safety_label: HWND,
    prompt: HWND,
    allow: HWND,
    deny: HWND,
}

thread_local! {
    static UI: Cell<Option<Ui>> = const { Cell::new(None) };
    static LOG: RefCell<Log> = RefCell::new(Log::default());
    static RX: RefCell<Option<Receiver<Worker>>> = const { RefCell::new(None) };
    static STOP: RefCell<Option<Arc<AtomicBool>>> = const { RefCell::new(None) };
    static TASKBAR_CREATED: Cell<u32> = const { Cell::new(0) };
    static QUITTING: Cell<bool> = const { Cell::new(false) };
    static PENDING: RefCell<Option<Pending>> = const { RefCell::new(None) };
    /// The user said yes to Drive in this run (never saved).
    static DRIVE_OK: Cell<bool> = const { Cell::new(false) };
    /// The running task is Live mode: the Live button turns it off.
    static LIVE_ON: Cell<bool> = const { Cell::new(false) };
    /// Set to turn Live off: the recorder lets go, and the run ends Live.
    static LIVE_OFF: RefCell<Option<Arc<AtomicBool>>> = const { RefCell::new(None) };
    /// The running task printed that the user stopped it.
    static USER_STOPPED: Cell<bool> = const { Cell::new(false) };
}

/// Shown when the tray from before the rename to Glider is still running.
pub const OLD_TRAY_RUNNING: &str = "Freefall, the old name of Glider, is still running. \
    Quit it (right-click its icon near the clock, then Quit Freefall) and start Glider again.";

/// The tray app's entry point; returns the process exit code.
pub fn run() -> i32 {
    match run_inner() {
        Ok(()) => 0,
        Err(e) => {
            let text = wide(&format!("Glider could not start: {e}"));
            // SAFETY: a modal message box with valid, NUL-terminated strings.
            unsafe { MessageBoxW(None, PCWSTR(text.as_ptr()), w!("Glider"), MB_ICONERROR | MB_OK) };
            1
        }
    }
}

fn run_inner() -> Result<(), String> {
    super::init()?;
    // One tray per user session: a second launch opens the first one's window.
    // SAFETY: looks up a top-level window by its class and posts it a message.
    unsafe {
        if let Ok(running) = FindWindowW(w!("GliderTray"), None) {
            let _ = PostMessageW(Some(running), WM_SHOW_ASK, WPARAM(0), LPARAM(0));
            return Ok(());
        }
        // The tray from before the rename (window class "FreefallTray") would
        // hold the same talk shortcut and drive the same apps.
        if FindWindowW(w!("FreefallTray"), None).is_ok() {
            return Err(OLD_TRAY_RUNNING.into());
        }
    }
    // SAFETY: plain Win32 window setup on this (the UI) thread; every string
    // is a static wide literal or a NUL-terminated Vec that outlives the call.
    unsafe {
        let instance = GetModuleHandleW(None).map_err(|e| e.to_string())?;
        let class = WNDCLASSW {
            lpfnWndProc: Some(wndproc),
            hInstance: instance.into(),
            hIcon: app_icon(),
            hCursor: LoadCursorW(None, IDC_ARROW).unwrap_or_default(),
            lpszClassName: w!("GliderTray"),
            ..Default::default()
        };
        if RegisterClassW(&class) == 0 {
            return Err("RegisterClassW failed".into());
        }
        let window = CreateWindowExW(
            WINDOW_EX_STYLE::default(),
            w!("GliderTray"),
            w!("Glider"),
            WS_CLIPCHILDREN | WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX,
            CW_USEDEFAULT,
            CW_USEDEFAULT,
            100,
            100,
            None,
            None,
            Some(instance.into()),
            None,
        )
        .map_err(|e| format!("CreateWindowExW: {e}"))?;
        // Glider's own window never goes to the brain in a frame.
        let _ = SetWindowDisplayAffinity(window, WDA_EXCLUDEFROMCAPTURE);
        panel::build(window, instance.into())?;
        if let Err(e) = super::pointer::create(instance.into()) {
            log_line(&format!("Glider's on-screen pointer is off: {e}"));
        }

        TASKBAR_CREATED.set(RegisterWindowMessageW(w!("TaskbarCreated")));
        add_icon(window)?;
        let hotkey = RegisterHotKey(
            Some(window),
            HOTKEY_ID,
            MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT,
            VK_SPACE.0 as u32,
        );
        if hotkey.is_err() {
            panel::shortcut_unavailable();
            log_line(&format!(
                "{HOTKEY_LABEL} is taken by another app. Click the tray icon to type."
            ));
        }
        match saved_key::stored() {
            Ok(key) => {
                panel::key_saved(key.is_some());
                if key_needed(key.is_some()) {
                    log_line(saved_key::NEEDED);
                }
            }
            Err(e) => log_line(&e),
        }
        let fast = std::env::var(tray::FAST_VOICE_ENV).map_or_else(
            |_| voice_home().is_some_and(|dir| tray::fast_voice_file(&dir).is_file()),
            |value| matches!(value.to_ascii_lowercase().as_str(), "true" | "yes" | "1" | "on"),
        );
        FAST_VOICE.store(fast, Ordering::SeqCst);
        if fast {
            warm_voice();
        }
        show(window);

        let mut msg = MSG::default();
        while GetMessageW(&mut msg, None, 0, 0).as_bool() {
            // Owner-drawn buttons have no BS_DEFPUSHBUTTON. Submit from
            // the request field only, never while confirming a step.
            if msg.message == WM_KEYDOWN && msg.wParam.0 == 13 && UI.get().is_some_and(|ui| msg.hwnd == ui.request) {
                if msg.lParam.0 & (1 << 30) == 0 {
                    go();
                }
                continue;
            }
            // Enter in the key field saves it; it never submits a request.
            if msg.message == WM_KEYDOWN && msg.wParam.0 == 13 && UI.get().is_some_and(|ui| msg.hwnd == ui.key) {
                if msg.lParam.0 & (1 << 30) == 0 {
                    save_key();
                }
                continue;
            }
            if IsDialogMessageW(window, &msg).as_bool() {
                continue;
            }
            let _ = TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        let _ = UnregisterHotKey(Some(window), HOTKEY_ID);
        remove_icon(window);
    }
    Ok(())
}

fn app_icon() -> HICON {
    // SAFETY: MAKEINTRESOURCEW(101) names the icon group embedded by build.rs.
    // LoadIconW returns a shared handle valid for the life of the process.
    unsafe {
        GetModuleHandleW(None)
            .and_then(|module| LoadIconW(Some(module.into()), PCWSTR(101 as *const u16)))
            .or_else(|_| LoadIconW(None, IDI_APPLICATION))
            .unwrap_or_default()
    }
}

fn icon_data(window: HWND) -> NOTIFYICONDATAW {
    let mut data = NOTIFYICONDATAW {
        cbSize: std::mem::size_of::<NOTIFYICONDATAW>() as u32,
        hWnd: window,
        uID: 1,
        uFlags: NIF_ICON | NIF_MESSAGE | NIF_TIP,
        uCallbackMessage: WM_TRAY,
        hIcon: app_icon(),
        ..Default::default()
    };
    let tip = wide(&format!("Glider ({HOTKEY_LABEL} to ask)"));
    let n = tip.len().min(data.szTip.len()) - 1;
    data.szTip[..n].copy_from_slice(&tip[..n]);
    data
}

fn add_icon(window: HWND) -> Result<(), String> {
    // SAFETY: the struct is fully initialized and sized.
    if unsafe { Shell_NotifyIconW(NIM_ADD, &icon_data(window)) }.as_bool() {
        Ok(())
    } else {
        Err("could not add the tray icon".into())
    }
}

fn remove_icon(window: HWND) {
    // SAFETY: removes the icon this window added.
    unsafe {
        let _ = Shell_NotifyIconW(NIM_DELETE, &icon_data(window));
    }
}

fn show(window: HWND) {
    // SAFETY: windows this thread owns.
    unsafe {
        let _ = ShowWindow(window, SW_SHOWNORMAL);
        let _ = SetForegroundWindow(window);
        if let Some(ui) = UI.get() {
            let _ = SetFocus(Some(ui.request));
            SendMessageW(ui.request, EM_SETSEL, Some(WPARAM(0)), Some(LPARAM(-1)));
        }
    }
}

fn voice_home() -> Option<std::path::PathBuf> {
    std::env::var_os("USERPROFILE")
        .map(std::path::PathBuf::from)
        .filter(|p| p.is_absolute())
}

fn warm_voice() {
    log_line("Fast Voice on. Warming local speech if installed. The microphone stays off until you ask.");
    CANCEL_WARMUP.store(false, Ordering::SeqCst);
    std::thread::spawn(|| {
        // The same locked, owner-verified brain is reused on the first task.
        // No Drive session, recording, screen capture or hosted call.
        let _ = ensure_brain(&CANCEL_WARMUP, |_| {});
    });
}

fn toggle_voice() {
    if RX.with(|rx| rx.borrow().is_some()) || std::env::var_os(tray::FAST_VOICE_ENV).is_some() {
        return;
    }
    let Some(home) = voice_home() else { return };
    let on = !FAST_VOICE.load(Ordering::SeqCst);
    if let Err(err) = tray::set_fast_voice(&home, on) {
        log_line(&format!("Could not save Fast Voice: {err}"));
        return;
    }
    stop_brain();
    FAST_VOICE.store(on, Ordering::SeqCst);
    if on {
        warm_voice();
    } else {
        log_line("Fast Voice off. Standard voice timing restored.");
    }
}

fn tray_menu(window: HWND) {
    // SAFETY: a popup menu created, tracked and destroyed on this thread.
    unsafe {
        let Ok(menu) = CreatePopupMenu() else { return };
        let ask = wide(&format!("Ask Glider…\t{HOTKEY_LABEL}"));
        let _ = AppendMenuW(menu, MF_STRING, MENU_ASK, PCWSTR(ask.as_ptr()));
        let mut flags = MF_STRING;
        if FAST_VOICE.load(Ordering::SeqCst) {
            flags |= MF_CHECKED;
        }
        if RX.with(|rx| rx.borrow().is_some())
            || voice_home().is_none()
            || std::env::var_os(tray::FAST_VOICE_ENV).is_some()
        {
            flags |= MF_GRAYED;
        }
        let _ = AppendMenuW(menu, flags, MENU_FAST, w!("Fast Voice"));
        let _ = AppendMenuW(menu, MF_SEPARATOR, 0, None);
        let _ = AppendMenuW(menu, MF_STRING, MENU_FORGET, w!("Stop sharing and ask me again"));
        let _ = AppendMenuW(menu, MF_STRING, MENU_PRIVACY, w!("Privacy policy"));
        let _ = AppendMenuW(menu, MF_STRING, MENU_REPORT, w!("Report a problem or a bad answer…"));
        let _ = AppendMenuW(menu, MF_SEPARATOR, 0, None);
        let _ = AppendMenuW(menu, MF_STRING, MENU_QUIT, w!("Quit Glider"));
        let mut pt = POINT::default();
        let _ = GetCursorPos(&mut pt);
        // Without this the menu does not close when the user clicks elsewhere.
        let _ = SetForegroundWindow(window);
        let chosen = TrackPopupMenu(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON, pt.x, pt.y, Some(0), window, None);
        let _ = DestroyMenu(menu);
        match chosen.0 as usize {
            MENU_ASK => show(window),
            MENU_FAST => toggle_voice(),
            MENU_FORGET => forget_consent(),
            MENU_PRIVACY => open_page(tray::PRIVACY_URL),
            MENU_REPORT => open_page(tray::REPORT_URL),
            MENU_QUIT => quit(window),
            _ => {}
        }
    }
}

/// Take back the yes to sharing the screen and to Drive; a running task,
/// Live included, stops.
fn forget_consent() {
    DRIVE_OK.set(false);
    stop_task();
    match consent::forget(consent::default_path().as_deref()) {
        Ok(()) => log_line(tray::CONSENT_FORGOTTEN),
        Err(e) => log_line(&e),
    }
}

/// No model to ask yet, as far as the tray can tell without the brain.
fn key_needed(saved: bool) -> bool {
    let home = std::env::var_os("USERPROFILE").filter(|h| !h.is_empty());
    saved_key::needed(
        saved,
        &|name| std::env::var_os(name).is_some_and(|v| !v.is_empty()),
        home.is_some_and(|h| saved_key::has_config(std::path::Path::new(&h))),
    )
}

/// Save in Settings: keep the pasted key and empty the field.
fn save_key() -> bool {
    let Some(ui) = UI.get() else { return false };
    let done = saved_key::clean(&text_of(ui.key)).and_then(|key| credential::write(saved_key::TARGET, &key));
    key_changed(&ui, done, true, saved_key::SAVED)
}

/// A key pasted without a click on Save is saved before Settings closes or
/// a task starts. False: it could not be.
fn save_pasted_key(ui: &Ui) -> bool {
    text_of(ui.key).trim().is_empty() || save_key()
}

/// Remove in Settings: delete the key from this PC.
fn remove_key() {
    let Some(ui) = UI.get() else { return };
    key_changed(&ui, credential::delete(saved_key::TARGET), false, saved_key::REMOVED);
}

fn key_changed(ui: &Ui, done: Result<(), String>, saved: bool, said: &str) -> bool {
    if let Err(e) = done {
        let text = wide(&e);
        // SAFETY: a modal box owned by this thread's window; NUL-terminated
        // text. The log is hidden while Settings is open.
        unsafe {
            MessageBoxW(
                Some(ui.window),
                PCWSTR(text.as_ptr()),
                w!("Glider"),
                MB_ICONWARNING | MB_OK,
            )
        };
        return false;
    }
    // SAFETY: an edit control this thread owns.
    let _ = unsafe { SetWindowTextW(ui.key, w!("")) };
    panel::key_saved(saved);
    // A brain keeps the key it started with: the next request starts a new
    // one. Settings is closed while a task runs, so none is using it.
    stop_brain();
    panel::settings(ui, false);
    log_line(said);
    true
}

/// Open one of the tray's own pages in the browser.
fn open_page(url: &str) {
    let page = wide(url);
    // SAFETY: opens a fixed https address; NUL-terminated text.
    let code = unsafe { ShellExecuteW(None, w!("open"), PCWSTR(page.as_ptr()), None, None, SW_SHOWNORMAL) };
    // Above 32 means it opened (ShellExecute's documented contract).
    if code.0 as usize <= 32 {
        log_line(&format!("Could not open the browser. The page is {url}"));
    }
}

fn log_line(line: &str) {
    let text = LOG.with(|l| {
        let mut l = l.borrow_mut();
        l.push(line);
        l.text()
    });
    // Outside the borrow: setting the text sends notifications to wndproc.
    if let Some(ui) = UI.get() {
        let text = wide(&text);
        // SAFETY: the log edit control this thread owns; text is NUL-terminated.
        unsafe {
            let _ = SetWindowTextW(ui.log, PCWSTR(text.as_ptr()));
            let end = text.len();
            SendMessageW(ui.log, EM_SETSEL, Some(WPARAM(end)), Some(LPARAM(end as isize)));
            SendMessageW(ui.log, EM_SCROLLCARET, None, None);
        }
    }
}

fn text_of(h: HWND) -> String {
    // SAFETY: reads a control this thread owns into a buffer of the right size.
    unsafe {
        let n = GetWindowTextLengthW(h).max(0) as usize;
        let mut buf = vec![0u16; n + 1];
        let got = GetWindowTextW(h, &mut buf).max(0) as usize;
        String::from_utf16_lossy(&buf[..got])
    }
}

/// The picked safety check's `safety_check` value (None: careful).
fn selected_safety(ui: &Ui) -> Option<String> {
    // SAFETY: a combo box this thread owns.
    let index = unsafe { SendMessageW(ui.safety, CB_GETCURSEL, None, None) }.0;
    usize::try_from(index).ok().and_then(tray::safety_check)
}

fn checked(button: HWND) -> bool {
    // SAFETY: a check box this thread owns.
    unsafe { SendMessageW(button, BM_GETCHECK, None, None) }.0 as usize == BST_CHECKED
}

/// The numbers that stay were turned on or off, in Settings or by voice.
fn numbers_kept(on: bool) {
    log_line(tray::keep_numbers_line(on));
    if let Err(e) = crate::kept_safety::keep_numbers(crate::kept_safety::default_path().as_deref(), on) {
        log_line(&e);
    }
}

fn set_running(ui: &Ui, running: bool) {
    // SAFETY: controls this thread owns.
    unsafe {
        let _ = EnableWindow(ui.go, !running);
        let _ = EnableWindow(ui.stop, running);
        let _ = EnableWindow(ui.live, !running || LIVE_ON.get());
        let _ = EnableWindow(ui.settings, !running);
        if running {
            panel::settings(ui, false);
        }
        panel::redraw(ui);
    }
    if running {
        super::pointer::show();
    } else {
        super::pointer::hide();
    }
}

fn stop_task() {
    STOP.with(|s| {
        if let Some(flag) = s.borrow().as_ref() {
            flag.store(true, Ordering::SeqCst);
        }
    });
}

/// Quit now, or once a running task has stopped and let go of its input.
fn quit(window: HWND) {
    if RX.with(|rx| rx.borrow().is_some()) {
        QUITTING.set(true);
        stop_task();
        // A task stuck on a brain that stopped answering ends once its
        // brain is gone. try_lock: a brain still starting holds the slot
        // (Stop cancels that start), and the UI thread must never wait.
        if let Ok(mut slot) = BRAIN.try_lock() {
            if slot.is_some() {
                drop(slot.take());
                log_line("Stopped the brain so the task can end.");
            }
        }
        log_line("Quitting once the task has stopped…");
        return;
    }
    // SAFETY: the window this thread owns; its WM_DESTROY ends the loop.
    unsafe {
        let _ = DestroyWindow(window);
    }
}

fn go() {
    let Some(ui) = UI.get() else { return };
    if RX.with(|rx| rx.borrow().is_some()) {
        log_line("A task is running. Stop it first (Esc twice or the Stop button).");
        return;
    }
    let request = text_of(ui.request);
    if request.trim().is_empty() {
        panel::settings(&ui, false);
        log_line("Type a request first.");
        return;
    }
    let private = text_of(ui.private);
    if !save_pasted_key(&ui) || !allow_drive(&ui) {
        return;
    }
    let args = match tray::request_args(&request, Some(&private), DRIVE_OK.get()) {
        Ok(a) => runner::Args {
            safety_check: selected_safety(&ui),
            ..a
        },
        Err(e) => {
            log_line(&e);
            return;
        }
    };
    log_line("");
    log_line(&format!("> {}", args.text.as_deref().unwrap_or_default()));
    log_line(&crate::disclosure_for(&args, "press Stop in this window"));
    let (tx, rx) = channel();
    let stop = Arc::new(AtomicBool::new(false));
    RX.with(|r| *r.borrow_mut() = Some(rx));
    STOP.with(|s| *s.borrow_mut() = Some(stop.clone()));
    set_running(&ui, true);
    start_driving(ui.window);
    let window = ui.window.0 as isize;
    std::thread::spawn(move || {
        let post = |tx: &Sender<Worker>, m: Worker| {
            let _ = tx.send(m);
            // SAFETY: posting to a window handle; a stale one just fails.
            unsafe {
                let _ = PostMessageW(Some(HWND(window as *mut _)), WM_WORKER, WPARAM(0), LPARAM(0));
            }
        };
        // A panic still ends the task in the window (Go comes back, Quit
        // is not left waiting); the session's Drop has let go of input.
        let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let (url, token, fresh) = ensure_brain(&stop, |line| post(&tx, Worker::Line(line.into())))?;
            if stop.load(Ordering::SeqCst) {
                return Err(STOPPED_EARLY.to_string());
            }
            let args = runner::Args { brain: url, ..args };
            let ask = confirmer(tx.clone(), window);
            let not_told = Cell::new(false);
            let pointer = pointer_sink(tx.clone(), window);
            let result = super::run(
                &args,
                stop.clone(),
                Some(ask),
                Some(consent_gate()),
                token,
                Some(pointer),
                |line| {
                    not_told.set(not_told.get() || tray::brain_not_told(&line));
                    post(&tx, Worker::Line(line))
                },
            );
            after_run(result, fresh, not_told.get(), |line| {
                post(&tx, Worker::Line(line.into()))
            })
        }))
        .unwrap_or_else(|_| Err("the task crashed; nothing more runs for it".into()));
        post(&tx, Worker::Finished(result));
    });
}

const STOPPED_EARLY: &str = "stopped before the session started";

/// A Drive task starts: the window gets out of the way, so the agent's
/// clicks and keys go to the apps it can see. Its log is still there from
/// the tray icon; Esc twice stops everything.
fn start_driving(window: HWND) {
    log_line("Glider is working. Press Esc twice to stop.");
    // SAFETY: the window belongs to this UI thread.
    let _ = unsafe { ShowWindow(window, SW_HIDE) };
}

/// Ask only when a request is actually submitted. Denial cancels it.
fn allow_drive(ui: &Ui) -> bool {
    if DRIVE_OK.get() {
        return true;
    }
    panel::settings(ui, false);
    let text = wide(&tray::drive_consent_text(selected_safety(ui).as_deref()));
    let title = wide(tray::DRIVE_CONSENT_TITLE);
    // SAFETY: a modal dialog owned by this thread's window; NUL-terminated text.
    let yes = unsafe {
        MessageBoxW(
            Some(ui.window),
            PCWSTR(text.as_ptr()),
            PCWSTR(title.as_ptr()),
            MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2,
        )
    } == IDYES;
    DRIVE_OK.set(yes);
    if yes {
        log_line("Drive allowed until Glider quits.");
    } else {
        log_line("Drive was declined. Nothing started.");
    }
    yes
}

/// The consent before the first frame (as `glider-windows` asks in its
/// terminal): a Yes / No box naming who receives the screen. A yes is kept
/// per set of recipients in `~/.glider/client-consent.json`, so it is asked
/// again only when they change. Runs on the worker thread, before anything
/// is captured.
fn consent_gate() -> Gate {
    Gate::new(
        consent::default_path(),
        false,
        Box::new(|question: &str| {
            let text = wide(&tray::consent_question(question));
            let title = wide("Glider: share your screen?");
            // SAFETY: a modal box with NUL-terminated text; no owner window
            // (this is not the window's thread).
            let answer = unsafe {
                MessageBoxW(
                    None,
                    PCWSTR(text.as_ptr()),
                    PCWSTR(title.as_ptr()),
                    MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2 | MB_TOPMOST | MB_SETFOREGROUND,
                )
            };
            Some(if answer == IDYES { "y" } else { "n" }.to_string())
        }),
    )
}

/// The session's confirmer: show the prompt in the window and wait for the
/// click. No answer in time (or the window gone) is a no.
/// The session's pointer events, sent to the UI thread like log lines.
fn pointer_sink(tx: Sender<Worker>, window: isize) -> PointerSink {
    Box::new(move |e: PointerEvent| {
        if tx.send(Worker::Pointer(e)).is_ok() {
            // SAFETY: posting to a window handle; a stale one just fails.
            unsafe {
                let _ = PostMessageW(Some(HWND(window as *mut _)), WM_WORKER, WPARAM(0), LPARAM(0));
            }
        }
    })
}

fn confirmer(tx: Sender<Worker>, window: isize) -> Confirmer {
    Box::new(move |r: &ConfirmRequest| {
        let seconds = tray::confirm_seconds(r.countdown_s);
        let (reply, answer) = channel();
        let shown = tx.send(Worker::Confirm {
            summary: r.summary.clone(),
            seconds,
            reply,
        });
        if shown.is_err() {
            return false;
        }
        // SAFETY: posting to a window handle; a stale one just fails.
        unsafe {
            let _ = PostMessageW(Some(HWND(window as *mut _)), WM_WORKER, WPARAM(0), LPARAM(0));
        }
        // The window answers no at the deadline; this is the backstop.
        answer.recv_timeout(Duration::from_secs(seconds + 2)).unwrap_or(false)
    })
}

/// Show the confirmation row over other apps, without taking focus.
fn ask_user(summary: String, seconds: u64, reply: Sender<bool>) {
    let Some(ui) = UI.get() else {
        let _ = reply.send(false);
        return;
    };
    answer(None); // a new question replaces an old one, which gets a no
    let now = Instant::now();
    PENDING.with(|p| {
        *p.borrow_mut() = Some(Pending {
            reply,
            // SAFETY: a plain read.
            front: unsafe { GetForegroundWindow() }.0 as isize,
            escapes: super::monitor::escape_count(),
            summary: summary.clone(),
            shown: now,
            deadline: now + Duration::from_secs(seconds),
        })
    });
    log_line(&format!("Glider asks before: {summary}"));
    update_prompt();
    if PENDING.with(|p| p.borrow().is_none()) {
        return;
    }
    panel::confirm(&ui, true);
    show_passive(ui.window);
    // SAFETY: this window and its timer belong to the UI thread.
    unsafe {
        if SetTimer(Some(ui.window), TIMER_CONFIRM, 250, None) == 0 {
            answer(None);
        }
    }
}

/// The countdown text; at the deadline, the answer is no.
fn update_prompt() {
    let left = PENDING.with(|p| {
        p.borrow().as_ref().map(|p| {
            let left = p.deadline.saturating_duration_since(Instant::now());
            (p.summary.clone(), left)
        })
    });
    let Some((summary, left)) = left else { return };
    // The session reads no input while it waits for this answer, so Esc
    // (the start of Esc twice) answers no here. The mouse cannot: it is
    // how Allow is reached.
    let escaped = PENDING.with(|p| {
        p.borrow()
            .as_ref()
            .is_some_and(|p| super::monitor::escape_count() > p.escapes)
    });
    if escaped {
        answer(None);
        log_line(&format!("Esc pressed, declined: {summary}"));
        return;
    }
    if left.is_zero() {
        answer(None);
        log_line(&format!("No answer in time, declined: {summary}"));
        return;
    }
    if let Some(ui) = UI.get() {
        let text = wide(&tray::confirm_label(&summary, left.as_secs() + 1));
        // SAFETY: a static control this thread owns; the text is NUL-terminated.
        unsafe {
            let _ = SetWindowTextW(ui.prompt, PCWSTR(text.as_ptr()));
        }
    }
}

/// Answer the confirmation on screen (None: drop it with a no, silently)
/// and hide the row.
fn answer(yes: Option<bool>) {
    let Some(p) = PENDING.with(|p| p.borrow_mut().take()) else {
        return;
    };
    let approved = yes == Some(true);
    // Out of the way first: the step runs as soon as the reply is sent,
    // and Drive refuses to type into this window.
    if let Some(ui) = UI.get() {
        // SAFETY: a window this thread owns; the other is only brought
        // forward (this process is in front, so Windows allows it).
        unsafe {
            let _ = ShowWindow(ui.window, SW_HIDE);
            let front = HWND(p.front as *mut _);
            if front != ui.window && !front.0.is_null() {
                let _ = SetForegroundWindow(front);
            }
        }
    }
    let _ = p.reply.send(approved);
    if let Some(ui) = UI.get() {
        // SAFETY: controls and a timer of a window this thread owns.
        unsafe {
            let _ = KillTimer(Some(ui.window), TIMER_CONFIRM);
        }
        panel::confirm(&ui, false);
    }
    match yes {
        Some(true) => log_line(&format!("Allowed: {}", p.summary)),
        Some(false) => log_line(&format!("Declined: {}", p.summary)),
        None => {}
    }
}

/// Allow counts only once the prompt has been up for a moment, so a click
/// aimed at something else never approves a step nobody read.
fn allow_clicked() {
    let armed = PENDING.with(|p| {
        p.borrow()
            .as_ref()
            .is_some_and(|p| p.shown.elapsed() >= Duration::from_millis(tray::CONFIRM_ARM_MS))
    });
    if armed {
        answer(Some(true));
    }
}

/// The brain for the next task, as `glider-windows` gets it
/// (`brain::ensure`), but kept for the tray's whole run: the one this tray
/// started while it still runs; else, when nothing listens at the brain
/// address, a new one with a fresh owner token, so the brain proves itself
/// and grants the tray what only its owner gets (Drive) with no config file.
/// A Glider brain someone else runs is used as it is, unverified.
/// Returns where to connect, the token to prove (None: unverified), and
/// whether this call started the brain.
fn ensure_brain(stop: &AtomicBool, say: impl Fn(&str)) -> Result<(String, Option<String>, bool), String> {
    let mut slot = BRAIN.lock().unwrap_or_else(|e| e.into_inner());
    if stop.load(Ordering::SeqCst) {
        return Err(STOPPED_EARLY.to_string());
    }
    if let Some(b) = slot.as_mut() {
        match b.started.exited() {
            None => return Ok((b.url.clone(), Some(b.token.clone()), false)),
            Some(why) => {
                say(&why);
                *slot = None;
            }
        }
    }
    let unverified = || (DEFAULT_BRAIN_URL.to_string(), None, false);
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let Some(python) = tray::brain_python(brain::bundled_python(&exe), std::env::var_os(tray::PYTHON_ENV)) else {
        say(tray::NO_BRAIN_PYTHON);
        return Ok(unverified());
    };
    let asked = glider_client_core::transport::loopback_addr(DEFAULT_BRAIN_URL)?;
    match owner::place(asked, &|a| owner::listener(a, Duration::from_secs(1)))? {
        Place::Use(_) => {
            say(tray::UNVERIFIED_BRAIN);
            Ok(unverified())
        }
        Place::Start { addr, moved } => {
            if let Some(note) = moved {
                say(&note);
            }
            let key = saved_key::stored()?;
            if key_needed(key.is_some()) {
                return Err(saved_key::NEEDED.into());
            }
            say(&format!(
                "Starting the Glider brain ({}). It stops when you quit Glider.",
                python.display()
            ));
            let token = owner::random_hex()?;
            let mut cmd = brain::command(&python, addr, &token);
            if FAST_VOICE.load(Ordering::SeqCst) {
                cmd.env(tray::FAST_VOICE_ENV, "1");
            }
            saved_key::give(&mut cmd, key.as_deref());
            cmd.creation_flags(CREATE_NO_WINDOW);
            let started = StartedBrain::start_until(cmd, addr, brain::START_WAIT, &|| stop.load(Ordering::SeqCst))
                .map_err(|e| {
                    if e == brain::CANCELLED {
                        STOPPED_EARLY.to_string()
                    } else {
                        e
                    }
                })?;
            for note in started.notes() {
                say(&format!("brain: {note}"));
            }
            let url = owner::url(addr);
            *slot = Some(TrayBrain {
                started,
                url: url.clone(),
                token: token.clone(),
            });
            Ok((url, Some(token), true))
        }
    }
}

/// A task's outcome, with the brain's own output when the brain this tray
/// started has died. A brain that stopped answering is stopped too, since
/// it would fail every later task the same way: it took nothing for a while
/// (the run's error, or a stop it could not be told about, `not_told`), or
/// a session got no handshake from a brain this task did not just start
/// (`fresh`: one still loading gets the benefit of the doubt). The next
/// task starts a new one.
fn after_run(result: Result<(), String>, fresh: bool, not_told: bool, say: impl Fn(&str)) -> Result<(), String> {
    let mut slot = BRAIN.lock().unwrap_or_else(|e| e.into_inner());
    let Some(b) = slot.as_mut() else { return result };
    if let Some(why) = b.started.exited() {
        drop(slot.take());
        return result.map_err(|e| format!("{e}\n{why}"));
    }
    let stuck = not_told || result.as_ref().err().is_some_and(|e| tray::brain_is_stuck(e, fresh));
    if !stuck {
        return result;
    }
    let brain = slot.take();
    drop(slot);
    drop(brain);
    if result.is_ok() {
        say(tray::STUCK_BRAIN_STOPPED);
    }
    result.map_err(|e| format!("{e}\n{}", tray::STUCK_BRAIN_STOPPED))
}

/// Quit: stop the brain this tray started (it would also exit on its own
/// once the tray's end closes its stdin).
fn stop_brain() {
    CANCEL_WARMUP.store(true, Ordering::SeqCst);
    let brain = BRAIN.lock().unwrap_or_else(|e| e.into_inner()).take();
    drop(brain);
}

/// The task is over: Go comes back, Stop goes away, the window stops
/// floating over other apps.
fn end_task() {
    answer(None);
    LIVE_ON.set(false);
    LIVE_OFF.with(|o| *o.borrow_mut() = None);
    if let Some(ui) = UI.get() {
        set_live_label(&ui, false);
    }
    RX.with(|r| *r.borrow_mut() = None);
    STOP.with(|s| *s.borrow_mut() = None);
    if let Some(ui) = UI.get() {
        set_running(&ui, false);
        // SAFETY: a window this thread owns; no activation, no move.
        unsafe {
            let _ = SetWindowPos(
                ui.window,
                Some(HWND_NOTOPMOST),
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            );
        }
    }
}

const LIVE_START_LABEL: &str = "Live voice";
const LIVE_STOP_LABEL: &str = "End voice";

fn set_live_label(ui: &Ui, on: bool) {
    let text = wide(if on { LIVE_STOP_LABEL } else { LIVE_START_LABEL });
    // SAFETY: a button this thread owns; NUL-terminated text.
    unsafe {
        let _ = SetWindowTextW(ui.live, PCWSTR(text.as_ptr()));
    }
}

/// The Live button: turn Live off when it is on; otherwise, once the user
/// says yes, turn it on: the brain's Live model hears the microphone and
/// watches the screen (or the Private app) until it is turned off.
fn live_clicked() {
    let Some(ui) = UI.get() else { return };
    if LIVE_ON.get() {
        LIVE_OFF.with(|o| {
            if let Some(off) = o.borrow().as_ref() {
                off.store(true, Ordering::SeqCst);
            }
        });
        log_line("Turning Live off…");
        return;
    }
    if RX.with(|rx| rx.borrow().is_some()) {
        log_line("A task is running. Stop it first (Esc twice or the Stop button).");
        return;
    }
    let private = text_of(ui.private);
    if !save_pasted_key(&ui) || !allow_drive(&ui) {
        return;
    }
    let args = match tray::live_args(Some(&private), DRIVE_OK.get()) {
        Ok(a) => runner::Args {
            safety_check: selected_safety(&ui),
            keep_numbers: checked(ui.keep_numbers),
            ..a
        },
        Err(e) => {
            log_line(&e);
            return;
        }
    };
    let text = wide(tray::LIVE_CONSENT_TEXT);
    let title = wide(tray::LIVE_CONSENT_TITLE);
    // SAFETY: a modal dialog owned by this thread's window; NUL-terminated text.
    let yes = unsafe {
        MessageBoxW(
            Some(ui.window),
            PCWSTR(text.as_ptr()),
            PCWSTR(title.as_ptr()),
            MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2,
        )
    } == IDYES;
    if !yes {
        log_line("Live stays off.");
        return;
    }
    log_line("");
    log_line("Live: starting…");
    log_line(&crate::disclosure_for(&args, "press Stop in this window"));
    log_line(tray::LIVE_DISCLOSURE);
    let (tx, rx) = channel();
    let stop = Arc::new(AtomicBool::new(false));
    let off = Arc::new(AtomicBool::new(false));
    RX.with(|r| *r.borrow_mut() = Some(rx));
    STOP.with(|s| *s.borrow_mut() = Some(stop.clone()));
    LIVE_OFF.with(|o| *o.borrow_mut() = Some(off.clone()));
    LIVE_ON.set(true);
    set_running(&ui, true);
    set_live_label(&ui, true);
    start_driving(ui.window);
    let window = ui.window.0 as isize;
    std::thread::spawn(move || {
        let post = |tx: &Sender<Worker>, m: Worker| {
            let _ = tx.send(m);
            // SAFETY: posting to a window handle; a stale one just fails.
            unsafe {
                let _ = PostMessageW(Some(HWND(window as *mut _)), WM_WORKER, WPARAM(0), LPARAM(0));
            }
        };
        let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let (url, token, fresh) = ensure_brain(&stop, |line| post(&tx, Worker::Line(line.into())))?;
            if stop.load(Ordering::SeqCst) || off.load(Ordering::SeqCst) {
                return Err(STOPPED_EARLY.to_string());
            }
            let args = runner::Args { brain: url, ..args };
            let (mic_tx, mic_rx) = channel();
            let recorder_off = off.clone();
            std::thread::spawn(move || record_live(mic_tx, recorder_off));
            // The recorder ends when this closure is dropped (the run ended).
            let mic = || match mic_rx.try_recv() {
                Ok(MicMsg::Read(r)) => r,
                Ok(_) | Err(TryRecvError::Empty) => MicRead::Waiting,
                Err(TryRecvError::Disconnected) => MicRead::Failed("the recording stopped".into()),
            };
            let ask = confirmer(tx.clone(), window);
            let not_told = Cell::new(false);
            let result = super::run_live(
                &args,
                stop.clone(),
                Some(ask),
                Some(consent_gate()),
                token,
                Some(pointer_sink(tx.clone(), window)),
                mic,
                |line| {
                    not_told.set(not_told.get() || tray::brain_not_told(&line));
                    post(&tx, Worker::Line(line))
                },
            );
            after_run(result, fresh, not_told.get(), |line| {
                post(&tx, Worker::Line(line.into()))
            })
        }))
        .unwrap_or_else(|_| Err("Live crashed; it is off".into()));
        post(&tx, Worker::Finished(result));
    });
}

/// Live's recording thread: hand over microphone chunks until `off` is set
/// (then the tail and [`MicRead::Released`]) or the run is gone.
fn record_live(tx: Sender<MicMsg>, off: Arc<AtomicBool>) {
    let fail = |e: String| {
        let _ = tx.send(MicMsg::Read(MicRead::Failed(e)));
    };
    if let Err(e) = super::init() {
        return fail(e);
    }
    let mut mic = match Mic::open() {
        Ok(m) => m,
        Err(e) => return fail(e),
    };
    let mut chunker = Chunker::new(FAST_VOICE.load(Ordering::SeqCst));
    loop {
        if off.load(Ordering::SeqCst) {
            if let Some(tail) = chunker.flush() {
                let _ = tx.send(MicMsg::Read(MicRead::Chunk(tail)));
            }
            let _ = tx.send(MicMsg::Read(MicRead::Released));
            return;
        }
        let pcm = match mic.read() {
            Ok(p) => p,
            Err(e) => return fail(e),
        };
        for c in chunker.push(&pcm) {
            if tx.send(MicMsg::Read(MicRead::Chunk(c))).is_err() {
                return;
            }
        }
        std::thread::sleep(Duration::from_millis(10));
    }
}

/// The talk shortcut went down: record while it is held, then run the
/// request by voice. A tap opens the Ask window instead. The window shows
/// without taking focus from the app the user is talking about.
fn talk() {
    let Some(ui) = UI.get() else { return };
    if LIVE_ON.get() {
        show(ui.window);
        log_line("Live voice is on. Speak normally or click End voice.");
        return;
    }
    if RX.with(|rx| rx.borrow().is_some()) {
        log_line("A task is running. Stop it first (Esc twice or the Stop button).");
        return;
    }
    show_passive(ui.window);
    let (tx, rx) = channel();
    let stop = Arc::new(AtomicBool::new(false));
    RX.with(|r| *r.borrow_mut() = Some(rx));
    STOP.with(|s| *s.borrow_mut() = Some(stop.clone()));
    set_running(&ui, true);
    // The window stays up while you talk; it hides when you let go.
    let window = ui.window.0 as isize;
    std::thread::spawn(move || {
        let post = |tx: &Sender<Worker>, m: Worker| {
            let _ = tx.send(m);
            // SAFETY: posting to a window handle; a stale one just fails.
            unsafe {
                let _ = PostMessageW(Some(HWND(window as *mut _)), WM_WORKER, WPARAM(0), LPARAM(0));
            }
        };
        let (mic_tx, mic_rx) = channel();
        std::thread::spawn(move || record(mic_tx));
        match mic_rx.recv_timeout(Duration::from_secs(5)) {
            Ok(MicMsg::Held) => {}
            Ok(MicMsg::Tapped) => return post(&tx, Worker::Tapped),
            // No microphone: the shortcut still opens the window for typing.
            Ok(MicMsg::Read(MicRead::Failed(e))) => {
                post(&tx, Worker::Line(format!("Voice is off: {e}")));
                return post(&tx, Worker::Tapped);
            }
            _ => return post(&tx, Worker::Finished(Err("the microphone did not start".into()))),
        }
        // Audio stays local until the user approves Drive. The recording
        // thread buffers the first phrase while the question is visible.
        let (reply, wait) = channel();
        post(&tx, Worker::Voice(reply));
        let Ok(Some(args)) = wait.recv() else {
            return post(&tx, Worker::Tapped);
        };
        post(&tx, Worker::Line(String::new()));
        post(
            &tx,
            Worker::Line(format!("Listening… let go of {HOTKEY_LABEL} when you are done.")),
        );
        post(
            &tx,
            Worker::Line(crate::disclosure_for(&args, "press Stop in this window")),
        );
        post(&tx, Worker::Line(tray::VOICE_DISCLOSURE.into()));
        let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let (url, token, fresh) = ensure_brain(&stop, |line| post(&tx, Worker::Line(line.into())))?;
            if stop.load(Ordering::SeqCst) {
                return Err(STOPPED_EARLY.to_string());
            }
            let args = runner::Args { brain: url, ..args };
            let mic = || match mic_rx.try_recv() {
                Ok(MicMsg::Read(MicRead::Released)) => {
                    post(&tx, Worker::Released);
                    MicRead::Released
                }
                Ok(MicMsg::Read(r)) => r,
                Ok(MicMsg::Note(line)) => {
                    post(&tx, Worker::Line(line));
                    MicRead::Waiting
                }
                Ok(_) | Err(TryRecvError::Empty) => MicRead::Waiting,
                Err(TryRecvError::Disconnected) => MicRead::Failed("the recording stopped".into()),
            };
            let ask = confirmer(tx.clone(), window);
            let not_told = Cell::new(false);
            let result = super::run_voice(
                &args,
                stop.clone(),
                Some(ask),
                Some(consent_gate()),
                token,
                Some(pointer_sink(tx.clone(), window)),
                mic,
                |line| {
                    not_told.set(not_told.get() || tray::brain_not_told(&line));
                    post(&tx, Worker::Line(line))
                },
            );
            after_run(result, fresh, not_told.get(), |line| {
                post(&tx, Worker::Line(line.into()))
            })
        }))
        .unwrap_or_else(|_| Err("the task crashed; nothing more runs for it".into()));
        post(&tx, Worker::Finished(result));
    });
}

/// Ctrl and Space are both still down (the talk shortcut is held).
fn talk_keys_down() -> bool {
    // SAFETY: reads the global key state; no side effects.
    unsafe { GetAsyncKeyState(VK_SPACE.0 as i32) < 0 && GetAsyncKeyState(VK_CONTROL.0 as i32) < 0 }
}

/// The recording thread: open the microphone at once, decide tap or hold at
/// [`TAP_MS`], then hand over microphone chunks until the keys are let go. Stops
/// when the voice worker is gone (its session ended).
fn record(tx: Sender<MicMsg>) {
    let fail = |tx: &Sender<MicMsg>, e: String| {
        let _ = tx.send(MicMsg::Read(MicRead::Failed(e)));
    };
    if let Err(e) = super::init() {
        return fail(&tx, e);
    }
    let mut mic = match Mic::open() {
        Ok(m) => m,
        Err(e) => return fail(&tx, e),
    };
    let start = Instant::now();
    let tap = Duration::from_millis(TAP_MS);
    let mut chunker = Chunker::new(FAST_VOICE.load(Ordering::SeqCst));
    let mut early = Vec::new();
    let mut held = false;
    let mut bytes = 0usize;
    loop {
        let pcm = match mic.read() {
            Ok(p) => p,
            Err(e) => return fail(&tx, e),
        };
        bytes += pcm.len();
        let chunks = chunker.push(&pcm);
        let down = talk_keys_down();
        if held {
            for c in chunks {
                if tx.send(MicMsg::Read(MicRead::Chunk(c))).is_err() {
                    return;
                }
            }
        } else {
            early.extend(chunks);
            if !down && start.elapsed() < tap {
                let _ = tx.send(MicMsg::Tapped);
                return;
            }
            if start.elapsed() >= tap {
                held = true;
                let _ = tx.send(MicMsg::Held);
                for c in early.drain(..) {
                    let _ = tx.send(MicMsg::Read(MicRead::Chunk(c)));
                }
            }
        }
        if held && !down {
            // Both measured here, at release: they match when Windows really
            // delivers 24 kHz.
            let _ = tx.send(MicMsg::Note(tray::recorded_line(bytes, start.elapsed())));
            if let Some(tail) = chunker.flush() {
                let _ = tx.send(MicMsg::Read(MicRead::Chunk(tail)));
            }
            let _ = tx.send(MicMsg::Read(MicRead::Released));
            return;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
}

/// Show the window over other apps without taking focus from them.
fn show_passive(window: HWND) {
    // SAFETY: a window this thread owns.
    unsafe {
        let _ = SetWindowPos(
            window,
            Some(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
        );
    }
}

fn drain_worker() {
    let messages: Vec<Worker> = RX.with(|rx| match rx.borrow().as_ref() {
        Some(rx) => rx.try_iter().collect(),
        None => Vec::new(),
    });
    for m in messages {
        match m {
            Worker::Line(line) => {
                if tray::is_user_stop(&line) {
                    USER_STOPPED.set(true);
                }
                log_line(&line)
            }
            Worker::Confirm {
                summary,
                seconds,
                reply,
            } => ask_user(summary, seconds, reply),
            Worker::Pointer(PointerEvent::KeepNumbers(on)) => {
                if let Some(ui) = UI.get() {
                    let state = if on { BST_CHECKED } else { 0 };
                    // SAFETY: a check box this thread owns.
                    unsafe { SendMessageW(ui.keep_numbers, BM_SETCHECK, Some(WPARAM(state)), None) };
                }
                numbers_kept(on);
            }
            Worker::Pointer(e) => super::pointer::event(e),
            Worker::Voice(reply) => {
                let args = UI.get().and_then(|ui| {
                    if QUITTING.get()
                        || STOP.with(|s| s.borrow().as_ref().is_none_or(|flag| flag.load(Ordering::SeqCst)))
                        || !allow_drive(&ui)
                    {
                        return None;
                    }
                    match tray::voice_args(Some(&text_of(ui.private)), DRIVE_OK.get()) {
                        Ok(mut a) => {
                            a.safety_check = selected_safety(&ui);
                            Some(a)
                        }
                        Err(e) => {
                            log_line(&e);
                            None
                        }
                    }
                });
                let _ = reply.send(args);
            }
            Worker::Released => {
                if let Some(ui) = UI.get() {
                    start_driving(ui.window);
                }
            }
            Worker::Tapped => {
                end_task();
                if let Some(ui) = UI.get() {
                    if QUITTING.get() {
                        quit(ui.window);
                    } else {
                        show(ui.window);
                    }
                }
            }
            Worker::Finished(result) => {
                log_line(&tray::outcome_line(&result, USER_STOPPED.replace(false)));
                end_task();
                if let Some(ui) = UI.get() {
                    if QUITTING.get() {
                        quit(ui.window);
                    } else if result.is_err_and(|e| e == saved_key::NEEDED) {
                        show(ui.window);
                        panel::settings(&ui, true);
                    }
                }
            }
        }
    }
}

extern "system" fn wndproc(window: HWND, msg: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    // SAFETY: the window procedure of a window this thread owns.
    unsafe {
        match msg {
            WM_PAINT | WM_PRINTCLIENT | WM_DRAWITEM | WM_ERASEBKGND | WM_CTLCOLORSTATIC | WM_CTLCOLOREDIT
            | WM_CTLCOLORBTN | WM_DPICHANGED => panel::message(window, msg, wparam, lparam),
            WM_COMMAND => {
                match (wparam.0 & 0xFFFF) as i32 {
                    ID_PRIVATE if (wparam.0 >> 16) as u32 == EN_CHANGE => {
                        if let Some(ui) = UI.get() {
                            panel::redraw(&ui);
                        }
                    }
                    ID_GO => go(),
                    ID_ALLOW => allow_clicked(),
                    ID_DENY => answer(Some(false)),
                    ID_LIVE => live_clicked(),
                    ID_SETTINGS => {
                        if let Some(ui) = UI.get() {
                            let open = panel::settings_open();
                            if !open || save_pasted_key(&ui) {
                                panel::settings(&ui, !open);
                            }
                        }
                    }
                    ID_KEY_SAVE => {
                        save_key();
                    }
                    ID_KEY_REMOVE => remove_key(),
                    ID_KEY_PAGE => open_page(saved_key::KEY_PAGE_URL),
                    ID_SHOW_POINTER if ((wparam.0 >> 16) & 0xFFFF) as u32 == BN_CLICKED => {
                        if let Some(ui) = UI.get() {
                            let on = checked(ui.show_pointer);
                            let running = RX.with(|rx| rx.borrow().is_some());
                            super::pointer::set_enabled(on, running);
                        }
                    }
                    ID_KEEP_NUMBERS if ((wparam.0 >> 16) & 0xFFFF) as u32 == BN_CLICKED => {
                        if let Some(ui) = UI.get() {
                            numbers_kept(checked(ui.keep_numbers));
                        }
                    }
                    ID_SAFETY if ((wparam.0 >> 16) & 0xFFFF) as u32 == CBN_SELCHANGE => {
                        if let Some(ui) = UI.get() {
                            let index = SendMessageW(ui.safety, CB_GETCURSEL, None, None).0;
                            if let Some((index, (_, _, said))) = usize::try_from(index)
                                .ok()
                                .and_then(|i| Some((i, tray::SAFETY_CHOICES.get(i)?)))
                            {
                                panel::redraw(&ui);
                                log_line(said);
                                if let Err(e) =
                                    crate::kept_safety::keep(crate::kept_safety::default_path().as_deref(), index)
                                {
                                    log_line(&e);
                                }
                                if RX.with(|rx| rx.borrow().is_some()) {
                                    log_line("It applies from the next request (or the next time Live starts).");
                                }
                            }
                        }
                    }
                    ID_STOP => {
                        answer(Some(false));
                        stop_task();
                        log_line("Stopping…");
                    }
                    ID_CANCEL if PENDING.with(|p| p.borrow().is_some()) => answer(Some(false)),
                    ID_CANCEL => {
                        let _ = ShowWindow(window, SW_HIDE);
                    }
                    _ => {}
                }
                LRESULT(0)
            }
            WM_SHOW_ASK => {
                show(window);
                LRESULT(0)
            }
            WM_HOTKEY
                if wparam.0 as i32 == HOTKEY_ID
                    && windows::Win32::UI::Input::KeyboardAndMouse::IsWindowEnabled(window).as_bool() =>
            {
                talk();
                LRESULT(0)
            }
            WM_TRAY => {
                match (lparam.0 as u32) & 0xFFFF {
                    WM_LBUTTONUP => show(window),
                    WM_RBUTTONUP | WM_CONTEXTMENU => tray_menu(window),
                    _ => {}
                }
                LRESULT(0)
            }
            WM_WORKER => {
                drain_worker();
                LRESULT(0)
            }
            WM_TIMER if wparam.0 == TIMER_CONFIRM => {
                update_prompt();
                LRESULT(0)
            }
            WM_CLOSE => {
                // Closing the window keeps Glider in the tray.
                let _ = ShowWindow(window, SW_HIDE);
                LRESULT(0)
            }
            WM_DESTROY => {
                panel::dispose();
                stop_brain();
                PostQuitMessage(0);
                LRESULT(0)
            }
            m if m != 0 && m == TASKBAR_CREATED.get() => {
                // Explorer restarted: put the icon back.
                let _ = add_icon(window);
                LRESULT(0)
            }
            _ => DefWindowProcW(window, msg, wparam, lparam),
        }
    }
}

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}
