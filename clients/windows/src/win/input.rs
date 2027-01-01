//! Input. Background mode: window messages posted to the bound target only
//! (the window under the point, or the target's focused window), checked
//! against the target's pid and start time; the pointer never moves.
//! Drive mode: SendInput records tagged with EVENT_TAG in dwExtraInfo,
//! refused while the user holds a modifier (keys the agent holds aside), kept
//! on the target's window in Private mode; what the agent holds is tracked
//! and released (`keys::drive`, `Input::release_all`).

use std::time::Duration;

use glider_client_core::backend::{Input, Opened};
use glider_client_core::plan::{Held, PlannedEvent};
use glider_client_core::privacy::TargetBinding;
use glider_client_core::protocol::Mode;
use windows::Win32::Foundation::{HWND, LPARAM, POINT, RECT, WPARAM};
use windows::Win32::Graphics::Gdi::{
    GetMonitorInfoW, MONITOR_DEFAULTTONEAREST, MONITORINFO, MonitorFromWindow, ScreenToClient,
};
use windows::Win32::System::Threading::GetCurrentProcessId;
use windows::Win32::UI::Input::KeyboardAndMouse::{
    GetAsyncKeyState, GetKeyboardLayout, HKL, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE, KEYBD_EVENT_FLAGS,
    KEYBDINPUT, MAPVK_VK_TO_VSC, MOUSE_EVENT_FLAGS, MOUSEINPUT, MapVirtualKeyW, SendInput, VIRTUAL_KEY, VkKeyScanExW,
};
use windows::Win32::UI::WindowsAndMessaging::{
    EnumChildWindows, GUITHREADINFO, GWL_STYLE, GetClassNameW, GetCursorPos, GetForegroundWindow, GetGUIThreadInfo,
    GetSystemMetrics, GetWindowLongPtrW, GetWindowRect, GetWindowThreadProcessId, IsWindowVisible, PostMessageW,
    SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN, SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, WindowFromPoint,
};
use windows::core::BOOL;

use super::{monitor, probe};
use crate::background::{self, Msg};
use crate::keys::{self, EXTRA_INFO, Record};
use crate::winlist;

/// Holds what the agent holds down in drive mode, so the modifier guard
/// skips it and `release_all` lets go of it.
#[derive(Default)]
pub struct WinInput {
    held: Held,
    /// The layout the keys in `held` went down with (public #1561).
    held_layout: keys::HeldLayout<HKL>,
}

fn err(what: &'static str) -> impl Fn(windows::core::Error) -> String {
    move |e| format!("input: {what}: {e}")
}

/// The window is the bound instance's (same pid, same start time).
/// A window of this process (the tray's Ask window): Drive never clicks or
/// types into Glider itself. The planner cannot see it (it is excluded
/// from capture), so a click planned "under" it would land on its buttons.
pub(super) fn ours(h: HWND) -> bool {
    // SAFETY: a plain read.
    !h.0.is_null() && probe::pid_of(h) == unsafe { GetCurrentProcessId() }
}

fn owned_by(h: HWND, target: TargetBinding) -> bool {
    !h.0.is_null() && probe::pid_of(h) == target.pid && probe::start_time(target.pid) == Some(target.start_time)
}

/// The target's control that takes keys: the thread's focus window; when
/// that is null (the app is in the background, so Windows reports no
/// focus), the caret's window, then the thread's active window, then the
/// topmost window. Each candidate must belong to the target.
pub(crate) fn focus_window(target: TargetBinding) -> Result<HWND, String> {
    let windows = probe::windows();
    let top = winlist::paint_order(&windows, target)
        .last()
        .map(|(h, _)| probe::hwnd(*h))
        .ok_or("off_target_window")?;
    // A Store app's input thread is its CoreWindow's, not the frame host's.
    let top = probe::hwnd(probe::owner_of(top).1);
    // SAFETY: plain queries on a window of the target.
    unsafe {
        let thread = GetWindowThreadProcessId(top, None);
        let mut gui = GUITHREADINFO {
            cbSize: size_of::<GUITHREADINFO>() as u32,
            ..Default::default()
        };
        let candidates = if GetGUIThreadInfo(thread, &mut gui).is_ok() {
            [gui.hwndFocus, gui.hwndCaret, gui.hwndActive].map(|h| h.0 as isize)
        } else {
            [0; 3]
        };
        // No focus and no caret (the app is in the background): its only
        // text box, before the active or top-level window, which drop
        // typed characters in apps like Windows 11 Notepad.
        let candidates = match candidates {
            [0, 0, active] => [winlist::only_text_box(&text_children(top)).unwrap_or(0), 0, active],
            c => c,
        };
        let h = probe::hwnd(winlist::first_window(&candidates, top.0 as isize));
        if !owned_by(h, target) {
            return Err("off_target_window".into());
        }
        Ok(h)
    }
}

