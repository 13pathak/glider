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
    AC_SRC_ALPHA, AC_SRC_OVER, ANTIALIASED_QUALITY, BI_RGB, BITMAPINFO, BITMAPINFOHEADER, BLENDFUNCTION, BitBlt,
    CLIP_DEFAULT_PRECIS, CreateCompatibleDC, CreateDIBSection, CreateFontW, DEFAULT_CHARSET, DIB_RGB_COLORS, DT_CENTER,
    DT_NOPREFIX, DT_SINGLELINE, DT_VCENTER, DeleteDC, DeleteObject, DrawTextW, FONT_WEIGHT, FW_BOLD, FW_SEMIBOLD,
    GdiFlush, GetDC, GetMonitorInfoW, GetTextExtentPoint32W, HALFTONE, HBITMAP, HDC, HFONT, HGDIOBJ,
    MONITOR_DEFAULTTONEAREST, MONITORINFO, MonitorFromPoint, OUT_DEFAULT_PRECIS, ReleaseDC, SRCCOPY, SelectObject,
    SetBkMode, SetBrushOrgEx, SetStretchBltMode, SetTextColor, StretchBlt, TRANSPARENT,
};
use windows::Win32::UI::WindowsAndMessaging::*;
use windows::core::w;

use crate::numbers::{self, Badge, Grid};
use crate::tags::{self, Picture, Quiet, Stencil, Tag};

thread_local! {
    static WINDOW: RefCell<Option<HWND>> = const { RefCell::new(None) };
    static STAYING: RefCell<Option<Staying>> = const { RefCell::new(None) };
}

