//! The Ask panel keeps real Win32 edits, buttons and keyboard navigation.
//! Only the surfaces and button faces are custom drawn.
use super::*;
use windows::Win32::Foundation::{COLORREF, HINSTANCE, RECT};
use windows::Win32::Graphics::Gdi::*;
use windows::Win32::UI::Controls::{DRAWITEMSTRUCT, ODS_DISABLED, ODS_FOCUS, ODS_SELECTED};

const WIDTH: i32 = 608;
const HEIGHT: i32 = 490;
const PAPER: u32 = 0xf7f7f5;
const WHITE: u32 = 0xffffff;
const INK: u32 = 0x20232b;
const MUTED: u32 = 0x585f6d;
const LINE: u32 = 0xdfe0e2;
const ORANGE: u32 = 0xff663b;

thread_local! {
    static SETTINGS: Cell<bool> = const { Cell::new(false) };
    static QUESTION: Cell<bool> = const { Cell::new(false) };
    /// A key is in Credential Manager: Settings says so, never showing it.
    static KEY_SAVED: Cell<bool> = const { Cell::new(false) };
    static SHORTCUT: Cell<bool> = const { Cell::new(true) };
    static FONTS: Cell<[HFONT; 4]> = Cell::new([HFONT::default(); 4]);
}

pub(super) fn settings_open() -> bool {
    SETTINGS.get()
}
pub(super) fn shortcut_unavailable() {
    SHORTCUT.set(false);
}

pub(super) fn key_saved(saved: bool) {
    KEY_SAVED.set(saved);
    if let Some(ui) = UI.get() {
        // SAFETY: controls this thread owns.
        unsafe {
            let _ = EnableWindow(ui.key_remove, saved);
            let _ = InvalidateRect(Some(ui.key), None, true);
        }
    }
}

