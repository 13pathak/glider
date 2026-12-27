//! Glider's on-screen pointer window (`crate::pointer` draws and moves
//! it). A small layered window, topmost, that never activates and lets every
//! click through (WS_EX_TRANSPARENT: WindowFromPoint, which the input
//! backends use to find what a click lands on, skips it). Screen capture
//! leaves it out (WDA_EXCLUDEFROMCAPTURE); when Windows refuses that, the
//! pointer is never shown, so the model never sees it in a frame.
//!
//! Everything here runs on the tray's UI thread.

use std::cell::RefCell;
use std::time::Instant;

use glider_client_core::session::PointerEvent;
use windows::Win32::Foundation::{HWND, LPARAM, LRESULT, POINT, RECT, SIZE, WPARAM};
use windows::Win32::Graphics::Gdi::{
    BI_RGB, BITMAPINFO, BITMAPINFOHEADER, CLEARTYPE_QUALITY, CreateCompatibleDC, CreateDIBSection, CreateFontW,
    DIB_RGB_COLORS, DT_CALCRECT, DT_EDITCONTROL, DT_LEFT, DT_NOPREFIX, DT_WORDBREAK, DeleteDC, DeleteObject, DrawTextW,
    FW_MEDIUM, GdiFlush, GetDC, HBITMAP, HDC, HFONT, HGDIOBJ, MONITOR_DEFAULTTONEAREST, MonitorFromPoint, ReleaseDC,
    SelectObject, SetBkMode, SetTextColor, TRANSPARENT,
};
use windows::Win32::UI::HiDpi::{GetDpiForMonitor, MDT_EFFECTIVE_DPI};
use windows::Win32::UI::WindowsAndMessaging::*;
use windows::core::w;

use crate::pointer::{self, Bubble, Look, Motion, Pose, Scene, Status, Symbol};

const TIMER: usize = 1;
/// About 60 frames a second while the pointer is shown.
const TICK_MS: u32 = 15;

thread_local! {
    static POINTER: RefCell<Option<Pointer>> = const { RefCell::new(None) };
}

struct Pointer {
    hwnd: HWND,
    motion: Motion,
    status: Status,
    /// The symbol now in the window, and its step.
    symbol: (Symbol, u32),
    bubble: Option<Bubble>,
    /// The tray's "Show Glider's pointer" box.
    enabled: bool,
    shown: bool,
    start: Instant,
    last: f64,
    /// The picture now in the window.
    drawn: Option<Drawn>,
    /// Something the picture shows changed: draw it again.
    dirty: bool,
    /// Where the window's tip was put last (pixels), so a still pointer
    /// costs no redraw.
    placed: Option<(i32, i32)>,
}

struct Drawn {
    scale: f64,
    /// Drawn at rest with no ripple: nothing changes until something does.
    still: bool,
    dc: HDC,
    bitmap: HBITMAP,
    old: HGDIOBJ,
    size: SIZE,
    tip: (i32, i32),
}

impl Drop for Drawn {
    fn drop(&mut self) {
        // SAFETY: objects this module created and selected.
        unsafe {
            SelectObject(self.dc, self.old);
            let _ = DeleteObject(self.bitmap.into());
            let _ = DeleteDC(self.dc);
        }
    }
}