/// The numbers that stay on screen, while the window shows them.
struct Staying {
    tags: Vec<Tag>,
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
#[derive(Clone, Copy)]
enum Scene<'a> {
    /// Numbers beside their controls.
    Marks(&'a [NumberMark]),
    /// The numbers that stay, where the page is empty; `clear`: easy to read,
    /// for a user who is speaking.
    Staying { tags: &'a [Tag], clear: bool },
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
pub fn show_quiet(marks: &[NumberMark], wraps: &[u32], scale: f64) {
    if marks.is_empty() {
        return hide();
    }
    STAYING.with(|s| {
        let mut s = s.borrow_mut();
        let was = s.take();
        let before = was.as_ref().map(|w| w.tags.as_slice()).unwrap_or_default();
        // SAFETY: a copy of the screen in GDI objects made and freed there.
        let tags = unsafe { settled(marks, wraps, scale, before) };
        let mut now = match was {
            // Drawn already: nothing to do but to bring them back.
            Some(was) if was.tags == tags && was.scale == scale => was,
            Some(was) => Staying {
                tags,
                scale,
                drawn: None,
                ..was
            },
            None => Staying {
                tags,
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
                    Some(clear) => put(Scene::Staying { tags: &s.tags, clear }, s.scale),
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

fn font(points: f64, weight: FONT_WEIGHT, scale: f64) -> HFONT {
    // SAFETY: a new font; the caller deletes it.
    unsafe {
        CreateFontW(
            -((points * scale).round() as i32),
            0,
            0,
            0,
            weight.0 as i32,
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
    }
}

fn digits(n: u32) -> Vec<u16> {
    n.to_string().encode_utf16().collect()
}

/// A number's box: its text, and room at the sides and above and below.
///
/// SAFETY: `dc` is live and has the font selected.
unsafe fn boxed(dc: HDC, n: u32, [side, tall]: [f64; 2], scale: f64) -> (i32, i32) {
    let mut s = SIZE::default();
    // SAFETY: as above; the size is this frame's.
    unsafe {
        let _ = GetTextExtentPoint32W(dc, &digits(n), &mut s);
    }
    (s.cx + (side * scale) as i32, s.cy + (tall * scale) as i32)
}

/// Every display together (left, top, width, height).
fn displays() -> [i32; 4] {
    // SAFETY: plain metrics.
    unsafe {
        [
            GetSystemMetrics(SM_XVIRTUALSCREEN),
            GetSystemMetrics(SM_YVIRTUALSCREEN),
            GetSystemMetrics(SM_CXVIRTUALSCREEN),
            GetSystemMetrics(SM_CYVIRTUALSCREEN),
        ]
    }
}

/// A 32-bit picture, top-down, selected into `dc`: what was there before, and
/// its pixels.
///
/// SAFETY: `dc` is a live memory DC. The pixels live as long as the bitmap.
unsafe fn canvas<'a>(dc: HDC, w: i32, h: i32) -> Option<(HBITMAP, HGDIOBJ, &'a mut [u8])> {
    let info = BITMAPINFO {
        bmiHeader: BITMAPINFOHEADER {
            biSize: size_of::<BITMAPINFOHEADER>() as u32,
            biWidth: w,
            biHeight: -h, // top-down
            biPlanes: 1,
            biBitCount: 32,
            biCompression: BI_RGB.0,
            ..Default::default()
        },
        ..Default::default()
    };
    let mut bits: *mut core::ffi::c_void = std::ptr::null_mut();
    // SAFETY: as above.
    unsafe {
        let bitmap = CreateDIBSection(Some(dc), &info, DIB_RGB_COLORS, &mut bits, None, 0).ok()?;
        if bits.is_null() {
            let _ = DeleteObject(bitmap.into());
            return None;
        }
        let old = SelectObject(dc, bitmap.into());
        Some((
            bitmap,
            old,
            std::slice::from_raw_parts_mut(bits as *mut u8, (w * h) as usize * 4),
        ))
    }
}

/// The font, and the room around the digits, of the numbers that stay.
const STAY_POINTS: f64 = 10.0;
const STAY_ROOM: [f64; 2] = [7.0, 0.0];

/// Where the numbers that stay go, by what the screen shows there now. The
/// picture never leaves this function; Glider's own windows are not in it.
///
/// SAFETY: only GDI objects made and freed here.
unsafe fn settled(marks: &[NumberMark], wraps: &[u32], scale: f64, was: &[Tag]) -> Vec<Tag> {
    let whole = displays();
    let room = (40.0 * scale) as i32;
    let edge = |v: &dyn Fn(&NumberMark) -> f64| {
        marks
            .iter()
            .map(v)
            .fold((f64::MAX, f64::MIN), |a, v| (a.0.min(v), a.1.max(v)))
    };
    let (l, t) = (edge(&|m| m.x).0 as i32 - room, edge(&|m| m.y).0 as i32 - room);
    let (r, b) = (
        edge(&|m| m.x + m.w).1 as i32 + room,
        edge(&|m| m.y + m.h).1 as i32 + room,
    );
    let (l, t) = (l.max(whole[0]), t.max(whole[1]));
    let (w, h) = (r.min(whole[0] + whole[2]) - l, b.min(whole[1] + whole[3]) - t);
    if w <= 0 || h <= 0 {
        return Vec::new();
    }
    // SAFETY: as above.
    unsafe {
        let screen = GetDC(None);
        let dc = CreateCompatibleDC(Some(screen));
        let mut out = Vec::new();
        if let Some((bitmap, old, px)) = canvas(dc, w, h) {
            // A copy that fails leaves the picture empty: every place is free.
            let _ = BitBlt(dc, 0, 0, w, h, Some(screen), l, t, SRCCOPY);
            let _ = GdiFlush();
            let pic = Picture {
                area: [l, t, w, h],
                px: px.to_vec(),
            };
            let font = font(STAY_POINTS, FW_SEMIBOLD, scale);
            let old_font = SelectObject(dc, font.into());
            out = tags::settle(marks, wraps, &|n| boxed(dc, n, STAY_ROOM, scale), &pic, scale, was);
            SelectObject(dc, old_font);
            let _ = DeleteObject(font.into());
            SelectObject(dc, old);
            let _ = DeleteObject(bitmap.into());
        }
        let _ = DeleteDC(dc);
        ReleaseDC(None, screen);
        out
    }
}

/// The digits of a number that stays, drawn large: made small again they are
/// evenly thick and exactly in the middle, which GDI's own are not at 10
/// points.
///
/// SAFETY: `like` is a live DC.
unsafe fn stencil(like: HDC, n: u32, scale: f64) -> Option<Stencil> {
    // SAFETY: as above; GDI objects made and freed here.
    unsafe {
        let dc = CreateCompatibleDC(Some(like));
        let font = font(STAY_POINTS, FW_SEMIBOLD, scale * tags::FINE as f64);
        let old_font = SelectObject(dc, font.into());
        let (w, h) = boxed(dc, n, [2.0, 0.0], scale);
        let out = canvas(dc, w, h).and_then(|(bitmap, old, px)| {
            SetBkMode(dc, TRANSPARENT);
            SetTextColor(dc, COLORREF(0x00FF_FFFF));
            let mut r = RECT {
                left: 0,
                top: 0,
                right: w,
                bottom: h,
            };
            DrawTextW(
                dc,
                &mut digits(n),
                &mut r,
                DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX,
            );
            let _ = GdiFlush();
            let made = Stencil::new(w, px.chunks_exact(4).map(|p| p[1]).collect());
            SelectObject(dc, old);
            let _ = DeleteObject(bitmap.into());
            made
        });
        SelectObject(dc, old_font);
        let _ = DeleteObject(font.into());
        let _ = DeleteDC(dc);
        out
    }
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
        let (points, weight) = match scene {
            Scene::Squares { .. } => (15.0, FW_BOLD),
            Scene::Marks(_) => (11.5, FW_BOLD),
            Scene::Staying { .. } => (STAY_POINTS, FW_SEMIBOLD),
        };
        let (font, small) = (font(points, weight, scale), font(LETTER, FW_BOLD, scale));
        let old_font = SelectObject(dc, font.into());
        let size = |n: u32| boxed(dc, n, [7.0, 1.0], scale);
        let letter = ((15.0 * scale).round() as i32, (15.0 * scale).round() as i32);
        let (badges, grid): (Vec<Badge>, Option<Grid>) = match scene {
            Scene::Marks(marks) => (numbers::layout(marks, &size, displays()), None),
            Scene::Staying { tags, .. } => (tags.iter().map(|t| t.badge).collect(), None),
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
            let (bitmap, old, pixels) = canvas(dc, area[2], area[3])?;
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
            let opaque = match (&grid, scene) {
                (Some(g), _) => {
                    numbers::paint_lines(pixels, g, scale);
                    numbers::paint_grid(pixels, g, scale)
                }
                (None, Scene::Staying { tags, clear }) => tags::paint(pixels, tags, area, scale, clear),
                (None, _) => numbers::paint_numbers(pixels, &badges, area, scale),
            };
            SetBkMode(dc, TRANSPARENT);
            SetTextColor(dc, COLORREF(0x000A_0C10));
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
            if let Scene::Staying { tags, clear } = scene {
                for t in tags {
                    if let Some(stencil) = stencil(dc, t.badge.n, scale) {
                        let ink = if clear { tags::CLEAR_INK } else { t.ink };
                        tags::write(pixels, area, t.badge.rect, &stencil, ink);
                    }
                }
            } else {
                badges.iter().for_each(|b| write(b.rect, digits(b.n)));
            }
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
                SourceConstantAlpha: 255,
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
            let stay;
            let scene = match std::env::var("GLIDER_NUMBERS_GRID") {
                Ok(_) => Scene::Squares {
                    cells: &marks,
                    zoom,
                    parts: zoom.is_none(),
                },
                // GLIDER_NUMBERS_QUIET: "clear", or anything else for faint.
                Err(_) => match std::env::var("GLIDER_NUMBERS_QUIET") {
                    Ok(how) => {
                        stay = settled(&marks, &[], 1.0, &[]);
                        Scene::Staying {
                            tags: &stay,
                            clear: how == "clear",
                        }
                    }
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
            let stay = || show_quiet(&[mark(7, 300.0), mark(12, 500.0)], &[], 1.0);
            stay();
            assert!(IsWindowVisible(hwnd).as_bool());
            SendMessageW(hwnd, WM_PAGE_MOVES, None, None);
            stay();
            assert!(!IsWindowVisible(hwnd).as_bool(), "read while it moved");
            std::thread::sleep(std::time::Duration::from_millis(350));
            stay();
            assert!(IsWindowVisible(hwnd).as_bool());
            show_quiet(&[], &[], 1.0);
            assert!(!IsWindowVisible(hwnd).as_bool());
        }
    }
}