pub(super) fn build(window: HWND, instance: HINSTANCE) -> Result<(), String> {
    // SAFETY: all controls belong to this thread and copy their initial text.
    unsafe {
        let child = |class, caption: &str, style, id: i32| {
            let caption = wide(caption);
            CreateWindowExW(
                WINDOW_EX_STYLE::default(),
                class,
                PCWSTR(caption.as_ptr()),
                WS_CHILD | WINDOW_STYLE(style),
                0,
                0,
                0,
                0,
                Some(window),
                Some(HMENU(id as usize as *mut _)),
                Some(instance),
                None,
            )
            .map_err(|e| format!("Could not create a Glider control: {e}"))
        };
        let tab = WS_TABSTOP.0;
        let button = |caption, id| child(w!("BUTTON"), caption, tab | BS_OWNERDRAW as u32, id);
        let heading = child(w!("STATIC"), "What should I do?", 0, -1)?;
        let request = child(w!("EDIT"), "", tab | ES_AUTOHSCROLL as u32, ID_REQUEST)?;
        let go = button("Run task", ID_GO)?;
        let live = button(LIVE_START_LABEL, ID_LIVE)?;
        let stop = button("Stop", ID_STOP)?;
        let settings = button("Settings", ID_SETTINGS)?;
        let log = child(
            w!("EDIT"),
            "Glider will ask before using your mouse and keyboard.\r\nYou can take over at any time by moving the mouse or typing.",
            tab | (ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL) as u32 | WS_VSCROLL.0,
            ID_LOG,
        )?;
        let key_label = child(w!("STATIC"), "Gemini key", 0, -1)?;
        let key = child(w!("EDIT"), "", tab | (ES_AUTOHSCROLL | ES_PASSWORD) as u32, ID_KEY)?;
        let key_save = button("Save", ID_KEY_SAVE)?;
        let key_remove = button("Remove", ID_KEY_REMOVE)?;
        let key_page = button("Get a key", ID_KEY_PAGE)?;
        let private_label = child(w!("STATIC"), "Limit to one app (optional)", 0, -1)?;
        let private = child(w!("EDIT"), "", tab | ES_AUTOHSCROLL as u32, ID_PRIVATE)?;
        let safety_label = child(w!("STATIC"), "Safety checks", 0, -1)?;
        let safety = child(
            w!("COMBOBOX"),
            "",
            tab | WS_VSCROLL.0 | CBS_DROPDOWNLIST as u32,
            ID_SAFETY,
        )?;
        let show_pointer = child(
            w!("BUTTON"),
            "Show Glider’s pointer and drawings",
            tab | BS_AUTOCHECKBOX as u32,
            ID_SHOW_POINTER,
        )?;
        let keep_numbers = child(
            w!("BUTTON"),
            tray::KEEP_NUMBERS_LABEL,
            tab | BS_AUTOCHECKBOX as u32,
            ID_KEEP_NUMBERS,
        )?;
        // Confirmation buttons deliberately have no tab stop or default action.
        let prompt = child(w!("STATIC"), "", 0x80, -1)?; // SS_NOPREFIX preserves ampersands
        let allow = child(w!("BUTTON"), "Allow", BS_OWNERDRAW as u32, ID_ALLOW)?;
        let deny = child(w!("BUTTON"), "No", BS_OWNERDRAW as u32, ID_DENY)?;
        for field in [request, private, key] {
            let _ = windows::Win32::UI::Shell::SetWindowSubclass(field, Some(edit_hint), 1, 0);
        }
        for (label, _, _) in tray::SAFETY_CHOICES {
            let text = wide(label);
            SendMessageW(safety, CB_ADDSTRING, None, Some(LPARAM(text.as_ptr() as isize)));
        }
        let (choice, kept) = crate::kept_safety::at_start(crate::kept_safety::default_path().as_deref());
        SendMessageW(safety, CB_SETCURSEL, Some(WPARAM(choice)), None);
        SendMessageW(show_pointer, BM_SETCHECK, Some(WPARAM(BST_CHECKED)), None);
        if crate::kept_safety::numbers_stay(crate::kept_safety::default_path().as_deref()) {
            SendMessageW(keep_numbers, BM_SETCHECK, Some(WPARAM(BST_CHECKED)), None);
        }
        let _ = EnableWindow(stop, false);
        let _ = EnableWindow(key_remove, false);
        let ui = Ui {
            window,
            heading,
            request,
            go,
            live,
            stop,
            settings,
            log,
            key_label,
            key,
            key_save,
            key_remove,
            key_page,
            private_label,
            private,
            safety_label,
            safety,
            show_pointer,
            keep_numbers,
            prompt,
            allow,
            deny,
        };
        UI.set(Some(ui));
        layout(&ui, None);
        for h in [heading, request, go, live, stop, settings, log] {
            let _ = ShowWindow(h, SW_SHOWNA);
        }
        if let Err(e) = kept {
            log_line(&e);
        }
    }
    Ok(())
}

// A cue for the single-line edits, including on machines using
// Common Controls v5. It is never part of the user's request.
unsafe extern "system" fn edit_hint(h: HWND, msg: u32, w: WPARAM, l: LPARAM, _: usize, _: usize) -> LRESULT {
    // SAFETY: installed on our edit controls only. A WM_PRINTCLIENT DC
    // is borrowed, whereas the DC for ordinary painting must be released.
    unsafe {
        let result = windows::Win32::UI::Shell::DefSubclassProc(h, msg, w, l);
        if matches!(msg, WM_CHAR | WM_CUT | WM_PASTE | WM_CLEAR | WM_UNDO | WM_SETTEXT) {
            let _ = InvalidateRect(Some(h), None, true);
        }
        if matches!(msg, WM_PAINT | WM_PRINTCLIENT) && GetWindowTextLengthW(h) == 0 {
            let (hint, font) = match GetDlgCtrlID(h) {
                ID_REQUEST => ("Try “Open Notepad and type Hello”", 2),
                ID_KEY if KEY_SAVED.get() => ("Saved on this PC", 0),
                ID_KEY => ("Paste your key", 0),
                _ => ("e.g. notepad.exe", 0),
            };
            let dc = if msg == WM_PAINT { GetDC(Some(h)) } else { HDC(w.0 as _) };
            let mut r = RECT::default();
            let _ = GetClientRect(h, &mut r);
            r.left = scale(GetDpiForWindow(h) as i32, 3);
            label(dc, r, hint, font, 0x737784, DT_LEFT);
            if msg == WM_PAINT {
                ReleaseDC(Some(h), dc);
            }
        }
        result
    }
}

