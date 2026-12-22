//! The "show numbers" window (`crate::numbers` lays the numbers out): one
//! layered window over all of them, topmost, never activated, every click
//! let through, and left out of screen capture (numbers Windows will not
//! hide from capture are never shown). Runs on the tray's UI thread.

use std::cell::RefCell;

use glider_client_core::session::NumberMark;
use windows::Win32::Foundation::{COLORREF, HINSTANCE, HWND, LPARAM, LRESULT, POINT, RECT, SIZE, WPARAM};
use windows::Win32::Graphics::Gdi::{
    AC_SRC_ALPHA, AC_SRC_OVER, ANTIALIASED_QUALITY, BI_RGB, BITMAPINFO, BITMAPINFOHEADER, BLENDFUNCTION,
    CLIP_DEFAULT_PRECIS, CreateCompatibleDC, CreateDIBSection, CreateFontW, DEFAULT_CHARSET, DIB_RGB_COLORS, DT_CENTER,
    DT_NOPREFIX, DT_SINGLELINE, DT_VCENTER, DeleteDC, DeleteObject, DrawTextW, FW_BOLD, GdiFlush, GetDC,
    GetTextExtentPoint32W, OUT_DEFAULT_PRECIS, ReleaseDC, SelectObject, SetBkMode, SetTextColor, TRANSPARENT,
};
use windows::Win32::UI::WindowsAndMessaging::*;
use windows::core::w;

use crate::numbers::{self, Badge};

thread_local! {
    static WINDOW: RefCell<Option<HWND>> = const { RefCell::new(None) };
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

/// Show exactly these numbers; none hides the window.
pub fn show(marks: &[NumberMark], scale: f64) {
    let Some(hwnd) = WINDOW.with(|v| *v.borrow()) else {
        return;
    };
    if marks.is_empty() {
        return hide();
    }
    // SAFETY: this thread's window, and GDI objects made and freed here.
    unsafe {
        if draw(hwnd, marks, scale).is_none() {
            return hide();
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
    if let Some(hwnd) = WINDOW.with(|v| *v.borrow()) {
        // SAFETY: this thread's window.
        unsafe {
            let _ = ShowWindow(hwnd, SW_HIDE);
        }
    }
}

/// SAFETY: `hwnd` is this thread's layered window.
unsafe fn draw(hwnd: HWND, marks: &[NumberMark], scale: f64) -> Option<()> {
    unsafe {
        let screen = GetDC(None);
        let dc = CreateCompatibleDC(Some(screen));
        ReleaseDC(None, screen);
        if dc.is_invalid() {
            return None;
        }
        let font = CreateFontW(
            -((11.5 * scale).round() as i32),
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
        );
        let old_font = SelectObject(dc, font.into());
        let text = |n: u32| n.to_string().encode_utf16().collect::<Vec<u16>>();
        let size = |n: u32| {
            let mut s = SIZE::default();
            let _ = GetTextExtentPoint32W(dc, &text(n), &mut s);
            (s.cx + (7.0 * scale) as i32, s.cy + (1.0 * scale) as i32)
        };
        let whole = [
            GetSystemMetrics(SM_XVIRTUALSCREEN),
            GetSystemMetrics(SM_YVIRTUALSCREEN),
            GetSystemMetrics(SM_CXVIRTUALSCREEN),
            GetSystemMetrics(SM_CYVIRTUALSCREEN),
        ];
        let badges: Vec<Badge> = numbers::layout(marks, &size, whole);
        let area = numbers::bounds(&badges).filter(|a| a[2] > 0 && a[3] > 0);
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
            let (picture, opaque) = numbers::paint(&badges, area, scale);
            let pixels = std::slice::from_raw_parts_mut(bits as *mut u8, picture.len());
            pixels.copy_from_slice(&picture);
            SetBkMode(dc, TRANSPARENT);
            SetTextColor(dc, COLORREF(0x0010_0C0A));
            for b in &badges {
                let [l, t, w, h] = b.rect;
                let mut r = RECT {
                    left: l - area[0],
                    top: t - area[1],
                    right: l - area[0] + w,
                    bottom: t - area[1] + h,
                };
                DrawTextW(
                    dc,
                    &mut text(b.n),
                    &mut r,
                    DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX,
                );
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
        let _ = DeleteDC(dc);
        done
    }
}

unsafe extern "system" fn proc(hwnd: HWND, msg: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    match msg {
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

    /// The picture for the boxes in GLIDER_NUMBERS_IN ("x y w h" lines),
    /// drawn but never shown; it goes to GLIDER_NUMBERS_OUT. Run by hand.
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
                    n,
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
            draw(WINDOW.with(|v| v.borrow().unwrap()), &marks, 1.0).unwrap();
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
        }
    }
}
