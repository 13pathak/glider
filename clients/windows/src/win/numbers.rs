//! The "show numbers" and "show grid" window (`crate::numbers` lays them out): one
//! layered window over all of them, topmost, never activated, every click
//! let through, and left out of screen capture (numbers Windows will not
//! hide from capture are never shown). Runs on the tray's UI thread. The
//! numbers that stay all the time (`show_quiet`) use the same window.

use std::cell::RefCell;
use std::sync::atomic::{AtomicIsize, Ordering};
use std::time::Instant;

use glider_client_core::session::NumberMark;
use windows::Win32::Foundation::{COLORREF, HINSTANCE, HWND, LPARAM, LRESULT, POINT, RECT, SIZE, WPARAM};
use windows::Win32::Graphics::Gdi::{
    AC_SRC_ALPHA, AC_SRC_OVER, ANTIALIASED_QUALITY, BI_RGB, BITMAPINFO, BITMAPINFOHEADER, BLENDFUNCTION,
    CLIP_DEFAULT_PRECIS, CreateCompatibleDC, CreateDIBSection, CreateFontW, DEFAULT_CHARSET, DIB_RGB_COLORS, DT_CENTER,
    DT_NOPREFIX, DT_SINGLELINE, DT_VCENTER, DeleteDC, DeleteObject, DrawTextW, FW_BOLD, GdiFlush, GetDC,
    GetMonitorInfoW, GetTextExtentPoint32W, HALFTONE, MONITOR_DEFAULTTONEAREST, MONITORINFO, MonitorFromPoint,
    OUT_DEFAULT_PRECIS, ReleaseDC, SRCCOPY, SelectObject, SetBkMode, SetBrushOrgEx, SetStretchBltMode, SetTextColor,
    StretchBlt, TRANSPARENT,
};
use windows::Win32::UI::WindowsAndMessaging::*;
use windows::core::w;

use crate::numbers::{self, Badge, Grid, Quiet};

thread_local! {
    static WINDOW: RefCell<Option<HWND>> = const { RefCell::new(None) };
    static STAYING: RefCell<Option<Staying>> = const { RefCell::new(None) };
}

/// The numbers that stay on screen, while the window shows them.
struct Staying {
    marks: Vec<NumberMark>,
    scale: f64,
    quiet: Quiet,
    start: Instant,
    /// How they were last drawn (clear or not); None: they are away.
    drawn: Option<bool>,
}

/// The window, while numbers stay on it: the hook thread posts to it.
static LISTENS: AtomicIsize = AtomicIsize::new(0);
const WM_PAGE_MOVES: u32 = WM_APP + 1;
const TIMER: usize = 1;
const TICK_MS: u32 = 150;

/// The user scrolls (called on the hook thread, for every turn of the wheel).
pub fn page_moves() {
    let hwnd = LISTENS.load(Ordering::Relaxed);
    if hwnd != 0 {
        // SAFETY: posting to a window handle; a stale one just fails.
        unsafe {
            let _ = PostMessageW(Some(HWND(hwnd as *mut _)), WM_PAGE_MOVES, WPARAM(0), LPARAM(0));
        }
    }
}

/// Register the class and create the (hidden) window, once, with the tray.
pub fn init(instance: HINSTANCE) -> Result<(), String> {
    // SAFETY: a class and a window this thread owns.
    unsafe {
        let class = WNDCLASSW {
            lpfnWndProc: Some(proc),
            hInstance: instance,
            lpszClassName: w!("GliderNumbers"),
            ..Default::default()
        };
        if RegisterClassW(&class) == 0 {
            return Err("RegisterClassW (numbers) failed".into());
        }
        let hwnd = CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            w!("GliderNumbers"),
            w!("Glider numbers"),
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
        .map_err(|e| format!("CreateWindowExW (numbers): {e}"))?;
        if let Err(e) = SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE) {
            let _ = DestroyWindow(hwnd);
            return Err(format!("the numbers could not be hidden from screen capture: {e}"));
        }
        WINDOW.with(|v| *v.borrow_mut() = Some(hwnd));
    }
    Ok(())
}