fn scale(dpi: i32, v: i32) -> i32 {
    (v * dpi + 48) / 96
}

fn layout(ui: &Ui, position: Option<RECT>) {
    // SAFETY: resize only owned windows. Keep the old fonts alive until all
    // controls have selected the new ones on a monitor change.
    unsafe {
        let dpi = GetDpiForWindow(ui.window).max(96) as i32;
        let s = |n| scale(dpi, n);
        let fonts = [(15, 400), (15, 600), (20, 400), (25, 700)].map(|(size, weight)| {
            CreateFontW(
                -s(size),
                0,
                0,
                0,
                weight,
                0,
                0,
                0,
                DEFAULT_CHARSET,
                OUT_DEFAULT_PRECIS,
                CLIP_DEFAULT_PRECIS,
                CLEARTYPE_QUALITY,
                0,
                w!("Segoe UI"),
            )
        });
        let old = FONTS.replace(fonts);
        let mut rect = RECT {
            right: s(WIDTH),
            bottom: s(HEIGHT),
            ..Default::default()
        };
        let _ = AdjustWindowRectExForDpi(
            &mut rect,
            WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX,
            false,
            WINDOW_EX_STYLE::default(),
            dpi as u32,
        );
        let pos = position.unwrap_or_default();
        let flags = SWP_NOZORDER
            | SWP_NOACTIVATE
            | if position.is_none() {
                SWP_NOMOVE
            } else {
                SET_WINDOW_POS_FLAGS(0)
            };
        let _ = SetWindowPos(
            ui.window,
            None,
            pos.left,
            pos.top,
            rect.right - rect.left,
            rect.bottom - rect.top,
            flags,
        );
        for (h, x, y, width, height, font) in [
            (ui.settings, 474, 18, 110, 36, 1),
            (ui.heading, 44, 91, 510, 21, 1),
            (ui.request, 44, 118, 520, 33, 2),
            (ui.live, 308, 174, 126, 38, 1),
            (ui.go, 444, 174, 120, 38, 1),
            (ui.prompt, 44, 92, 520, 76, 0),
            (ui.deny, 342, 174, 96, 38, 1),
            (ui.allow, 448, 174, 116, 38, 1),
            (ui.log, 40, 290, 528, 116, 0),
            (ui.stop, 502, 437, 82, 34, 1),
            (ui.key_label, 40, 257, 115, 23, 1),
            (ui.key, 170, 257, 162, 23, 0),
            (ui.key_save, 352, 251, 54, 34, 1),
            (ui.key_remove, 412, 251, 70, 34, 1),
            (ui.key_page, 488, 251, 80, 34, 1),
            (ui.private_label, 40, 301, 228, 23, 1),
            (ui.private, 284, 301, 272, 23, 0),
            (ui.safety_label, 40, 342, 115, 22, 1),
            (ui.safety, 160, 340, 408, 200, 0),
            (ui.show_pointer, 40, 371, 480, 22, 0),
            (ui.keep_numbers, 40, 395, 480, 22, 0),
        ] {
            SendMessageW(h, WM_SETFONT, Some(WPARAM(fonts[font].0 as usize)), Some(LPARAM(0)));
            let _ = SetWindowPos(h, None, s(x), s(y), s(width), s(height), SWP_NOZORDER | SWP_NOACTIVATE);
        }
        for font in old {
            if !font.0.is_null() {
                let _ = DeleteObject(font.into());
            }
        }
        redraw(ui);
    }
}

