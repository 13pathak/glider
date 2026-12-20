//! The shapes Freefall draws on screen (`crate::ink` draws them), each in
//! its own small layered window: topmost, just under the pointer, never
//! activated, every click let through, and left out of screen capture (a
//! shape Windows will not hide from capture is never shown). Driven by the
//! pointer's timer; everything here runs on the tray's UI thread.

use std::cell::RefCell;

use freefall_client_core::session::Shape;
use windows::Win32::Foundation::{COLORREF, HINSTANCE, HWND, LPARAM, LRESULT, POINT, SIZE, WPARAM};
use windows::Win32::Graphics::Gdi::{
    AC_SRC_ALPHA, AC_SRC_OVER, BI_RGB, BITMAPINFO, BITMAPINFOHEADER, BLENDFUNCTION, CreateCompatibleDC,
    CreateDIBSection, DIB_RGB_COLORS, DeleteDC, DeleteObject, GetDC, HBITMAP, HDC, HGDIOBJ, ReleaseDC, SelectObject,
};
use windows::Win32::UI::WindowsAndMessaging::*;
use windows::core::w;

use crate::ink::{self, Ink};

/// The most shapes on screen at once (macOS: 24); the oldest goes first.
const MAX_SHAPES: usize = 24;

thread_local! {
    static SHAPES: RefCell<Vec<Shown>> = const { RefCell::new(Vec::new()) };
    static CLASS: RefCell<Option<HINSTANCE>> = const { RefCell::new(None) };
}

struct Shown {
    hwnd: HWND,
    ink: Ink,
    scale: f64,
    /// The picture's progress, and the window's alpha, as last shown.
    drawn_k: f64,
    alpha: u8,
    picture: Option<Picture>,
}

struct Picture {
    dc: HDC,
    bitmap: HBITMAP,
    old: HGDIOBJ,
    size: SIZE,
    origin: POINT,
}

impl Drop for Picture {
    fn drop(&mut self) {
        // SAFETY: objects this module created and selected.
        unsafe {
            SelectObject(self.dc, self.old);
            let _ = DeleteObject(self.bitmap.into());
            let _ = DeleteDC(self.dc);
        }
    }
}

impl Drop for Shown {
    fn drop(&mut self) {
        self.picture = None;
        // SAFETY: this thread's window.
        unsafe {
            let _ = DestroyWindow(self.hwnd);
        }
    }
}

/// Register the shapes' window class (once, with the tray).
pub fn init(instance: HINSTANCE) -> Result<(), String> {
    // SAFETY: registering a class for this module's windows.
    unsafe {
        let class = WNDCLASSW {
            lpfnWndProc: Some(proc),
            hInstance: instance,
            lpszClassName: w!("FreefallInk"),
            ..Default::default()
        };
        if RegisterClassW(&class) == 0 {
            return Err("RegisterClassW (ink) failed".into());
        }
    }
    CLASS.with(|c| *c.borrow_mut() = Some(instance));
    Ok(())
}

/// Draw `shape` from now, just under `above` (the pointer). Returns whether
/// it is shown.
pub fn add(shape: &Shape, now: f64, scale: f64, above: HWND) -> bool {
    let Some(instance) = CLASS.with(|c| *c.borrow()) else {
        return false;
    };
    // SAFETY: a window this thread creates and owns.
    let hwnd = unsafe {
        let Ok(hwnd) = CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            w!("FreefallInk"),
            w!("Freefall drawing"),
            WS_POPUP,
            0,
            0,
            1,
            1,
            None,
            None,
            Some(instance),
            None,
        ) else {
            return false;
        };
        // Fail closed: a drawing screen capture could see is never shown.
        if SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE).is_err() {
            let _ = DestroyWindow(hwnd);
            return false;
        }
        hwnd
    };
    let mut s = Shown {
        hwnd,
        ink: Ink::new(shape, now),
        scale,
        drawn_k: -1.0,
        alpha: 0,
        picture: None,
    };
    s.update(now);
    // SAFETY: this thread's windows.
    unsafe {
        let _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);
        let _ = SetWindowPos(hwnd, Some(above), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
    }
    let evicted = SHAPES.with(|v| {
        let mut v = v.borrow_mut();
        v.push(s);
        let over = v.len().saturating_sub(MAX_SHAPES);
        v.drain(..over).collect::<Vec<_>>()
    });
    drop(evicted); // destroyed outside the borrow
    true
}

/// Advance every shape; the ones whose time is up go.
pub fn tick(now: f64) {
    let gone = SHAPES.with(|v| {
        let mut v = v.borrow_mut();
        for s in v.iter_mut() {
            s.update(now);
        }
        let (gone, kept): (Vec<_>, Vec<_>) = v.drain(..).partition(|s| s.ink.gone(now));
        *v = kept;
        gone
    });
    drop(gone);
}