/// The visible child windows of `top` with their class names.
fn text_children(top: HWND) -> Vec<(isize, String)> {
    unsafe extern "system" fn each(h: HWND, out: LPARAM) -> BOOL {
        // SAFETY: `out` is the Vec passed below, alive for the whole enumeration.
        let out = unsafe { &mut *(out.0 as *mut Vec<(isize, String)>) };
        // SAFETY: plain queries on a child window.
        unsafe {
            if IsWindowVisible(h).as_bool() {
                let mut name = [0u16; 64];
                let n = GetClassNameW(h, &mut name).max(0) as usize;
                out.push((h.0 as isize, String::from_utf16_lossy(&name[..n])));
            }
        }
        BOOL(1)
    }
    let mut out: Vec<(isize, String)> = Vec::new();
    // SAFETY: the callback only writes to `out`, which outlives the call.
    unsafe {
        let _ = EnumChildWindows(Some(top), Some(each), LPARAM(&mut out as *mut _ as isize));
    }
    out
}

fn post(h: HWND, msg: u32, wparam: usize, lparam: isize) -> Result<(), String> {
    // SAFETY: PostMessageW copies the values; the window was checked to be the target's.
    unsafe { PostMessageW(Some(h), msg, WPARAM(wparam), LPARAM(lparam)) }.map_err(err("post"))
}

/// See `background`: how long a posted key gets before text that follows it.
const KEY_SETTLE: Duration = Duration::from_millis(40);

fn background(events: &[PlannedEvent], target: TargetBinding) -> Result<&'static str, String> {
    let msgs = background::messages(events)?;
    let mut focus: Option<HWND> = None;
    // A posted key reaches the app as WM_KEYDOWN, and the app's own message
    // loop makes its character later (TranslateMessage): text posted right
    // after it would arrive first (Chromium put a typed Return after the
    // next word). A short pause lets the key go through first.
    let mut after_key = false;
    for m in msgs {
        match m {
            Msg::Mouse { msg, x, y, wparam } => {
                let screen = POINT {
                    x: x.floor() as i32,
                    y: y.floor() as i32,
                };
                // SAFETY: plain queries; the result is checked before use.
                let h = unsafe { WindowFromPoint(screen) };
                if !owned_by(h, target) {
                    return Err("off_target_window".into());
                }
                let mut client = screen;
                // SAFETY: valid window and out pointer.
                unsafe {
                    let _ = ScreenToClient(h, &mut client);
                }
                post(h, msg, wparam, background::point_lparam(client.x, client.y))?;
            }
            Msg::Wheel { msg, x, y, delta } => {
                let screen = POINT {
                    x: x.floor() as i32,
                    y: y.floor() as i32,
                };
                // SAFETY: as above.
                let h = unsafe { WindowFromPoint(screen) };
                if !owned_by(h, target) {
                    return Err("off_target_window".into());
                }
                post(
                    h,
                    msg,
                    ((delta as u16) as usize) << 16,
                    background::point_lparam(screen.x, screen.y),
                )?;
            }
            Msg::Key { msg, vk } => {
                let h = match focus {
                    Some(h) => h,
                    None => *focus.insert(focus_window(target)?),
                };
                // SAFETY: a pure mapping call.
                let scan = unsafe { MapVirtualKeyW(vk as u32, MAPVK_VK_TO_VSC) };
                let extended = keys::EXTENDED_VKS.contains(&vk);
                post(h, msg, vk as usize, background::key_lparam(msg, scan, extended))?;
                after_key = true;
                continue;
            }
            Msg::Char { unit } => {
                let h = match focus {
                    Some(h) => h,
                    None => *focus.insert(focus_window(target)?),
                };
                if after_key {
                    std::thread::sleep(KEY_SETTLE);
                }
                post(h, background::WM_CHAR, unit as usize, 1)?;
            }
            Msg::Sleep { ms } => std::thread::sleep(Duration::from_millis(ms)),
        }
        after_key = false;
    }
    Ok("pid-events")
}