pub(super) fn dispose() {
    UI.set(None);
    for font in FONTS.replace([HFONT::default(); 4]) {
        // SAFETY: the window's UI thread owns the fonts.
        if !font.0.is_null() {
            let _ = unsafe { DeleteObject(font.into()) };
        }
    }
}

pub(super) fn redraw(ui: &Ui) {
    // SAFETY: invalidation posts a paint to this window's thread.
    let _ = unsafe { InvalidateRect(Some(ui.window), None, false) };
}

fn visible(controls: &[HWND], show: bool) {
    for &h in controls {
        // SAFETY: only child controls owned by the panel.
        let _ = unsafe { ShowWindow(h, if show { SW_SHOWNA } else { SW_HIDE }) };
    }
}

pub(super) fn settings(ui: &Ui, open: bool) {
    if SETTINGS.replace(open) == open {
        return;
    }
    visible(&[ui.log], !open);
    visible(
        &[
            ui.key_label,
            ui.key,
            ui.key_save,
            ui.key_remove,
            ui.key_page,
            ui.private_label,
            ui.private,
            ui.safety_label,
            ui.safety,
            ui.show_pointer,
            ui.keep_numbers,
        ],
        open,
    );
    // SAFETY: the button copies the literal. Restore focus to the request on Done.
    unsafe {
        let _ = SetWindowTextW(ui.settings, if open { w!("Done") } else { w!("Settings") });
        let _ = SetFocus(Some(match (open, KEY_SAVED.get()) {
            (false, _) => ui.request,
            (true, false) => ui.key,
            (true, true) => ui.private,
        }));
        // An empty field shows its cue again.
        let _ = InvalidateRect(Some(ui.request), None, true);
    }
    redraw(ui);
}

pub(super) fn confirm(ui: &Ui, on: bool) {
    QUESTION.set(on);
    visible(&[ui.request, ui.heading, ui.live, ui.go], !on);
    visible(&[ui.prompt, ui.allow, ui.deny], on);
    redraw(ui);
}

// Colours above are written in RGB. COLORREF uses BGR.
fn rgb(n: u32) -> COLORREF {
    COLORREF(n.swap_bytes() >> 8)
}

fn surface(dc: HDC, colour: u32) -> HBRUSH {
    // SAFETY: the DC belongs to this paint operation. Stock objects are borrowed.
    unsafe {
        SetDCBrushColor(dc, rgb(colour));
        HBRUSH(GetStockObject(DC_BRUSH).0)
    }
}

fn rounded(dc: HDC, r: RECT, radius: i32, fill: u32, border: u32) {
    // SAFETY: restore both DC objects before returning the DC to Windows.
    unsafe {
        let brush = SelectObject(dc, surface(dc, fill).into());
        let pen = SelectObject(dc, GetStockObject(DC_PEN));
        SetDCPenColor(dc, rgb(border));
        let _ = RoundRect(dc, r.left, r.top, r.right, r.bottom, 2 * radius, 2 * radius);
        SelectObject(dc, brush);
        SelectObject(dc, pen);
    }
}

fn label(dc: HDC, mut r: RECT, text: &str, font: usize, colour: u32, align: DRAW_TEXT_FORMAT) {
    // SAFETY: draw a counted string, and restore the old font.
    unsafe {
        let old = SelectObject(dc, FONTS.get()[font].into());
        SetBkMode(dc, TRANSPARENT);
        SetTextColor(dc, rgb(colour));
        let mut text: Vec<_> = text.encode_utf16().collect();
        DrawTextW(
            dc,
            &mut text,
            &mut r,
            DT_SINGLELINE | DT_VCENTER | DT_NOPREFIX | DT_END_ELLIPSIS | align,
        );
        SelectObject(dc, old);
    }
}