/// Every shape goes (`clear`, the task ended, the pointer was turned off).
pub fn clear() {
    let all = SHAPES.with(|v| std::mem::take(&mut *v.borrow_mut()));
    drop(all);
}

pub fn count() -> usize {
    SHAPES.with(|v| v.borrow().len())
}

impl Shown {
    /// Draw again while the ink is drawn in; otherwise only the window's
    /// alpha changes (the fades).
    fn update(&mut self, now: f64) {
        let k = self.ink.progress(now);
        let alpha = (self.ink.opacity(now) * 255.0).round() as u8;
        if (k - self.drawn_k).abs() > 1e-3 {
            self.drawn_k = k;
            self.picture = render(&ink::picture(&self.ink, k, self.scale)).ok();
        } else if alpha == self.alpha {
            return;
        }
        self.alpha = alpha;
        let Some(p) = self.picture.as_ref() else { return };
        let blend = BLENDFUNCTION {
            BlendOp: AC_SRC_OVER as u8,
            BlendFlags: 0,
            SourceConstantAlpha: alpha,
            AlphaFormat: AC_SRC_ALPHA as u8,
        };
        let src = POINT { x: 0, y: 0 };
        // SAFETY: this thread's window and the picture's own DC.
        unsafe {
            let _ = UpdateLayeredWindow(
                self.hwnd,
                None,
                Some(&p.origin),
                Some(&p.size),
                Some(p.dc),
                Some(&src),
                COLORREF(0),
                Some(&blend),
                ULW_ALPHA,
            );
        }
    }
}

/// The picture in a DIB a layered window can show.
fn render(pic: &ink::InkPicture) -> Result<Picture, String> {
    // SAFETY: GDI objects created here and released in Picture::drop.
    unsafe {
        let screen = GetDC(None);
        let dc = CreateCompatibleDC(Some(screen));
        ReleaseDC(None, screen);
        if dc.is_invalid() {
            return Err("CreateCompatibleDC failed".into());
        }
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
        let mut bits: *mut core::ffi::c_void = std::ptr::null_mut();
        let bitmap = match CreateDIBSection(Some(dc), &info, DIB_RGB_COLORS, &mut bits, None, 0) {
            Ok(b) if !bits.is_null() => b,
            _ => {
                let _ = DeleteDC(dc);
                return Err("CreateDIBSection failed".into());
            }
        };
        let old = SelectObject(dc, bitmap.into());
        std::slice::from_raw_parts_mut(bits as *mut u8, pic.bgra.len()).copy_from_slice(&pic.bgra);
        Ok(Picture {
            dc,
            bitmap,
            old,
            size: SIZE {
                cx: pic.width as i32,
                cy: pic.height as i32,
            },
            origin: POINT {
                x: pic.origin.0,
                y: pic.origin.1,
            },
        })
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
    use freefall_client_core::session::ShapeKind;
    use windows::Win32::Foundation::RECT;

    /// On a real desktop: a click on a drawn shape goes through it (the
    /// input backends use WindowFromPoint), and capture leaves it out.
    /// Shows a small box for a moment.
    pub(crate) fn a_click_on_a_shape_goes_through_and_capture_leaves_it_out(above: HWND) {
        let shape = Shape {
            kind: ShapeKind::Box {
                x: 300.0,
                y: 300.0,
                w: 120.0,
                h: 60.0,
            },
            colour: None,
            life: None,
        };
        assert!(add(&shape, 0.0, 1.0, above));
        tick(1.0);
        let hwnd = SHAPES.with(|v| v.borrow()[0].hwnd);
        // SAFETY: plain queries on a window this thread owns.
        unsafe {
            assert!(IsWindowVisible(hwnd).as_bool());
            let mut rect = RECT::default();
            GetWindowRect(hwnd, &mut rect).unwrap();
            assert!(rect.left < 300 && rect.right > 420 && rect.top < 300 && rect.bottom > 360);
            for at in [POINT { x: 360, y: 300 }, POINT { x: 360, y: 330 }] {
                assert_ne!(WindowFromPoint(at), hwnd, "a click at {at:?} would hit the drawing");
            }
            let mut affinity = 0u32;
            GetWindowDisplayAffinity(hwnd, &mut affinity).unwrap();
            assert_eq!(affinity, WDA_EXCLUDEFROMCAPTURE.0);
            let ex = GetWindowLongPtrW(hwnd, GWL_EXSTYLE) as u32;
            for flag in [WS_EX_TRANSPARENT, WS_EX_NOACTIVATE, WS_EX_LAYERED, WS_EX_TOPMOST] {
                assert!(ex & flag.0 != 0);
            }
        }
        tick(100.0);
        assert_eq!(count(), 0, "gone when its time is up");
        assert!(add(&shape, 0.0, 1.0, above));
        clear();
        assert_eq!(count(), 0);
    }
}