fn input(r: &Record) -> Option<INPUT> {
    Some(match *r {
        Record::Mouse { dx, dy, data, flags } => INPUT {
            r#type: INPUT_MOUSE,
            Anonymous: INPUT_0 {
                mi: MOUSEINPUT {
                    dx,
                    dy,
                    mouseData: data as u32,
                    dwFlags: MOUSE_EVENT_FLAGS(flags),
                    time: 0,
                    dwExtraInfo: EXTRA_INFO,
                },
            },
        },
        Record::Key { vk, scan, flags } => INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: VIRTUAL_KEY(vk),
                    wScan: scan,
                    dwFlags: KEYBD_EVENT_FLAGS(flags),
                    time: 0,
                    dwExtraInfo: EXTRA_INFO,
                },
            },
        },
        Record::Sleep { .. } => return None,
    })
}

/// One SendInput call; returns how many records Windows accepted.
fn send(records: &[Record]) -> usize {
    let inputs: Vec<INPUT> = records.iter().filter_map(input).collect();
    if inputs.is_empty() {
        return records.len();
    }
    // SAFETY: a slice of fully initialized INPUT records.
    unsafe { SendInput(&inputs, size_of::<INPUT>() as i32) as usize }
}

/// The virtual screen and the foreground thread's keyboard layout.
fn screen_and_layout() -> (keys::VirtualScreen, HKL) {
    // SAFETY: system metrics and the foreground thread's layout are plain reads.
    unsafe {
        let screen = [
            GetSystemMetrics(SM_XVIRTUALSCREEN),
            GetSystemMetrics(SM_YVIRTUALSCREEN),
            GetSystemMetrics(SM_CXVIRTUALSCREEN),
            GetSystemMetrics(SM_CYVIRTUALSCREEN),
        ];
        let thread = GetWindowThreadProcessId(GetForegroundWindow(), None);
        (screen, GetKeyboardLayout(thread))
    }
}

fn layout_fn(layout: HKL) -> impl Fn(char) -> Option<i16> {
    move |c| {
        let mut units = [0u16; 2];
        // SAFETY: VkKeyScanExW is a pure lookup in the layout.
        (c.encode_utf16(&mut units).len() == 1).then(|| unsafe { VkKeyScanExW(units[0], layout) })
    }
}

/// Whether Windows' UIPI shields window `h` from our input (its app runs
/// at a higher integrity level: as administrator). No window: no.
pub(super) fn shielded(h: HWND) -> bool {
    static OURS: std::sync::OnceLock<Option<u32>> = std::sync::OnceLock::new();
    if h.0.is_null() {
        return false;
    }
    // SAFETY: a plain read of our own process id.
    let ours = *OURS.get_or_init(|| probe::integrity(unsafe { GetCurrentProcessId() }));
    keys::shielded_by_uipi(ours, probe::window_pid(h).and_then(probe::integrity))
}