fn paint(ui: &Ui, dc: HDC) {
    // SAFETY: the paint DC is valid for this entire call.
    let dpi = unsafe { GetDpiForWindow(ui.window) }.max(96) as i32;
    let s = |v| scale(dpi, v);
    let area = |x, y, w, h| RECT {
        left: s(x),
        top: s(y),
        right: s(x + w),
        bottom: s(y + h),
    };
    let text = |x, y, w, h, t, font, color| label(dc, area(x, y, w, h), t, font, color, DT_LEFT);
    unsafe {
        FillRect(dc, &area(0, 0, WIDTH, HEIGHT), surface(dc, PAPER));
        let icon = GetModuleHandleW(None)
            .and_then(|module| {
                LoadImageW(
                    Some(module.into()),
                    PCWSTR(101 as *const u16),
                    IMAGE_ICON,
                    s(52),
                    s(52),
                    LR_SHARED,
                )
            })
            .map(|handle| HICON(handle.0))
            .unwrap_or_else(|_| app_icon());
        let _ = DrawIconEx(dc, s(21), s(10), icon, s(52), s(52), 0, None, DI_NORMAL);
    }
    text(80, 11, 94, 48, "Glider", 3, INK);
    let (state, fg, bg) = if QUESTION.get() {
        ("Review", 0x963c12, 0xffe8d4)
    } else if LIVE_ON.get() {
        ("Live", 0xa52d24, 0xffe5df)
    } else if RX.with(|r| r.borrow().is_some()) {
        ("Active", 0x923511, 0xffe5d7)
    } else {
        ("Ready", 0x186848, 0xdff3e8)
    };
    rounded(dc, area(170, 23, 88, 26), s(13), bg, bg);
    rounded(dc, area(182, 33, 7, 7), s(4), fg, fg);
    text(196, 22, 62, 27, state, 1, fg);
    rounded(
        dc,
        area(24, 74, 560, 156),
        s(17),
        WHITE,
        if QUESTION.get() { ORANGE } else { 0xd7d8db },
    );
    if !QUESTION.get() {
        unsafe {
            FillRect(dc, &area(44, 159, 520, 1), surface(dc, LINE));
        }
        if SHORTCUT.get() {
            text(44, 174, 40, 38, "Hold", 0, MUTED);
            rounded(dc, area(84, 180, 146, 27), s(6), 0xf6f6f7, LINE);
            label(dc, area(84, 179, 146, 28), HOTKEY_LABEL, 1, INK, DT_CENTER);
            text(238, 174, 68, 38, "to talk", 0, MUTED);
        } else {
            text(44, 174, 256, 38, "Voice shortcut unavailable", 0, MUTED);
        }
    } else {
        text(44, 174, 280, 38, "Press Esc to decline", 1, 0x933b13);
    }

    if SETTINGS.get() {
        rounded(dc, area(24, 242, 560, 181), s(14), WHITE, LINE);
        rounded(dc, area(160, 251, 184, 34), s(7), WHITE, 0xb9bcc0);
        rounded(dc, area(272, 295, 296, 34), s(7), WHITE, 0xb9bcc0);
    } else {
        text(27, 239, 180, 31, "Activity", 1, INK);
        rounded(dc, area(24, 276, 560, 147), s(14), WHITE, LINE);
    }
    let app = text_of(ui.private);
    let scope = if app.trim().is_empty() {
        "All apps".into()
    } else {
        format!("Only {}", app.trim())
    };
    let unrestricted = selected_safety(ui).as_deref() == Some("never_ask");
    let mode = if unrestricted { "Drive · Never ask" } else { "Drive" };
    text(
        26,
        436,
        295,
        36,
        &format!("{mode}   ·   {scope}"),
        1,
        if unrestricted { 0xa52d24 } else { MUTED },
    );
    label(dc, area(317, 436, 170, 36), "Esc twice to stop", 0, MUTED, DT_RIGHT);
}