/// Create the (hidden) pointer window. An error leaves the tray without a
/// pointer; nothing else changes.
pub fn create(instance: windows::Win32::Foundation::HINSTANCE) -> Result<(), String> {
    // SAFETY: registering a class and creating a window this thread owns.
    unsafe {
        let class = WNDCLASSW {
            lpfnWndProc: Some(proc),
            hInstance: instance,
            lpszClassName: w!("GliderPointer"),
            ..Default::default()
        };
        if RegisterClassW(&class) == 0 {
            return Err("RegisterClassW (pointer) failed".into());
        }
        let hwnd = CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            w!("GliderPointer"),
            w!("Glider pointer"),
            WS_POPUP,
            0,
            0,
            1,
            1,
            None,
            None,
            Some(instance),
            None,
        )
        .map_err(|e| format!("CreateWindowExW (pointer): {e}"))?;
        // Fail closed: a pointer screen capture could see is never shown.
        if let Err(e) = SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE) {
            let _ = DestroyWindow(hwnd);
            return Err(format!("the pointer could not be hidden from screen capture: {e}"));
        }
        // Without its class the pointer still works; it only draws no shapes.
        let _ = super::ink::init(instance);
        let _ = super::numbers::init(instance);
        POINTER.with(|p| {
            *p.borrow_mut() = Some(Pointer {
                hwnd,
                motion: Motion::new((0.0, 0.0)),
                status: Status::new(),
                symbol: (Symbol::None, 0),
                bubble: None,
                enabled: true,
                shown: false,
                start: Instant::now(),
                last: 0.0,
                drawn: None,
                dirty: true,
                placed: None,
            })
        });
    }
    Ok(())
}

/// A task or Live started: the pointer appears beside the user's cursor,
/// and from then on moves only where Glider acts.
pub fn show() {
    with(|p| {
        if p.shown || !p.enabled {
            return;
        }
        let cursor = cursor();
        let scale = scale_at(cursor);
        p.motion = Motion::new(pointer::rest_for(cursor, scale));
        p.status = Status::new();
        p.bubble = None;
        p.shown = true;
        p.placed = None;
        p.last = p.now();
        p.render();
        // SAFETY: this thread's window.
        unsafe {
            let _ = ShowWindow(p.hwnd, SW_SHOWNOACTIVATE);
            let _ = SetWindowPos(
                p.hwnd,
                Some(HWND_TOPMOST),
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            );
            SetTimer(Some(p.hwnd), TIMER, TICK_MS, None);
        }
    });
}

/// The task ended: the pointer goes away.
pub fn hide() {
    super::ink::clear();
    super::numbers::hide();
    with(|p| {
        p.shown = false;
        // SAFETY: this thread's window.
        unsafe {
            let _ = KillTimer(Some(p.hwnd), TIMER);
            let _ = ShowWindow(p.hwnd, SW_HIDE);
        }
    });
}

/// The tray's "Show Glider's pointer" box: off hides it at once, on shows
/// it from the next task (or now, while one runs: `running`).
pub fn set_enabled(on: bool, running: bool) {
    with(|p| p.enabled = on);
    if !on {
        hide();
    } else if running {
        show();
    }
}

/// What the session reported (from the worker, through the tray).
pub fn event(e: PointerEvent) {
    if let PointerEvent::Numbers(marks) = &e {
        // Asked for by the user: shown with the pointer switched off too.
        let at = marks.first().map(|m| (m.x, m.y)).unwrap_or_default();
        with(|p| p.status.answered());
        return super::numbers::show(marks, scale_at(at));
    }
    if let PointerEvent::QuietNumbers(marks, wraps) = e {
        let at = marks.first().map(|m| (m.x, m.y)).unwrap_or_default();
        return super::numbers::show_quiet(&marks, &wraps, scale_at(at));
    }
    if let PointerEvent::Hearing(active) = &e {
        super::numbers::hearing(*active);
    }
    if let PointerEvent::Grid { cells, zoom, parts } = &e {
        let at = cells.first().map(|m| (m.x, m.y)).unwrap_or_default();
        with(|p| p.status.answered());
        return super::numbers::show_grid(cells, *zoom, *parts, scale_at(at));
    }
    with(|p| {
        if !p.shown {
            return;
        }
        let now = p.now();
        match e {
            PointerEvent::Label(label) => {
                p.status.look(Look::of(&label), now);
            }
            PointerEvent::Hearing(active) => p.status.hearing(active, now),
            PointerEvent::Target { x, y, click } => {
                let scale = scale_at((x, y));
                p.motion.fly((x, y), now, scale, pointer::HOLD_S, click);
            }
            PointerEvent::Point { x, y, label } => {
                let scale = scale_at((x, y));
                p.motion.fly((x, y), now, scale, pointer::POINT_HOLD_S, false);
                if let Some(b) = label.and_then(|l| Bubble::new(&l, now)) {
                    p.bubble = Some(b);
                    p.dirty = true;
                }
            }
            PointerEvent::Shape(shape) => {
                let scale = scale_at(crate::ink::Ink::new(&shape, now).centre());
                super::ink::add(&shape, now, scale, p.hwnd);
            }
            PointerEvent::ClearShapes => super::ink::clear(),
            PointerEvent::Numbers(_)
            | PointerEvent::QuietNumbers(..)
            | PointerEvent::KeepNumbers(_)
            | PointerEvent::Grid { .. } => {}
            PointerEvent::Said(text) => {
                p.status.answered();
                p.bubble = Bubble::new(&text, now);
                p.dirty = true;
            }
            PointerEvent::Replied(text) => {
                p.status.answered();
                if pointer::worth_reading(&text) {
                    p.bubble = Bubble::new(&text, now);
                    p.dirty = true;
                }
            }
        }
    });
}