impl WinInput {
    fn drive(&mut self, events: &[PlannedEvent], target: Option<TargetBinding>) -> Result<&'static str, String> {
        // SAFETY: GetAsyncKeyState only reads key state.
        keys::modifier_guard(
            &|vk| unsafe { GetAsyncKeyState(vk as i32) } < 0,
            &keys::held_vks(&self.held),
        )?;
        {
            let mut cursor = POINT::default();
            // SAFETY: plain reads; results are checked before use.
            let (cursor, front) = unsafe {
                let _ = GetCursorPos(&mut cursor);
                (cursor, GetForegroundWindow())
            };
            // SAFETY: a plain query.
            let not_ours = |x: f64, y: f64| {
                !ours(unsafe {
                    WindowFromPoint(POINT {
                        x: x.floor() as i32,
                        y: y.floor() as i32,
                    })
                })
            };
            keys::require_on_target(events, (cursor.x as f64, cursor.y as f64), &not_ours, !ours(front))
                .map_err(|_| "off_target_window: that is Glider's own window".to_string())?;
            // Windows would drop input to an app above us (one run as
            // administrator) while SendInput reports it sent: refuse the
            // step before anything goes out, never acknowledge it as done.
            let in_the_way = std::cell::Cell::new(None);
            let open_to_us = |x: f64, y: f64| {
                // SAFETY: a plain query.
                let h = unsafe {
                    WindowFromPoint(POINT {
                        x: x.floor() as i32,
                        y: y.floor() as i32,
                    })
                };
                let shut = shielded(h);
                if shut {
                    in_the_way.set(Some(h));
                }
                !shut
            };
            keys::require_on_target(
                events,
                (cursor.x as f64, cursor.y as f64),
                &open_to_us,
                !shielded(front),
            )
            .map_err(|_| {
                // Name the app in the way: the one over the click point, else
                // the one in front (typing).
                let (h, typing) = match in_the_way.get() {
                    Some(h) => (h, false),
                    None => (front, true),
                };
                let app = probe::window_pid(h)
                    .and_then(probe::image_path)
                    .and_then(|p| keys::exe_name(&p));
                keys::uipi_refused(app.as_deref(), typing)
            })?;
        }
        if let Some(target) = target {
            // Private mode: the pointer and the keys stay on the bound app,
            // as in background mode. Checked before anything is sent.
            let mut cursor = POINT::default();
            // SAFETY: plain reads; results are checked before use.
            let (cursor, front) = unsafe {
                let _ = GetCursorPos(&mut cursor);
                (cursor, GetForegroundWindow())
            };
            let on_target = |x: f64, y: f64| {
                // SAFETY: a plain query; the window is checked against the target.
                owned_by(
                    unsafe {
                        WindowFromPoint(POINT {
                            x: x.floor() as i32,
                            y: y.floor() as i32,
                        })
                    },
                    target,
                )
            };
            keys::require_on_target(
                events,
                (cursor.x as f64, cursor.y as f64),
                &on_target,
                owned_by(front, target),
            )?;
        }
        let (screen, front_layout) = screen_and_layout();
        let layout = self.held_layout.for_batch(front_layout);
        // Checked again before each typed character after the first (#939
        // review): Esc, a takeover, a held modifier or another window in
        // front stops the line within one pause.
        let user_input = monitor::user_input_count;
        // SAFETY: GetAsyncKeyState only reads key state.
        let modifiers =
            |held: &Held| keys::modifier_guard(&|vk| unsafe { GetAsyncKeyState(vk as i32) } < 0, &keys::held_vks(held));
        // SAFETY: a plain read.
        let front = || unsafe { GetForegroundWindow() }.0 as isize;
        let on_target = |w: isize| {
            let h = HWND(w as *mut _);
            !ours(h) && !shielded(h) && target.is_none_or(|t| owned_by(h, t))
        };
        let mut watch = keys::TypingWatch::new(&user_input, &modifiers, &front, &on_target);
        let driven = keys::drive(
            &keys::pace_drag(events),
            screen,
            &layout_fn(layout),
            &mut self.held,
            &mut send,
            &mut |ms| std::thread::sleep(Duration::from_millis(ms)),
            &mut |ms, held| {
                std::thread::sleep(Duration::from_millis(ms));
                watch.check(held)
            },
        );
        self.held_layout.after_batch(&self.held, layout);
        driven?;
        Ok("hid-events")
    }
}