fn button(ui: &Ui, item: &DRAWITEMSTRUCT) {
    let dc = item.hDC;
    let id = item.CtlID as i32;
    let disabled = item.itemState.0 & ODS_DISABLED.0 != 0;
    let pressed = item.itemState.0 & ODS_SELECTED.0 != 0;
    let (fill, ink, edge) = if disabled {
        (0xe9e9e7, 0x717580, 0xe3e3e2)
    } else if id == ID_GO || id == ID_ALLOW {
        (if pressed { 0xec5428 } else { ORANGE }, 0x241710, 0xf95c2a)
    } else if id == ID_STOP || (id == ID_LIVE && LIVE_ON.get()) {
        (if pressed { 0xffd4cb } else { 0xffebe7 }, 0xa9271e, 0xffc8bd)
    } else {
        (if pressed { 0xe6e7e8 } else { WHITE }, INK, 0xd6d7da)
    };
    let r = item.rcItem;
    let bg = if matches!(id, ID_SETTINGS | ID_STOP) {
        PAPER
    } else {
        WHITE
    };
    // SAFETY: Windows provides a valid button DC and bounds for WM_DRAWITEM.
    unsafe {
        let s = |v| scale(GetDpiForWindow(ui.window) as i32, v);
        FillRect(dc, &r, surface(dc, bg));
        rounded(dc, r, s(10), fill, edge);
        let title = text_of(item.hwndItem);
        let title = match id {
            ID_GO => format!("{title}   ↗"),
            ID_SETTINGS if !SETTINGS.get() => format!("⚙  {title}"),
            ID_LIVE if !LIVE_ON.get() => {
                for (i, height) in [6, 14, 20, 11, 6].into_iter().enumerate() {
                    let left = s(14 + 4 * i as i32);
                    let top = (r.bottom - s(height)) / 2;
                    rounded(
                        dc,
                        RECT {
                            left,
                            top,
                            right: left + s(2),
                            bottom: top + s(height),
                        },
                        s(1),
                        ink,
                        ink,
                    );
                }
                format!("      {title}")
            }
            ID_STOP => format!("▪  {title}"),
            _ => title,
        };
        label(dc, r, &title, 1, ink, DT_CENTER);
        if item.itemState.0 & ODS_FOCUS.0 != 0 {
            let mut focus = r;
            let _ = InflateRect(&mut focus, -s(4), -s(4));
            let _ = DrawFocusRect(dc, &focus);
        }
    }
}

/// The parent owns the non-interactive canvas. Child controls retain
/// their native accessibility roles and focus behaviour.
pub(super) unsafe fn message(window: HWND, msg: u32, w: WPARAM, l: LPARAM) -> LRESULT {
    // SAFETY: called only by the panel window procedure with Win32's
    // message-specific parameters. The DC and pointer borrows never escape.
    unsafe {
        let Some(ui) = UI.get() else {
            return DefWindowProcW(window, msg, w, l);
        };
        match msg {
            WM_PAINT => {
                let mut ps = PAINTSTRUCT::default();
                let dc = BeginPaint(window, &mut ps);
                paint(&ui, dc);
                let _ = EndPaint(window, &ps);
            }
            WM_PRINTCLIENT => paint(&ui, HDC(w.0 as _)),
            WM_ERASEBKGND => return LRESULT(1),
            WM_DRAWITEM if l.0 != 0 && w.0 != 0 => {
                button(&ui, &*(l.0 as *const DRAWITEMSTRUCT));
                return LRESULT(1);
            }
            WM_CTLCOLORSTATIC | WM_CTLCOLOREDIT | WM_CTLCOLORBTN => {
                let dc = HDC(w.0 as _);
                let h = HWND(l.0 as _);
                SetBkColor(dc, rgb(WHITE));
                SetTextColor(dc, rgb(if h == ui.log { MUTED } else { INK }));
                return LRESULT(GetStockObject(WHITE_BRUSH).0 as isize);
            }
            WM_DPICHANGED if l.0 != 0 => layout(&ui, Some(*(l.0 as *const RECT))),
            _ => return DefWindowProcW(window, msg, w, l),
        }
        LRESULT(0)
    }
}