fn with(f: impl FnOnce(&mut Pointer)) {
    POINTER.with(|p| {
        if let Some(p) = p.borrow_mut().as_mut() {
            f(p);
        }
    });
}

impl Pointer {
    fn now(&self) -> f64 {
        self.start.elapsed().as_secs_f64()
    }

    fn tick(&mut self) {
        if !self.shown {
            return;
        }
        let now = self.now();
        let dt = now - self.last;
        self.last = now;
        // Independent of the user's mouse: the drop never goes back to it.
        self.motion.step(now, dt, None);
        if self.bubble.as_ref().is_some_and(|b| b.expired(now)) {
            self.bubble = None;
            self.dirty = true;
        }
        super::ink::tick(now);
        let symbol = self.status.symbol(now);
        if (symbol, symbol.step(now)) != self.symbol {
            self.dirty = true;
        }
        let still = self.motion.pose(now).at_rest() && self.motion.ripple(now).is_none();
        // The scale follows the monitor the tip is on; in flight the drop
        // leans and trails, and a ripple grows, so every frame is drawn.
        let scale = scale_at(self.motion.tip);
        let stale = self
            .drawn
            .as_ref()
            .is_none_or(|d| (d.scale - scale).abs() > 0.01 || !d.still || !still);
        if self.dirty || stale {
            self.render();
        } else {
            self.place();
        }
    }

    /// Draw the picture for what the pointer shows now, then place it.
    fn render(&mut self) {
        let now = self.now();
        let scale = scale_at(self.motion.tip);
        let pose = self.motion.pose(now);
        self.dirty = false;
        let ripple = self.motion.ripple(now);
        let symbol = self.status.symbol(now);
        self.symbol = (symbol, symbol.step(now));
        self.drawn = draw(self.symbol, self.bubble.as_ref(), &pose, ripple, self.motion.tip, scale).ok();
        self.placed = None;
        self.place();
    }

    fn place(&mut self) {
        let Some(d) = self.drawn.as_ref() else { return };
        let tip = (self.motion.tip.0.round() as i32, self.motion.tip.1.round() as i32);
        if self.placed == Some(tip) {
            return;
        }
        self.placed = Some(tip);
        let at = POINT {
            x: tip.0 - d.tip.0,
            y: tip.1 - d.tip.1,
        };
        let src = POINT { x: 0, y: 0 };
        let blend = windows::Win32::Graphics::Gdi::BLENDFUNCTION {
            BlendOp: 0, // AC_SRC_OVER
            BlendFlags: 0,
            SourceConstantAlpha: 255,
            AlphaFormat: 1, // AC_SRC_ALPHA
        };
        // SAFETY: this thread's window and the picture's own DC.
        unsafe {
            let _ = UpdateLayeredWindow(
                self.hwnd,
                None,
                Some(&at),
                Some(&d.size),
                Some(d.dc),
                Some(&src),
                windows::Win32::Foundation::COLORREF(0),
                Some(&blend),
                ULW_ALPHA,
            );
        }
    }
}