impl Input for WinInput {
    fn name(&self) -> &'static str {
        "win32"
    }

    fn open(&mut self, name: &str) -> Result<Opened, String> {
        super::open::open(name)
    }

    fn pointer(&self) -> Option<glider_client_core::protocol::Point> {
        let mut p = POINT::default();
        // SAFETY: writes the cursor position into `p`.
        unsafe { GetCursorPos(&mut p) }.ok()?;
        // Per-monitor DPI aware: physical pixels, which are this client's points.
        Some(glider_client_core::protocol::Point {
            x: p.x as f64,
            y: p.y as f64,
        })
    }

    fn frontmost(&self) -> Option<TargetBinding> {
        // SAFETY: plain queries on the foreground window.
        let h = unsafe { GetForegroundWindow() };
        if h.0.is_null() {
            return None;
        }
        let pid = probe::pid_of(h);
        Some(TargetBinding {
            pid,
            start_time: probe::start_time(pid)?,
        })
    }

    fn full_screen(&self) -> bool {
        let mut rect = RECT::default();
        let mut info = MONITORINFO {
            cbSize: size_of::<MONITORINFO>() as u32,
            ..Default::default()
        };
        // SAFETY: plain queries on the foreground window.
        let (h, style) = unsafe {
            let h = GetForegroundWindow();
            if h.0.is_null()
                || GetWindowRect(h, &mut rect).is_err()
                || !GetMonitorInfoW(MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST), &mut info).as_bool()
            {
                return false;
            }
            (h, GetWindowLongPtrW(h, GWL_STYLE) as u32)
        };
        let sides = |r: RECT| [r.left, r.top, r.right, r.bottom];
        winlist::covers_monitor(sides(rect), sides(info.rcMonitor), style, &probe::class_name(h))
    }

    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        match mode {
            Mode::Background => background(events, target.ok_or("no_target_app")?),
            Mode::Drive => self.drive(events, target),
            Mode::DryRun | Mode::Guide => Err("bad_command: nothing is posted in this mode".into()),
        }
    }

    fn held(&self) -> Vec<String> {
        self.held.names()
    }

    fn release_all(&mut self) -> Result<Vec<String>, String> {
        self.release_with(keys::release_records)
    }

    fn let_go(&mut self) -> Result<Vec<String>, String> {
        self.release_with(keys::let_go_records)
    }
}

type Records = fn(&Held, keys::VirtualScreen, &dyn Fn(char) -> Option<i16>) -> Vec<keys::Record>;

impl WinInput {
    fn release_with(&mut self, records_for: Records) -> Result<Vec<String>, String> {
        if self.held.is_empty() {
            return Ok(Vec::new());
        }
        let names = self.held.names();
        let (screen, front_layout) = screen_and_layout();
        let layout = self.held_layout.for_release(front_layout);
        let records = records_for(&self.held, screen, &layout_fn(layout));
        // Forget them either way: retrying a blocked release would only repeat.
        self.held.clear();
        if send(&records) < records.len() {
            return Err(format!("input: Windows blocked releasing {}", names.join(", ")));
        }
        Ok(names)
    }
}

#[cfg(test)]
mod browser_probe {
    use super::*;
    use glider_client_core::lines::Button;
    use windows::Win32::UI::WindowsAndMessaging::{GetWindowRect, GetWindowTextW};

    fn title(h: HWND) -> String {
        let mut buf = [0u16; 512];
        // SAFETY: buf is valid for its length.
        let n = unsafe { GetWindowTextW(h, &mut buf) };
        String::from_utf16_lossy(&buf[..n as usize])
    }

    /// A browser window whose title starts with GliderBG (the test page in
    /// C:\ft\tmp\bgtest): a click and typing posted the Background way,
    /// then the page's title says what arrived. Run by hand:
    /// `cargo test -p glider-windows --lib browser_probe -- --ignored --nocapture`.
    #[test]
    #[ignore]
    fn background_input_reaches_a_chromium_page() {
        let found = probe::windows()
            .into_iter()
            .map(|(h, _)| probe::hwnd(h))
            .find(|h| title(*h).starts_with("GliderBG"))
            .expect("open the test page first");
        let pid = probe::pid_of(found);
        let target = TargetBinding {
            pid,
            start_time: probe::start_time(pid).unwrap(),
        };
        let mut r = windows::Win32::Foundation::RECT::default();
        // SAFETY: valid window and out pointer.
        unsafe { GetWindowRect(found, &mut r) }.unwrap();
        let x = ((r.left + r.right) / 2) as f64;
        // Below the browser's toolbars: the textarea fills the top half of the
        // page, the button the bottom half.
        let page_top = r.top as f64 + 140.0;
        let page_h = r.bottom as f64 - page_top;
        let text_y = page_top + page_h * 0.25;
        let button_y = page_top + page_h * 0.75;
        let click = |y: f64| {
            vec![
                PlannedEvent::MouseMove { x, y },
                PlannedEvent::MouseDown { button: Button::Left },
                PlannedEvent::MouseUp { button: Button::Left },
            ]
        };
        println!("window {:?}, title before: {}", r, title(found));
        let mut events = click(text_y);
        events.push(PlannedEvent::Unicode {
            text: "hello bg".into(),
        });
        events.push(PlannedEvent::KeyDown { key: "return".into() });
        events.push(PlannedEvent::KeyUp { key: "return".into() });
        events.push(PlannedEvent::Unicode { text: "line2".into() });
        let typed = background(&events, target);
        std::thread::sleep(std::time::Duration::from_millis(700));
        println!("type: {typed:?} -> title: {}", title(found));
        let clicked = background(&click(button_y), target);
        std::thread::sleep(std::time::Duration::from_millis(700));
        println!("click: {clicked:?} -> title: {}", title(found));
    }