/// A letter's size in a square's quarter, where a number is 15.
const LETTER: f64 = 11.5;

/// What the window shows.
enum Scene<'a> {
    /// Numbers beside their controls.
    Marks(&'a [NumberMark]),
    /// The numbers that stay, on their controls' corners; `clear`: easy to
    /// read, for a user who is speaking.
    Staying { marks: &'a [NumberMark], clear: bool },
    /// Numbered squares; `zoom`: the part of the screen they divide, magnified;
    /// `parts`: their quarters lettered.
    Squares {
        cells: &'a [NumberMark],
        zoom: Option<[f64; 4]>,
        parts: bool,
    },
}

/// Show exactly these numbers; none hides the window.
pub fn show(marks: &[NumberMark], scale: f64) {
    if marks.is_empty() {
        return hide();
    }
    stay_no_more();
    put(Scene::Marks(marks), scale);
}

/// Show exactly these numbers all the time, faintly; none hides the window.
pub fn show_quiet(marks: Vec<NumberMark>, scale: f64) {
    if marks.is_empty() {
        return hide();
    }
    STAYING.with(|s| {
        let mut s = s.borrow_mut();
        let was = s.take();
        let mut now = match was {
            // Drawn already: nothing to do but to bring them back.
            Some(was) if was.marks == marks && was.scale == scale => was,
            Some(was) => Staying {
                marks,
                scale,
                drawn: None,
                ..was
            },
            None => Staying {
                marks,
                scale,
                quiet: Quiet::default(),
                start: Instant::now(),
                drawn: None,
            },
        };
        let t = now.start.elapsed().as_secs_f64();
        now.quiet.fresh(t);
        *s = Some(now);
    });
    if let Some(hwnd) = WINDOW.with(|v| *v.borrow()) {
        LISTENS.store(hwnd.0 as isize, Ordering::Relaxed);
    }
    update();
}

/// The user began or stopped speaking to Live.
pub fn hearing(active: bool) {
    change(|q, now| q.speaks(active, now));
}

fn change(f: impl FnOnce(&mut Quiet, f64)) {
    let any = STAYING.with(|s| {
        s.borrow_mut().as_mut().is_some_and(|s| {
            let now = s.start.elapsed().as_secs_f64();
            f(&mut s.quiet, now);
            true
        })
    });
    if any {
        update();
    }
}

/// Draw the numbers that stay, or take them away, when that has changed.
fn update() {
    let Some(hwnd) = WINDOW.with(|v| *v.borrow()) else {
        return;
    };
    STAYING.with(|s| {
        let mut s = s.borrow_mut();
        let Some(s) = s.as_mut() else { return };
        let now = s.start.elapsed().as_secs_f64();
        let wanted = (!s.quiet.away(now)).then(|| s.quiet.clear(now));
        // SAFETY: this thread's window and its timer.
        unsafe {
            if wanted != s.drawn {
                match wanted {
                    Some(clear) => put(Scene::Staying { marks: &s.marks, clear }, s.scale),
                    None => {
                        let _ = ShowWindow(hwnd, SW_HIDE);
                    }
                }
                s.drawn = wanted;
            }
            if s.quiet.waits(now) {
                SetTimer(Some(hwnd), TIMER, TICK_MS, None);
            } else {
                let _ = KillTimer(Some(hwnd), TIMER);
            }
        }
    });
}

fn stay_no_more() {
    LISTENS.store(0, Ordering::Relaxed);
    STAYING.with(|s| *s.borrow_mut() = None);
}

/// Show a grid of numbered squares in place of any numbers.
pub fn show_grid(cells: &[NumberMark], zoom: Option<[f64; 4]>, parts: bool, scale: f64) {
    stay_no_more();
    put(Scene::Squares { cells, zoom, parts }, scale);
}

fn put(scene: Scene, scale: f64) {
    let Some(hwnd) = WINDOW.with(|v| *v.borrow()) else {
        return;
    };
    // SAFETY: this thread's window, and GDI objects made and freed here.
    unsafe {
        if draw(hwnd, scene, scale).is_none() {
            let _ = ShowWindow(hwnd, SW_HIDE);
            return;
        }
        let _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);
        let _ = SetWindowPos(
            hwnd,
            Some(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        );
    }
}

pub fn hide() {
    stay_no_more();
    if let Some(hwnd) = WINDOW.with(|v| *v.borrow()) {
        // SAFETY: this thread's window.
        unsafe {
            let _ = ShowWindow(hwnd, SW_HIDE);
        }
    }
}

/// The monitor most of `r` (left, top, width, height) is on, as the same.
fn monitor_of(r: [f64; 4]) -> [i32; 4] {
    let at = POINT {
        x: (r[0] + r[2] / 2.0) as i32,
        y: (r[1] + r[3] / 2.0) as i32,
    };
    let mut info = MONITORINFO {
        cbSize: size_of::<MONITORINFO>() as u32,
        ..Default::default()
    };
    // SAFETY: plain queries.
    unsafe {
        let _ = GetMonitorInfoW(MonitorFromPoint(at, MONITOR_DEFAULTTONEAREST), &mut info);
    }
    let m = info.rcMonitor;
    [m.left, m.top, m.right - m.left, m.bottom - m.top]
}

/// SAFETY: `hwnd` is this thread's layered window.
unsafe fn draw(hwnd: HWND, scene: Scene, scale: f64) -> Option<()> {
    unsafe {
        let screen = GetDC(None);
        let dc = CreateCompatibleDC(Some(screen));
        ReleaseDC(None, screen);
        if dc.is_invalid() {
            return None;
        }
        // A square has room for a number that is read from further away.
        let (points, pad) = match scene {
            Scene::Squares { .. } => (15.0, 7.0),
            Scene::Marks(_) => (11.5, 7.0),
            Scene::Staying { .. } => (10.0, 5.0),
        };
        // Some(clear) for the numbers that stay.
        let quiet = match scene {
            Scene::Staying { clear, .. } => Some(clear),
            _ => None,
        };
        let make = |points: f64| {
            CreateFontW(
                -((points * scale).round() as i32),
                0,
                0,
                0,
                FW_BOLD.0 as i32,
                0,
                0,
                0,
                DEFAULT_CHARSET,
                OUT_DEFAULT_PRECIS,
                CLIP_DEFAULT_PRECIS,
                ANTIALIASED_QUALITY,
                0,
                w!("Segoe UI"),
            )
        };
        let (font, small) = (make(points), make(LETTER));
        let old_font = SelectObject(dc, font.into());
        let text = |n: u32| n.to_string().encode_utf16().collect::<Vec<u16>>();
        let size = |n: u32| {
            let mut s = SIZE::default();
            let _ = GetTextExtentPoint32W(dc, &text(n), &mut s);
            let tall = if quiet.is_some() { 0.0 } else { 1.0 };
            (s.cx + (pad * scale) as i32, s.cy + (tall * scale) as i32)
        };
        let letter = ((15.0 * scale).round() as i32, (15.0 * scale).round() as i32);
        let whole = [
            GetSystemMetrics(SM_XVIRTUALSCREEN),
            GetSystemMetrics(SM_YVIRTUALSCREEN),
            GetSystemMetrics(SM_CXVIRTUALSCREEN),
            GetSystemMetrics(SM_CYVIRTUALSCREEN),
        ];
        let (badges, grid): (Vec<Badge>, Option<Grid>) = match scene {
            Scene::Marks(marks) => (numbers::layout(marks, &size, whole), None),
            Scene::Staying { marks, .. } => (numbers::corners(marks, &size, whole), None),
            Scene::Squares { cells, zoom, parts } => {
                let at = zoom.unwrap_or_else(|| {
                    let c = &cells[cells.len() / 2];
                    [c.x, c.y, c.w, c.h]
                });
                let grid = numbers::grid(cells, zoom, parts.then_some(letter), &size, monitor_of(at));
                (grid.as_ref().map(|g| g.badges.clone()).unwrap_or_default(), grid)
            }
        };
        let area = grid
            .as_ref()
            .map(|g| g.area)
            .or_else(|| numbers::bounds(&badges))
            .filter(|a| a[2] > 0 && a[3] > 0);
        let done = area.and_then(|area| {
            let info = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: area[2],
                    biHeight: -area[3], // top-down
                    biPlanes: 1,
                    biBitCount: 32,
                    biCompression: BI_RGB.0,
                    ..Default::default()
                },
                ..Default::default()
            };
            let mut bits: *mut core::ffi::c_void = std::ptr::null_mut();
            let bitmap = CreateDIBSection(Some(dc), &info, DIB_RGB_COLORS, &mut bits, None, 0).ok()?;
            if bits.is_null() {
                let _ = DeleteObject(bitmap.into());
                return None;
            }
            let old = SelectObject(dc, bitmap.into());
            let pixels = std::slice::from_raw_parts_mut(bits as *mut u8, (area[2] * area[3]) as usize * 4);
            if let Some([x, y, w, h]) = grid.as_ref().and_then(|g| g.source) {
                // Glider's own windows are not in it, this one included.
                let screen = GetDC(None);
                SetStretchBltMode(dc, HALFTONE);
                let _ = SetBrushOrgEx(dc, 0, 0, None);
                let copied = StretchBlt(dc, 0, 0, area[2], area[3], Some(screen), x, y, w, h, SRCCOPY).as_bool();
                ReleaseDC(None, screen);
                let _ = GdiFlush();
                if copied {
                    pixels.chunks_exact_mut(4).for_each(|p| p[3] = 255);
                }
            }
            let opaque = match (&grid, quiet) {
                (Some(g), _) => {
                    numbers::paint_lines(pixels, g, scale);
                    numbers::paint_grid(pixels, g, scale)
                }
                (None, Some(clear)) => numbers::paint_quiet(pixels, &badges, area, scale, clear),
                (None, None) => numbers::paint_numbers(pixels, &badges, area, scale),
            };
            SetBkMode(dc, TRANSPARENT);
            let ink = if quiet == Some(false) { 0x00FF_FFFF } else { 0x0010_0C0A };
            SetTextColor(dc, COLORREF(ink));
            let write = |rect: [i32; 4], mut text: Vec<u16>| {
                let [l, t, w, h] = rect;
                let mut r = RECT {
                    left: l - area[0],
                    top: t - area[1],
                    right: l - area[0] + w,
                    bottom: t - area[1] + h,
                };
                DrawTextW(
                    dc,
                    &mut text,
                    &mut r,
                    DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX,
                );
            };
            badges.iter().for_each(|b| write(b.rect, text(b.n)));
            if let Some(g) = grid.as_ref().filter(|g| !g.letters.is_empty()) {
                SelectObject(dc, small.into());
                g.letters
                    .iter()
                    .for_each(|b| write(b.rect, vec![numbers::letter(b.n) as u16]));
            }
            let _ = GdiFlush();
            crate::pointer::restore_alpha(pixels, &opaque);
            #[cfg(test)]
            tests::LAST.with(|l| *l.borrow_mut() = Some((area, pixels.to_vec())));
            let blend = BLENDFUNCTION {
                BlendOp: AC_SRC_OVER as u8,
                BlendFlags: 0,
                SourceConstantAlpha: if quiet == Some(false) {
                    numbers::QUIET_ALPHA
                } else {
                    255
                },
                AlphaFormat: AC_SRC_ALPHA as u8,
            };
            let shown = UpdateLayeredWindow(
                hwnd,
                None,
                Some(&POINT { x: area[0], y: area[1] }),
                Some(&SIZE {
                    cx: area[2],
                    cy: area[3],
                }),
                Some(dc),
                Some(&POINT { x: 0, y: 0 }),
                COLORREF(0),
                Some(&blend),
                ULW_ALPHA,
            );
            SelectObject(dc, old);
            let _ = DeleteObject(bitmap.into());
            shown.ok()
        });
        SelectObject(dc, old_font);
        let _ = DeleteObject(font.into());
        let _ = DeleteObject(small.into());
        let _ = DeleteDC(dc);
        done
    }
}

