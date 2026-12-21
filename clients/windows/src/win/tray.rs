//! The tray app's Win32 side: a notification-area icon, the talk shortcut
//! (RegisterHotKey), and the Ask window (request, mode, optional Private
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
use glider_client_core::protocol::Mode;
use glider_client_core::runner::{self, MicRead};
use glider_client_core::session::{Confirmer, PointerEvent, PointerSink};
use windows::Win32::Foundation::{HWND, LPARAM, LRESULT, POINT, WPARAM};
use windows::Win32::Graphics::Gdi::{COLOR_BTNFACE, DEFAULT_GUI_FONT, GetStockObject, GetSysColorBrush};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::HiDpi::{AdjustWindowRectExForDpi, GetDpiForWindow};
use windows::Win32::UI::Input::KeyboardAndMouse::{
    EnableWindow, GetAsyncKeyState, MOD_CONTROL, MOD_NOREPEAT, MOD_SHIFT, RegisterHotKey, SetFocus, UnregisterHotKey,
    VK_CONTROL, VK_SPACE,
};
use windows::Win32::UI::Shell::{
    NIF_ICON, NIF_MESSAGE, NIF_TIP, NIM_ADD, NIM_DELETE, NOTIFYICONDATAW, Shell_NotifyIconW,
};
use windows::Win32::UI::WindowsAndMessaging::*;
use windows::core::{PCWSTR, w};

use super::mic::Mic;
use crate::brain::{self, StartedBrain};
use crate::tray::{self, Chunker, HOTKEY_LABEL, Log, MODES, TAP_MS};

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
const ID_ADVANCED: i32 = 108;
const ADVANCED_SHOW: &str = "Advanced \u{25BE}";
const ADVANCED_HIDE: &str = "Advanced \u{25B4}";
/// Background: acts inside the app without the user's mouse (as Skydive).
const DEFAULT_MODE: usize = 1;
const ID_MODE: i32 = 110; // + index into MODES
const ID_ALLOW: i32 = 120;
const ID_DENY: i32 = 121;
const TIMER_CONFIRM: usize = 2;
// Static control style (CommCtrl's SS_ENDELLIPSIS): "…" for a long summary.
const SS_ENDELLIPSIS: u32 = 0x4000;

const MENU_ASK: usize = 1;
const MENU_QUIT: usize = 2;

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

/// What the worker thread reports.
enum Worker {
    Line(String),
    /// The talk shortcut was only tapped: open the Ask window instead.
    Tapped,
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
    modes: [HWND; MODES.len()],
    /// The Advanced button, and what it shows: the modes, the app box and
    /// the safety check (labels included).
    advanced: HWND,
    extras: [HWND; MODES.len() + 4],
    prompt: HWND,
    allow: HWND,
    deny: HWND,
}