    /// A browser window whose title starts with GliderSel, in front: finds
    /// words on its page, drags over them with the real pointer (as a Live
    /// `select` does), and reads the selection back. The page's title says
    /// what its own mouseup handler saw, as a pop-up extension would. Moves
    /// the pointer for a second. Run by hand with GLIDER_SEL="words|more words":
    /// `cargo test -p glider-windows --lib select_by_dragging -- --ignored --nocapture`.
    #[test]
    #[ignore]
    fn select_by_dragging_on_a_real_page() {
        use glider_client_core::backend::{Accessibility, Input};
        use glider_client_core::lines::Line;
        use glider_client_core::plan::{Mapping, plan};

        super::super::init().unwrap();
        let mut input = WinInput::default();
        // SAFETY: a plain read.
        let front = unsafe { GetForegroundWindow() };
        let page = std::env::var("GLIDER_SEL_PAGE").unwrap_or("GliderSel".into());
        assert!(title(front).starts_with(&page), "bring the test page to the front");
        let target = input.frontmost().unwrap();
        let mut ax = super::super::ax::WinAx::new(false).unwrap();
        // SAFETY: system metrics are plain reads.
        let (w, h) = unsafe {
            (
                GetSystemMetrics(SM_CXVIRTUALSCREEN),
                GetSystemMetrics(SM_CYVIRTUALSCREEN),
            )
        };
        let region = [0.0, 0.0, w as f64, h as f64];
        let frame = [w as u32 * 2 / 3, h as u32 * 2 / 3]; // a scaled frame, as a large screen sends
        let mut before = POINT::default();
        // SAFETY: writes the cursor position.
        unsafe { GetCursorPos(&mut before) }.unwrap();
        for words in std::env::var("GLIDER_SEL").unwrap().split('|') {
            // "<words": from just past the end back to the start, as `select`
            // does for words that begin on a link.
            let (back, words) = (words.starts_with('<'), words.trim_start_matches('<'));
            let t = std::time::Instant::now();
            // The first question only turns the browser's accessibility on.
            let found = (0..6)
                .find_map(|_| {
                    let asked = std::time::Instant::now();
                    let found = ax.find_text(target, region, frame, words, true).unwrap();
                    println!("  asked: {} ms, {}", asked.elapsed().as_millis(), found.is_some());
                    let found = found.filter(|f| !f.spots.is_empty());
                    if found.is_none() {
                        std::thread::sleep(Duration::from_millis(400));
                    }
                    found
                })
                .unwrap_or_default();
            println!("{words:?}: {} ms, {:?}", t.elapsed().as_millis(), found.spots);
            let Some(spot) = found.spots.last() else { continue };
            let (a, z) = (spot[0], spot[spot.len() - 1]);
            let start = (a[0] + 1, a[1] + a[3] / 2);
            let end = (z[0] + z[2], z[1] + z[3] / 2);
            let (x1, y1, x2, y2) = if back {
                (end.0 + 1, end.1, start.0, start.1)
            } else {
                (start.0, start.1, end.0 - 1, end.1)
            };
            let line = Line::Drag { x1, y1, x2, y2 };
            let map = Mapping { region, frame };
            input.post(&plan(&line, &map).unwrap(), Mode::Drive, None).unwrap();
            std::thread::sleep(Duration::from_millis(400));
            let after = ax.find_text(target, region, frame, words, false).unwrap().unwrap();
            println!("  selected: {}, page saw: {}", after.selected, title(front));
        }
        let back = PlannedEvent::MouseMove {
            x: before.x as f64,
            y: before.y as f64,
        };
        input.post(&[back], Mode::Drive, None).unwrap();
    }
}