unsafe extern "system" fn proc(hwnd: HWND, msg: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    match msg {
        WM_PAGE_MOVES => {
            change(|q, now| q.scroll(now));
            LRESULT(0)
        }
        WM_TIMER if wparam.0 == TIMER => {
            update();
            LRESULT(0)
        }
        WM_NCHITTEST => LRESULT(HTTRANSPARENT as isize),
        WM_MOUSEACTIVATE => LRESULT(MA_NOACTIVATE as isize),
        // SAFETY: the default handling for this thread's window.
        _ => unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) },
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    thread_local! {
        /// The last picture shown (area, BGRA), for a look at it: screen
        /// capture leaves the window out.
        pub(crate) static LAST: RefCell<Option<([i32; 4], Vec<u8>)>> = const { RefCell::new(None) };
    }

    /// The picture for the boxes in GLIDER_NUMBERS_IN ("x y w h" lines, or
    /// "x y w h number"),
    /// drawn but never shown; it goes to GLIDER_NUMBERS_OUT. With
    /// GLIDER_NUMBERS_GRID they are the squares of a grid, magnified when
    /// GLIDER_NUMBERS_ZOOM says what they divide. Run by hand.
    #[test]
    #[ignore]
    fn numbers_for_a_layout() {
        use windows::Win32::System::LibraryLoader::GetModuleHandleW;
        super::super::init().unwrap();
        let text = std::fs::read_to_string(std::env::var("GLIDER_NUMBERS_IN").unwrap()).unwrap();
        let marks: Vec<NumberMark> = text
            .lines()
            .zip(1u32..)
            .map(|(l, n)| {
                let v: Vec<f64> = l.split_whitespace().map(|v| v.parse().unwrap()).collect();
                NumberMark {
                    n: v.get(4).map_or(n, |n| *n as u32),
                    x: v[0],
                    y: v[1],
                    w: v[2],
                    h: v[3],
                }
            })
            .collect();
        // SAFETY: a window this thread owns, never shown.
        unsafe {
            init(GetModuleHandleW(None).unwrap().into()).unwrap();
            let t = std::time::Instant::now();
            let zoom = std::env::var("GLIDER_NUMBERS_ZOOM").ok().map(|z| {
                let v: Vec<f64> = z.split_whitespace().map(|v| v.parse().unwrap()).collect();
                [v[0], v[1], v[2], v[3]]
            });
            let scene = match std::env::var("GLIDER_NUMBERS_GRID") {
                Ok(_) => Scene::Squares {
                    cells: &marks,
                    zoom,
                    parts: zoom.is_none(),
                },
                // GLIDER_NUMBERS_QUIET: "clear", or anything else for faint.
                Err(_) => match std::env::var("GLIDER_NUMBERS_QUIET") {
                    Ok(how) => Scene::Staying {
                        marks: &marks,
                        clear: how == "clear",
                    },
                    Err(_) => Scene::Marks(&marks),
                },
            };
            draw(WINDOW.with(|v| v.borrow().unwrap()), scene, 1.0).unwrap();
            println!("{} drawn in {} ms", marks.len(), t.elapsed().as_millis());
        }
        let (area, pixels) = LAST.with(|l| l.borrow().clone()).unwrap();
        let mut out: Vec<u8> = area.iter().flat_map(|v| v.to_le_bytes()).collect();
        out.extend(pixels);
        std::fs::write(std::env::var("GLIDER_NUMBERS_OUT").unwrap(), out).unwrap();
    }

    /// Numbers on the window in front, as "show numbers" puts them; their
    /// picture goes to GLIDER_NUMBERS_OUT (left top width height, then BGRA).
    /// Run by hand: `cargo test -p glider-windows --lib numbers_on_a_real_page
    /// -- --ignored --nocapture`.
    #[test]
    #[ignore]
    fn numbers_on_a_real_page() {
        use glider_client_core::backend::{Accessibility, Input};
        use windows::Win32::System::LibraryLoader::GetModuleHandleW;
        super::super::init().unwrap();
        // SAFETY: this module's handle, and plain metrics.
        let (w, h) = unsafe {
            init(GetModuleHandleW(None).unwrap().into()).unwrap();
            (GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN))
        };
        let target = super::super::input::WinInput::default().frontmost().unwrap();
        let mut ax = super::super::ax::WinAx::new(false).unwrap();
        let (region, frame) = ([0.0, 0.0, w as f64, h as f64], [w as u32, h as u32]);
        let mut rows = Vec::new();
        for _ in 0..6 {
            let t = std::time::Instant::now();
            rows = glider_client_core::privacy::clickable(&ax.tree(target, region, frame).unwrap(), target, frame);
            println!("{} controls in {} ms", rows.len(), t.elapsed().as_millis());
            std::thread::sleep(std::time::Duration::from_millis(400));
        }
        let marks: Vec<NumberMark> = rows
            .iter()
            .map(|r| NumberMark {
                n: r.n.unwrap(),
                x: r.x as f64,
                y: r.y as f64,
                w: r.w as f64,
                h: r.h as f64,
            })
            .collect();
        let t = std::time::Instant::now();
        show(&marks, 1.0);
        println!("drawn in {} ms", t.elapsed().as_millis());
        std::thread::sleep(std::time::Duration::from_millis(700));
        let (area, pixels) = LAST.with(|l| l.borrow().clone()).unwrap();
        let mut out: Vec<u8> = area.iter().flat_map(|v| v.to_le_bytes()).collect();
        out.extend(pixels);
        std::fs::write(std::env::var("GLIDER_NUMBERS_OUT").unwrap(), out).unwrap();
        hide();
    }

    /// On a real desktop: a click on a number goes through to the control
    /// under it, and screen capture leaves the numbers out. Shows two for a
    /// moment, in the window `pointer::create` made.
    pub(crate) fn a_click_goes_through_a_number_and_capture_leaves_it_out() {
        let mark = |n, x| NumberMark {
            n,
            x,
            y: 420.0,
            w: 80.0,
            h: 24.0,
        };
        show(&[mark(7, 300.0), mark(12, 500.0)], 1.0);
        let hwnd = WINDOW.with(|v| v.borrow().unwrap());
        // SAFETY: plain queries on a window this thread owns.
        unsafe {
            assert!(IsWindowVisible(hwnd).as_bool());
            let mut r = RECT::default();
            GetWindowRect(hwnd, &mut r).unwrap();
            assert!(r.left < 300 && r.right <= 500 && r.right > 460, "{r:?}");
            assert_ne!(
                WindowFromPoint(POINT {
                    x: r.left + 8,
                    y: r.top + 8
                }),
                hwnd
            );
            let mut affinity = 0u32;
            GetWindowDisplayAffinity(hwnd, &mut affinity).unwrap();
            assert_eq!(affinity, WDA_EXCLUDEFROMCAPTURE.0);
            show(&[], 1.0);
            assert!(!IsWindowVisible(hwnd).as_bool());
            // Those that stay go at once when the page moves, and come back
            // with the next ones.
            let stay = || show_quiet(vec![mark(7, 300.0), mark(12, 500.0)], 1.0);
            stay();
            assert!(IsWindowVisible(hwnd).as_bool());
            SendMessageW(hwnd, WM_PAGE_MOVES, None, None);
            stay();
            assert!(!IsWindowVisible(hwnd).as_bool(), "read while it moved");
            std::thread::sleep(std::time::Duration::from_millis(350));
            stay();
            assert!(IsWindowVisible(hwnd).as_bool());
            show_quiet(Vec::new(), 1.0);
            assert!(!IsWindowVisible(hwnd).as_bool());
        }
    }
}