thread_local! {
    /// The app the user was in last (its executable's name), for Background
    /// with no app named: Glider works there. Never Glider's own window
    /// or the taskbar, desktop or Start.
    static LAST_APP: RefCell<Option<String>> = const { RefCell::new(None) };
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
    /// The running task drives: the window stays out of the way.
    static DRIVING: Cell<bool> = const { Cell::new(false) };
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
            hbrBackground: GetSysColorBrush(COLOR_BTNFACE),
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
            WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX,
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
        build_controls(window, instance.into())?;
        if let Err(e) = super::pointer::create(instance.into()) {
            log_line(&format!("Glider's on-screen pointer is off: {e}"));
        }
        watch_foreground();

        TASKBAR_CREATED.set(RegisterWindowMessageW(w!("TaskbarCreated")));
        add_icon(window)?;
        let hotkey = RegisterHotKey(
            Some(window),
            HOTKEY_ID,
            MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT,
            VK_SPACE.0 as u32,
        );
        log_line(&if hotkey.is_ok() {
            format!(
                "Hold {HOTKEY_LABEL} anywhere and speak; let go when you are done. Tap it, or click the tray icon, to type."
            )
        } else {
            format!("{HOTKEY_LABEL} is taken by another app. Click the Glider tray icon to ask.")
        });
        log_line("Esc twice stops a running task in every mode.");
        show(window);

        let mut msg = MSG::default();
        while GetMessageW(&mut msg, None, 0, 0).as_bool() {
            // Tab between controls, Enter for Go, Esc to hide.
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

/// Lay out the Ask window's controls at the window's DPI, then size it.
unsafe fn build_controls(window: HWND, instance: windows::Win32::Foundation::HINSTANCE) -> Result<(), String> {
    // SAFETY (whole fn): child windows of a window this thread owns.
    unsafe {
        let dpi = GetDpiForWindow(window).max(96) as i32;
        let s = |v: i32| v * dpi / 96;
        let font = GetStockObject(DEFAULT_GUI_FONT);
        let child = |class: PCWSTR, text: &str, style: u32, id: i32, x: i32, y: i32, cx: i32, cy: i32| {
            let text = wide(text);
            let h = CreateWindowExW(
                if class == w!("EDIT") {
                    WS_EX_CLIENTEDGE
                } else {
                    WINDOW_EX_STYLE::default()
                },
                class,
                PCWSTR(text.as_ptr()),
                WS_CHILD | WS_VISIBLE | WINDOW_STYLE(style),
                s(x),
                s(y),
                s(cx),
                s(cy),
                Some(window),
                Some(HMENU(id as usize as *mut _)),
                Some(instance),
                None,
            )
            .map_err(|e| format!("CreateWindowExW: {e}"))?;
            SendMessageW(h, WM_SETFONT, Some(WPARAM(font.0 as usize)), Some(LPARAM(1)));
            Ok::<HWND, String>(h)
        };
        let tab = WS_TABSTOP.0;
        let label = format!("Hold {HOTKEY_LABEL} and speak, or type here (a tap opens this window)");
        child(w!("STATIC"), &label, 0, -1, 12, 10, 520, 18)?;
        let request = child(w!("EDIT"), "", tab | ES_AUTOHSCROLL as u32, ID_REQUEST, 12, 30, 430, 24)?;
        let go = child(
            w!("BUTTON"),
            "Go",
            tab | BS_DEFPUSHBUTTON as u32,
            ID_GO,
            452,
            30,
            80,
            24,
        )?;
        // The confirmation row, hidden until the brain asks. No tab stops and
        // not the default button: only a click answers, never a typed key.
        let prompt = child(w!("STATIC"), "", SS_ENDELLIPSIS, -1, 12, 68, 384, 20)?;
        let allow = child(w!("BUTTON"), "Allow", 0, ID_ALLOW, 402, 64, 60, 26)?;
        let deny = child(w!("BUTTON"), "No", 0, ID_DENY, 468, 64, 64, 26)?;
        for h in [prompt, allow, deny] {
            let _ = ShowWindow(h, SW_HIDE);
        }
        let log = child(
            w!("EDIT"),
            "",
            (ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL) as u32 | WS_VSCROLL.0,
            ID_LOG,
            12,
            96,
            520,
            190,
        )?;
        let live = child(w!("BUTTON"), LIVE_START_LABEL, tab, ID_LIVE, 12, 294, 120, 26)?;
        let stop = child(w!("BUTTON"), "Stop (Esc twice)", tab, ID_STOP, 412, 294, 120, 26)?;
        let _ = EnableWindow(stop, false);
        let show_pointer = child(
            w!("BUTTON"),
            "Show Glider's pointer and drawings",
            tab | WS_GROUP.0 | BS_AUTOCHECKBOX as u32,
            ID_SHOW_POINTER,
            12,
            330,
            300,
            20,
        )?;
        SendMessageW(show_pointer, BM_SETCHECK, Some(WPARAM(BST_CHECKED)), None);
        let advanced = child(w!("BUTTON"), ADVANCED_SHOW, tab, ID_ADVANCED, 412, 326, 120, 26)?;

        // Advanced, hidden until asked for: the mode, the app, the safety check.
        let mut modes = [HWND::default(); MODES.len()];
        for (i, (_, name)) in MODES.iter().enumerate() {
            let group = if i == 0 { WS_GROUP.0 | tab } else { 0 };
            modes[i] = child(
                w!("BUTTON"),
                name,
                group | BS_AUTORADIOBUTTON as u32,
                ID_MODE + i as i32,
                12,
                368 + 22 * i as i32,
                520,
                20,
            )?;
        }
        SendMessageW(modes[DEFAULT_MODE], BM_SETCHECK, Some(WPARAM(BST_CHECKED)), None);
        let private_label = child(
            w!("STATIC"),
            "App to use (empty: the app you were in)",
            0,
            -1,
            12,
            464,
            330,
            18,
        )?;
        let private = child(
            w!("EDIT"),
            "",
            tab | WS_GROUP.0 | ES_AUTOHSCROLL as u32,
            ID_PRIVATE,
            342,
            460,
            190,
            24,
        )?;
        let safety_label = child(w!("STATIC"), "Safety:", 0, -1, 12, 498, 46, 18)?;
        let safety = child(
            w!("COMBOBOX"),
            "",
            tab | WS_GROUP.0 | WS_VSCROLL.0 | CBS_DROPDOWNLIST as u32,
            ID_SAFETY,
            60,
            494,
            472,
            160,
        )?;
        for (label, _, _) in tray::SAFETY_CHOICES {
            let text = wide(label);
            SendMessageW(safety, CB_ADDSTRING, None, Some(LPARAM(text.as_ptr() as isize)));
        }
        SendMessageW(safety, CB_SETCURSEL, Some(WPARAM(0)), None);
        let extras = [
            modes[0],
            modes[1],
            modes[2],
            modes[3],
            private_label,
            private,
            safety_label,
            safety,
        ];
        for h in extras {
            let _ = ShowWindow(h, SW_HIDE);
        }
        size_window(window, false);
        UI.set(Some(Ui {
            advanced,
            extras,
            live,
            safety,
            show_pointer,
            window,
            request,
            private,
            log,
            go,
            stop,
            modes,
            prompt,
            allow,
            deny,
        }));
    }
    Ok(())
}

/// The window's outer size for its client area at its DPI: the simple view,
/// or with the Advanced settings below it.
fn size_window(window: HWND, advanced: bool) {
    // SAFETY: plain queries and a resize of a window this thread owns.
    unsafe {
        let dpi = GetDpiForWindow(window).max(96) as i32;
        let s = |v: i32| v * dpi / 96;
        let mut rect = windows::Win32::Foundation::RECT {
            left: 0,
            top: 0,
            right: s(544),
            bottom: s(if advanced { 530 } else { 362 }),
        };
        let _ = AdjustWindowRectExForDpi(
            &mut rect,
            WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX,
            false,
            WINDOW_EX_STYLE::default(),
            dpi as u32,
        );
        let _ = SetWindowPos(
            window,
            None,
            0,
            0,
            rect.right - rect.left,
            rect.bottom - rect.top,
            SWP_NOMOVE | SWP_NOZORDER,
        );
    }
}

/// Note the app in front, unless it is Glider's own or the shell's.
fn note_foreground(h: HWND) {
    if h.0.is_null() || super::input::ours(h) {
        return;
    }
    let class = super::probe::class_name(h);
    if tray::shell_window(&class) {
        return;
    }
    let (pid, _) = super::probe::owner_of(h);
    if let Some(app) = super::probe::image_path(pid).and_then(|p| tray::app_name(&p)) {
        LAST_APP.with(|a| *a.borrow_mut() = Some(app));
    }
}

unsafe extern "system" fn on_foreground(
    _hook: windows::Win32::UI::Accessibility::HWINEVENTHOOK,
    _event: u32,
    h: HWND,
    object: i32,
    _child: i32,
    _thread: u32,
    _time: u32,
) {
    if object == OBJID_WINDOW.0 {
        note_foreground(h);
    }
}

/// Follow the app the user is in, from now on.
fn watch_foreground() {
    // SAFETY: an out-of-context hook delivered on this thread's message
    // loop; it lives as long as the tray.
    unsafe {
        note_foreground(GetForegroundWindow());
        let _ = windows::Win32::UI::Accessibility::SetWinEventHook(
            EVENT_SYSTEM_FOREGROUND,
            EVENT_SYSTEM_FOREGROUND,
            None,
            Some(on_foreground),
            0,
            0,
            WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS,
        );
    }
}

/// The app box's text, or in Background with the box empty, the app the
/// user was in (logged, so they see where Glider works). Err: Background
/// with no app known yet.
fn app_for(ui: &Ui, mode: Mode) -> Result<String, String> {
    let typed = text_of(ui.private);
    if !typed.trim().is_empty() || mode != Mode::Background {
        return Ok(typed);
    }
    match LAST_APP.with(|a| a.borrow().clone()) {
        Some(app) => {
            log_line(&format!("Working in {app}."));
            Ok(app)
        }
        None => Err("Click into the app you want Glider to use, then ask again.".into()),
    }
}

/// Show or hide the Advanced settings.
fn toggle_advanced() {
    let Some(ui) = UI.get() else { return };
    // SAFETY: child windows of the tray's own window.
    let open = unsafe { !IsWindowVisible(ui.extras[0]).as_bool() };
    for h in ui.extras {
        // SAFETY: as above.
        let _ = unsafe { ShowWindow(h, if open { SW_SHOW } else { SW_HIDE }) };
    }
    let text = wide(if open { ADVANCED_HIDE } else { ADVANCED_SHOW });
    // SAFETY: the tray's own button; `text` outlives the call.
    let _ = unsafe { SetWindowTextW(ui.advanced, PCWSTR(text.as_ptr())) };
    size_window(ui.window, open);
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

fn tray_menu(window: HWND) {
    // SAFETY: a popup menu created, tracked and destroyed on this thread.
    unsafe {
        let Ok(menu) = CreatePopupMenu() else { return };
        let ask = wide(&format!("Ask Glider…\t{HOTKEY_LABEL}"));
        let _ = AppendMenuW(menu, MF_STRING, MENU_ASK, PCWSTR(ask.as_ptr()));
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
            MENU_QUIT => quit(window),
            _ => {}
        }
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

fn selected_mode(ui: &Ui) -> Mode {
    for (i, h) in ui.modes.iter().enumerate() {
        // SAFETY: a radio button this thread owns.
        if unsafe { SendMessageW(*h, BM_GETCHECK, None, None) }.0 as usize == BST_CHECKED {
            return MODES[i].0;
        }
    }
    Mode::DryRun
}

/// The picked safety check's `safety_check` value (None: careful).
fn selected_safety(ui: &Ui) -> Option<String> {
    // SAFETY: a combo box this thread owns.
    let index = unsafe { SendMessageW(ui.safety, CB_GETCURSEL, None, None) }.0;
    usize::try_from(index).ok().and_then(tray::safety_check)
}

fn set_running(ui: &Ui, running: bool) {
    // SAFETY: controls this thread owns.
    unsafe {
        let _ = EnableWindow(ui.go, !running);
        let _ = EnableWindow(ui.stop, running);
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
    let private = match app_for(&ui, selected_mode(&ui)) {
        Ok(app) => app,
        Err(e) => {
            log_line(&e);
            return;
        }
    };
    let args = match tray::request_args(&text_of(ui.request), selected_mode(&ui), Some(&private), DRIVE_OK.get()) {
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
    start_driving(args.mode, ui.window);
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
fn start_driving(mode: Mode, window: HWND) {
    DRIVING.set(mode == Mode::Drive);
    if mode == Mode::Drive {
        log_line("Driving: this window hides until the task ends. Esc twice stops everything.");
        // SAFETY: a window this thread owns.
        unsafe {
            let _ = ShowWindow(window, SW_HIDE);
        }
    }
}

/// The Drive radio: the first time in a run, the user says yes or no in a
/// dialog. No puts the mode back to Dry-run.
fn drive_picked(ui: &Ui) {
    if DRIVE_OK.get() {
        return;
    }
    let text = wide(tray::DRIVE_CONSENT_TEXT);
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
        // SAFETY: radio buttons this thread owns.
        unsafe {
            for (i, h) in ui.modes.iter().enumerate() {
                let state = if i == 0 { BST_CHECKED } else { 0 };
                SendMessageW(*h, BM_SETCHECK, Some(WPARAM(state)), None);
            }
        }
        log_line("Drive not allowed; back to Dry-run.");
    }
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
    show_passive(ui.window);
    // SAFETY: controls and a timer of a window this thread owns.
    unsafe {
        for h in [ui.prompt, ui.allow, ui.deny] {
            let _ = ShowWindow(h, SW_SHOWNA);
        }
        let _ = SetTimer(Some(ui.window), TIMER_CONFIRM, 250, None);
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
    if DRIVING.get() {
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
    }
    let _ = p.reply.send(approved);
    if let Some(ui) = UI.get() {
        // SAFETY: controls and a timer of a window this thread owns.
        unsafe {
            let _ = KillTimer(Some(ui.window), TIMER_CONFIRM);
            for h in [ui.prompt, ui.allow, ui.deny] {
                let _ = ShowWindow(h, SW_HIDE);
            }
        }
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
            say(&format!(
                "Starting the Glider brain ({}). It stops when you quit Glider.",
                python.display()
            ));
            let token = owner::random_hex()?;
            let mut cmd = brain::command(&python, addr, &token);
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
    let brain = BRAIN.lock().unwrap_or_else(|e| e.into_inner()).take();
    drop(brain);
}

/// The task is over: Go comes back, Stop goes away, the window stops
/// floating over other apps.
fn end_task() {
    answer(None);
    DRIVING.set(false);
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

const LIVE_START_LABEL: &str = "Start Live";
const LIVE_STOP_LABEL: &str = "Stop Live";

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
    let private = match app_for(&ui, selected_mode(&ui)) {
        Ok(app) => app,
        Err(e) => {
            log_line(&e);
            return;
        }
    };
    let args = match tray::live_args(selected_mode(&ui), Some(&private), DRIVE_OK.get()) {
        Ok(a) => runner::Args {
            safety_check: selected_safety(&ui),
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
    start_driving(args.mode, ui.window);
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

/// Live's recording thread: hand over 40 ms chunks until `off` is set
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
    let mut chunker = Chunker::default();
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
    show_passive(ui.window);
    if LIVE_ON.get() {
        log_line("Live is on: just talk, no shortcut needed. The Live button turns it off.");
        return;
    }
    if RX.with(|rx| rx.borrow().is_some()) {
        log_line("A task is running. Stop it first (Esc twice or the Stop button).");
        return;
    }
    let private = match app_for(&ui, selected_mode(&ui)) {
        Ok(app) => app,
        Err(e) => {
            log_line(&e);
            return;
        }
    };
    let args = match tray::voice_args(selected_mode(&ui), Some(&private), DRIVE_OK.get()) {
        Ok(a) => runner::Args {
            safety_check: selected_safety(&ui),
            ..a
        },
        Err(e) => {
            log_line(&e);
            return;
        }
    };
    let (tx, rx) = channel();
    let stop = Arc::new(AtomicBool::new(false));
    RX.with(|r| *r.borrow_mut() = Some(rx));
    STOP.with(|s| *s.borrow_mut() = Some(stop.clone()));
    set_running(&ui, true);
    // The window stays up while you talk; it hides when you let go.
    DRIVING.set(args.mode == Mode::Drive);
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
/// [`TAP_MS`], then hand over 40 ms chunks until the keys are let go. Stops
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
    let mut chunker = Chunker::default();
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
            Worker::Pointer(e) => super::pointer::event(e),
            Worker::Released => {
                if DRIVING.get() {
                    if let Some(ui) = UI.get() {
                        // SAFETY: a window this thread owns.
                        unsafe {
                            let _ = ShowWindow(ui.window, SW_HIDE);
                        }
                    }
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
            WM_COMMAND => {
                match (wparam.0 & 0xFFFF) as i32 {
                    ID_GO => go(),
                    ID_ALLOW => allow_clicked(),
                    id if id == ID_MODE + 3 && ((wparam.0 >> 16) & 0xFFFF) as u32 == BN_CLICKED => {
                        if let Some(ui) = UI.get() {
                            drive_picked(&ui);
                        }
                    }
                    ID_DENY => answer(Some(false)),
                    ID_LIVE => live_clicked(),
                    ID_ADVANCED => toggle_advanced(),
                    ID_SHOW_POINTER if ((wparam.0 >> 16) & 0xFFFF) as u32 == BN_CLICKED => {
                        if let Some(ui) = UI.get() {
                            let on = SendMessageW(ui.show_pointer, BM_GETCHECK, None, None).0 as usize == BST_CHECKED;
                            let running = RX.with(|rx| rx.borrow().is_some());
                            super::pointer::set_enabled(on, running);
                        }
                    }
                    ID_SAFETY if ((wparam.0 >> 16) & 0xFFFF) as u32 == CBN_SELCHANGE => {
                        if let Some(ui) = UI.get() {
                            let index = SendMessageW(ui.safety, CB_GETCURSEL, None, None).0;
                            if let Some((_, _, said)) =
                                usize::try_from(index).ok().and_then(|i| tray::SAFETY_CHOICES.get(i))
                            {
                                log_line(said);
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
            WM_HOTKEY if wparam.0 as i32 == HOTKEY_ID => {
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