/// The macOS palette's ink, as a COLORREF (0x00BBGGRR).
const INK: windows::Win32::Foundation::COLORREF = windows::Win32::Foundation::COLORREF(0x001C1715);

/// The picture in a DIB the layered window shows: GDI measures and draws
/// the text, `pointer::picture` everything else.
fn draw(
    (symbol, step): (Symbol, u32),
    bubble: Option<&Bubble>,
    pose: &Pose,
    ripple: Option<f64>,
    tip: (f64, f64),
    scale: f64,
) -> Result<Drawn, String> {
    // SAFETY: GDI objects created, used and released here or in Drawn::drop.
    unsafe {
        let screen = GetDC(None);
        let dc = CreateCompatibleDC(Some(screen));
        ReleaseDC(None, screen);
        if dc.is_invalid() {
            return Err("CreateCompatibleDC failed".into());
        }
        let at_rest = pose.at_rest();
        let bubble_font = font(scale, 13.5, FW_MEDIUM.0 as i32);
        let old_font = SelectObject(dc, bubble_font.into());
        let said: Vec<u16> = bubble.map(|b| b.text.encode_utf16().collect()).unwrap_or_default();
        let wrap = DT_LEFT | DT_WORDBREAK | DT_NOPREFIX | DT_EDITCONTROL;
        let mut bubble_size = None;
        if at_rest && bubble.is_some() {
            let mut r = RECT {
                left: 0,
                top: 0,
                right: (pointer::BUBBLE_TEXT_MAX_W * scale).round() as i32,
                bottom: 0,
            };
            let mut text = said.clone();
            DrawTextW(dc, &mut text, &mut r, wrap | DT_CALCRECT);
            bubble_size = Some((r.right - r.left, r.bottom - r.top));
        }
        let pic = pointer::picture(
            &Scene {
                symbol,
                step,
                pose,
                tip,
                bubble: bubble_size,
                ripple,
            },
            scale,
        );
        let info = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: pic.width as i32,
                biHeight: -(pic.height as i32), // top-down
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB.0,
                ..Default::default()
            },
            ..Default::default()
        };
        let release_fonts = |dc: HDC| {
            SelectObject(dc, old_font);
            let _ = DeleteObject(bubble_font.into());
        };
        let mut bits: *mut core::ffi::c_void = std::ptr::null_mut();
        let bitmap = match CreateDIBSection(Some(dc), &info, DIB_RGB_COLORS, &mut bits, None, 0) {
            Ok(b) if !bits.is_null() => b,
            _ => {
                release_fonts(dc);
                let _ = DeleteDC(dc);
                return Err("CreateDIBSection failed".into());
            }
        };
        let old = SelectObject(dc, bitmap.into());
        let pixels = std::slice::from_raw_parts_mut(bits as *mut u8, pic.bgra.len());
        pixels.copy_from_slice(&pic.bgra);
        SetBkMode(dc, TRANSPARENT);
        SetTextColor(dc, INK);
        let rect = |[l, t, r, b]: [i32; 4]| RECT {
            left: l,
            top: t,
            right: r,
            bottom: b,
        };
        if let Some(r) = pic.bubble_text {
            let mut text = said.clone();
            DrawTextW(dc, &mut text, &mut rect(r), wrap);
            let _ = GdiFlush();
            pointer::restore_alpha(pixels, &pic.opaque);
        }
        release_fonts(dc);
        Ok(Drawn {
            scale,
            still: at_rest && ripple.is_none(),
            dc,
            bitmap,
            old,
            size: SIZE {
                cx: pic.width as i32,
                cy: pic.height as i32,
            },
            tip: pic.tip,
        })
    }
}

fn font(scale: f64, points: f64, weight: i32) -> HFONT {
    // SAFETY: a plain font request; the caller deletes it.
    unsafe {
        CreateFontW(
            -((points * scale).round() as i32),
            0,
            0,
            0,
            weight,
            0,
            0,
            0,
            windows::Win32::Graphics::Gdi::DEFAULT_CHARSET,
            windows::Win32::Graphics::Gdi::OUT_DEFAULT_PRECIS,
            windows::Win32::Graphics::Gdi::CLIP_DEFAULT_PRECIS,
            CLEARTYPE_QUALITY,
            0,
            w!("Segoe UI"),
        )
    }
}

fn cursor() -> (f64, f64) {
    let mut p = POINT::default();
    // SAFETY: an out pointer.
    unsafe {
        let _ = GetCursorPos(&mut p);
    }
    (p.x as f64, p.y as f64)
}

/// Pixels per point on the monitor at `at` (screen pixels; the process is
/// per-monitor DPI aware).
fn scale_at(at: (f64, f64)) -> f64 {
    let (mut x, mut y) = (96u32, 96u32);
    // SAFETY: plain queries.
    unsafe {
        let m = MonitorFromPoint(
            POINT {
                x: at.0.round() as i32,
                y: at.1.round() as i32,
            },
            MONITOR_DEFAULTTONEAREST,
        );
        if GetDpiForMonitor(m, MDT_EFFECTIVE_DPI, &mut x, &mut y).is_err() {
            x = 96;
        }
    }
    x.max(96) as f64 / 96.0
}

unsafe extern "system" fn proc(hwnd: HWND, msg: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    match msg {
        WM_TIMER if wparam.0 == TIMER => {
            with(|p| p.tick());
            LRESULT(0)
        }
        // Never a hit-test target, whatever else Windows asks.
        WM_NCHITTEST => LRESULT(HTTRANSPARENT as isize),
        WM_MOUSEACTIVATE => LRESULT(MA_NOACTIVATE as isize),
        // SAFETY: the default handling for everything else.
        _ => unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) },
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use windows::Win32::System::LibraryLoader::GetModuleHandleW;

    /// On a real desktop: the shown pointer is never what a click at its
    /// tip finds (the input backends use WindowFromPoint), and screen
    /// capture leaves it out. Shows a small drop for a moment.
    #[test]
    fn a_click_at_the_tip_goes_through_and_capture_leaves_it_out() {
        // SAFETY: plain queries on windows this thread owns.
        unsafe {
            let instance = GetModuleHandleW(None).unwrap();
            create(instance.into()).unwrap();
            show();
            let tip = (400.0, 300.0);
            with(|p| {
                p.motion = Motion::new(tip);
                p.placed = None;
                p.place();
            });
            let hwnd = POINTER.with(|p| p.borrow().as_ref().unwrap().hwnd);
            assert!(IsWindowVisible(hwnd).as_bool());
            let mut rect = RECT::default();
            GetWindowRect(hwnd, &mut rect).unwrap();
            let inside = POINT { x: 400, y: 300 };
            assert!(rect.left <= inside.x && inside.x < rect.right && rect.top <= inside.y && inside.y < rect.bottom);
            // Inside the drop's body too, not only its tip.
            for (dx, dy) in [(0, 0), (12, 12), (20, 18)] {
                let at = POINT {
                    x: 400 + dx,
                    y: 300 + dy,
                };
                assert_ne!(
                    WindowFromPoint(at),
                    hwnd,
                    "a click at {dx},{dy} from the tip would hit the pointer"
                );
            }
            let mut affinity = 0u32;
            GetWindowDisplayAffinity(hwnd, &mut affinity).unwrap();
            assert_eq!(affinity, WDA_EXCLUDEFROMCAPTURE.0);
            let ex = GetWindowLongPtrW(hwnd, GWL_EXSTYLE) as u32;
            for flag in [WS_EX_TRANSPARENT, WS_EX_NOACTIVATE, WS_EX_LAYERED, WS_EX_TOPMOST] {
                assert!(ex & flag.0 != 0);
            }
            // Shapes go under the pointer, and go with it.
            super::super::ink::tests::a_click_on_a_shape_goes_through_and_capture_leaves_it_out(hwnd);
            hide();
            super::super::numbers::tests::a_click_goes_through_a_number_and_capture_leaves_it_out();
            hide();
            assert!(!IsWindowVisible(hwnd).as_bool());
        }
    }
}
