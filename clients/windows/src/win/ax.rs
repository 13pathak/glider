//! UI Automation on the bound target only: ElementFromHandleBuildCache on each
//! of the target's top-level windows with one cache request (control view,
//! subtree), then `uia::to_ax`. Field values are read afterwards for plain
//! text fields only; a password field, and anything under one, is never read.
//!
//! A Store app is read from its CoreWindow (winlist::owner), never from the
//! frame host that draws every Store app.
//!
//! Acting never touches the pointer: InvokePattern, TogglePattern,
//! SelectionItemPattern, ExpandCollapsePattern, ValuePattern.SetValue and
//! SetFocus on the element the session picked from the table, and as the last
//! press choice LegacyIAccessible DoDefaultAction (classic Win32 controls with
//! none of those patterns). One action is chosen in `uia::plan_act`; never a
//! password field.

use glider_client_core::backend::{Accessibility, AxAction, TextSpots};
use glider_client_core::privacy::{AxNode, TargetBinding};
use glider_client_core::protocol::AxElement;
use glider_client_core::protocol::brain::AxFocus;
use windows::Win32::Foundation::POINT;
use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, CoCreateInstance, CoTaskMemFree};
use windows::Win32::System::Ole::SafeArrayDestroy;
use windows::Win32::UI::Accessibility::{
    CUIAutomation, IUIAutomation, IUIAutomationCacheRequest, IUIAutomationCondition, IUIAutomationElement,
    IUIAutomationElementArray, IUIAutomationExpandCollapsePattern, IUIAutomationInvokePattern,
    IUIAutomationLegacyIAccessiblePattern, IUIAutomationScrollItemPattern, IUIAutomationSelectionItemPattern,
    IUIAutomationTextPattern, IUIAutomationTextRange, IUIAutomationTogglePattern, IUIAutomationValuePattern,
    TextPatternRangeEndpoint_End, TextPatternRangeEndpoint_Start, TextUnit_Character, TreeScope_Subtree,
    UIA_AriaRolePropertyId, UIA_AutomationIdPropertyId, UIA_BoundingRectanglePropertyId, UIA_ClassNamePropertyId,
    UIA_ControlTypePropertyId, UIA_DocumentControlTypeId, UIA_ExpandCollapsePatternId, UIA_HelpTextPropertyId,
    UIA_HyperlinkControlTypeId, UIA_InvokePatternId, UIA_IsDialogPropertyId, UIA_IsEnabledPropertyId,
    UIA_IsOffscreenPropertyId, UIA_IsPasswordPropertyId, UIA_IsTextPatternAvailablePropertyId,
    UIA_LegacyIAccessiblePatternId, UIA_NamePropertyId, UIA_PROPERTY_ID, UIA_ProcessIdPropertyId,
    UIA_ScrollItemPatternId, UIA_SelectionItemPatternId, UIA_TextControlTypeId, UIA_TextPatternId, UIA_TogglePatternId,
    UIA_ValuePatternId, UIA_WindowIsModalPropertyId,
};
use windows::Win32::UI::WindowsAndMessaging::{GA_ROOT, GetAncestor, WindowFromPoint};
use windows::core::{BSTR, Interface};

use super::probe;
use crate::uia::{self, Patterns, UiaAct, UiaElement, control, property};
use crate::{text, winlist};

// The pure module's ids are the SDK's: checked when this compiles for Windows.
const _: () = {
    assert!(UIA_BoundingRectanglePropertyId.0 == property::BOUNDING_RECTANGLE);
    assert!(UIA_ProcessIdPropertyId.0 == property::PROCESS_ID);
    assert!(UIA_ControlTypePropertyId.0 == property::CONTROL_TYPE);
    assert!(UIA_NamePropertyId.0 == property::NAME);
    assert!(UIA_IsEnabledPropertyId.0 == property::IS_ENABLED);
    assert!(UIA_AutomationIdPropertyId.0 == property::AUTOMATION_ID);
    assert!(UIA_HelpTextPropertyId.0 == property::HELP_TEXT);
    assert!(UIA_IsPasswordPropertyId.0 == property::IS_PASSWORD);
    assert!(UIA_ClassNamePropertyId.0 == property::CLASS_NAME);
    assert!(UIA_WindowIsModalPropertyId.0 == property::WINDOW_IS_MODAL);
    assert!(UIA_IsDialogPropertyId.0 == property::IS_DIALOG);
    assert!(UIA_IsOffscreenPropertyId.0 == property::IS_OFFSCREEN);
};

/// Bounds of one read, so a huge app cannot stall the session.
const MAX_NODES: usize = 30_000;
const MAX_DEPTH: usize = 40;

/// Bounds of one text lookup: pieces of the page read, places reported.
const MAX_PIECES: i32 = 3000;
const MAX_SPOTS: usize = 8;
/// The same for a whole page, to jump to words on it.
const MAX_PAGE_PIECES: i32 = 20_000;
const MAX_PLACES: usize = 200;
/// Text longer than this may be taller than the screen: its words, not its
/// middle, are brought into view.
const LONG_PIECE: usize = 300;

/// (words, element) of each; a link whose own text follows it is left out.
unsafe fn cache_pieces(
    all: &IUIAutomationElementArray,
    max: i32,
) -> windows::core::Result<Vec<(String, IUIAutomationElement)>> {
    let mut out: Vec<(String, IUIAutomationElement)> = Vec::new();
    // SAFETY: cached reads on elements of this thread's UIA client.
    unsafe {
        for i in 0..all.Length()?.min(max) {
            let e = all.GetElement(i)?;
            let name = e.CachedName()?.to_string();
            if let Some((link, l)) = out.last()
                && l.CachedControlType()? == UIA_HyperlinkControlTypeId
                && !name.trim().is_empty()
                && link.starts_with(name.trim())
            {
                out.pop();
            }
            out.push((name, e));
        }
    }
    Ok(out)
}

/// The window in front. A test on a desktop of its own, where none is, names
/// it by its title in GLIDER_FRONT.
fn front_window() -> windows::Win32::Foundation::HWND {
    #[cfg(test)]
    if let Ok(title) = std::env::var("GLIDER_FRONT") {
        return tests::titled(&title).unwrap_or_default();
    }
    // SAFETY: a plain read.
    unsafe { windows::Win32::UI::WindowsAndMessaging::GetForegroundWindow() }
}

fn err(what: &'static str) -> impl Fn(windows::core::Error) -> String {
    move |e| format!("uia: {what}: {e}")
}

/// A cached boolean property; false when it is not cached, not supported or
/// not a boolean.
unsafe fn cached_bool(e: &IUIAutomationElement, id: i32) -> bool {
    // SAFETY: a cached read on an element from this thread's UIA client.
    unsafe { e.GetCachedPropertyValue(UIA_PROPERTY_ID(id)) }
        .ok()
        .and_then(|v| bool::try_from(&v).ok())
        .unwrap_or(false)
}

pub struct WinAx {
    /// Background mode (#747): focus-stealing UIA actions are refused.
    background: bool,
    uia: IUIAutomation,
    cache: IUIAutomationCacheRequest,
    /// Live elements of the last read, indexed by `UiaElement::handle`.
    store: Vec<IUIAutomationElement>,
    last: Vec<UiaElement>,
}

/// Can text be typed into this element? It holds text (TextPattern) and its
/// value may be changed. Reads no text.
fn takes_text(e: &IUIAutomationElement) -> bool {
    // SAFETY: pattern reads on a live element from this thread's UIA client.
    unsafe {
        e.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
            .and_then(|p| p.CurrentIsReadOnly())
            .is_ok_and(|read_only| !read_only.as_bool())
            && e.GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId)
                .is_ok()
    }
}

impl WinAx {
    pub fn new(background: bool) -> Result<WinAx, String> {
        // SAFETY: COM is initialized (MTA) by win::init.
        unsafe {
            let uia: IUIAutomation =
                CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER).map_err(err("CUIAutomation"))?;
            let cache = uia.CreateCacheRequest().map_err(err("cache request"))?;
            for id in property::CACHED {
                cache.AddProperty(UIA_PROPERTY_ID(id)).map_err(err("cache property"))?;
            }
            for id in property::DIALOG {
                // An older system refuses IsDialog: the others still tell a dialog.
                let _ = cache.AddProperty(UIA_PROPERTY_ID(id));
            }
            // Optional. An unavailable ARIA role leaves groups unchanged.
            let _ = cache.AddProperty(UIA_AriaRolePropertyId);
            let _ = cache.AddProperty(UIA_IsOffscreenPropertyId);
            cache.SetTreeScope(TreeScope_Subtree).map_err(err("tree scope"))?;
            cache
                .SetTreeFilter(&uia.ControlViewCondition().map_err(err("control view"))?)
                .map_err(err("tree filter"))?;
            Ok(WinAx {
                background,
                uia,
                cache,
                store: Vec::new(),
                last: Vec::new(),
            })
        }
    }

    /// One cached element to the pure struct; its value read only when allowed.
    fn read(&mut self, e: &IUIAutomationElement, under_password: bool, depth: usize) -> Result<UiaElement, String> {
        // SAFETY: cached reads on an element from this thread's UIA client.
        unsafe {
            let control_type = e.CachedControlType().map(|c| c.0).unwrap_or(0); // unknown: "group", never listed as a control
            let is_password = e.CachedIsPassword().map(|b| b.as_bool()).unwrap_or(true); // unknown: treat as secret
            let r = e.CachedBoundingRectangle().unwrap_or_default();
            let mut out = UiaElement {
                handle: self.store.len(),
                control_type: uia::listed_type(control_type, is_password || under_password, || takes_text(e)),
                aria_role: if uia::role(control_type) == "group" && !is_password && !under_password {
                    e.CachedAriaRole().map(|s| s.to_string()).unwrap_or_default()
                } else {
                    String::new()
                },
                name: e.CachedName().map(|s| s.to_string()).unwrap_or_default(),
                automation_id: e.CachedAutomationId().map(|s| s.to_string()).unwrap_or_default(),
                help_text: e.CachedHelpText().map(|s| s.to_string()).unwrap_or_default(),
                is_enabled: e.CachedIsEnabled().map(|b| b.as_bool()).unwrap_or(false),
                is_password,
                process_id: e.CachedProcessId().unwrap_or(0) as u32,
                class_name: e.CachedClassName().map(|s| s.to_string()).unwrap_or_default(),
                is_dialog: cached_bool(e, property::IS_DIALOG),
                is_modal: cached_bool(e, property::WINDOW_IS_MODAL),
                is_offscreen: cached_bool(e, property::IS_OFFSCREEN),
                // Screen rect for now; mapped to frame pixels by `tree`.
                rect: [
                    r.left as i64,
                    r.top as i64,
                    (r.right - r.left) as i64,
                    (r.bottom - r.top) as i64,
                ],
                ..Default::default()
            };
            self.store.push(e.clone());
            if uia::reads_value(control_type, is_password, under_password)
                && let Ok(p) = e.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                && let Ok(v) = p.CurrentValue()
            {
                out.value = Some(uia::clip_value(&v.to_string()));
            }
            if depth < MAX_DEPTH
                && self.store.len() < MAX_NODES
                && let Ok(children) = e.GetCachedChildren()
            {
                let n = children.Length().unwrap_or(0);
                for i in 0..n {
                    if self.store.len() >= MAX_NODES {
                        break;
                    }
                    if let Ok(c) = children.GetElement(i) {
                        let child = self.read(&c, under_password || is_password, depth + 1)?;
                        out.children.push(child);
                    }
                }
            }
            Ok(out)
        }
    }

    /// The page or document in the window in front, when it is the target's
    /// and can say where its text is.
    fn front_text(&self, target: TargetBinding) -> Option<(isize, IUIAutomationElement, IUIAutomationTextPattern)> {
        // SAFETY: plain reads of the foreground window and its UIA tree; a
        // failure means "cannot tell".
        unsafe {
            let front = front_window();
            if front.0.is_null() || super::input::ours(front) {
                return None;
            }
            // A Store app is read from its CoreWindow, as in `tree`.
            let (pid, root) = probe::owner_of(front);
            if pid != target.pid || probe::start_time(pid) != Some(target.start_time) {
                return None;
            }
            let is = |id, v: windows::Win32::System::Variant::VARIANT| self.uia.CreatePropertyCondition(id, &v).ok();
            let page = self
                .uia
                .CreateAndCondition(
                    &is(UIA_ControlTypePropertyId, UIA_DocumentControlTypeId.0.into())?,
                    &is(UIA_IsTextPatternAvailablePropertyId, true.into())?,
                )
                .ok()?;
            let e = self
                .uia
                .ElementFromHandle(probe::hwnd(root))
                .and_then(|w| w.FindFirst(TreeScope_Subtree, &page))
                .ok()?;
            if e.CurrentIsPassword().map(|b| b.as_bool()).unwrap_or(true) || e.CurrentProcessId().ok()? as u32 != pid {
                return None;
            }
            let p = e
                .GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId)
                .ok()?;
            Some((front.0 as isize, e, p))
        }
    }

    /// The pieces of text the page shows now, in reading order, each with
    /// its element. Chromium's own GetVisibleRanges answers nothing on most
    /// real pages (and takes a second to), so the text elements are read.
    fn shown_text(&self, root: &IUIAutomationElement) -> windows::core::Result<Vec<(String, IUIAutomationElement)>> {
        self.page_text(root, false)
    }

    /// [`shown_text`](Self::shown_text), or the whole page's.
    fn page_text(
        &self,
        root: &IUIAutomationElement,
        whole: bool,
    ) -> windows::core::Result<Vec<(String, IUIAutomationElement)>> {
        // SAFETY: reads through this thread's UIA client.
        unsafe {
            let cache = self.uia.CreateCacheRequest()?;
            cache.AddProperty(UIA_NamePropertyId)?;
            cache.AddProperty(UIA_ControlTypePropertyId)?;
            let is = |id, v: windows::Win32::System::Variant::VARIANT| self.uia.CreatePropertyCondition(id, &v);
            // A link is often a leaf: its words are its name, not a text in it.
            let words = self.uia.CreateOrCondition(
                &is(UIA_ControlTypePropertyId, UIA_TextControlTypeId.0.into())?,
                &is(UIA_ControlTypePropertyId, UIA_HyperlinkControlTypeId.0.into())?,
            )?;
            if whole {
                let all = root.FindAllBuildCache(TreeScope_Subtree, &words, &cache)?;
                return cache_pieces(&all, MAX_PAGE_PIECES);
            }
            let shown = self
                .uia
                .CreateAndCondition(&words, &is(UIA_IsOffscreenPropertyId, false.into())?)?;
            let all = root.FindAllBuildCache(TreeScope_Subtree, &shown, &cache)?;
            cache_pieces(&all, MAX_PIECES)
        }
    }

    /// The page's headings, on screen or not.
    fn page_headings(&self, root: &IUIAutomationElement) -> windows::core::Result<Vec<(String, IUIAutomationElement)>> {
        // SAFETY: reads through this thread's UIA client.
        unsafe {
            let cache = self.uia.CreateCacheRequest()?;
            cache.AddProperty(UIA_NamePropertyId)?;
            let heading = self
                .uia
                .CreatePropertyCondition(UIA_AriaRolePropertyId, &BSTR::from("heading").into())?;
            let all = root.FindAllBuildCache(TreeScope_Subtree, &heading, &cache)?;
            (0..all.Length()?.min(MAX_PIECES))
                .map(|i| all.GetElement(i).and_then(|e| Ok((e.CachedName()?.to_string(), e))))
                .collect()
        }
    }

    /// The page's controls that a click is for, each with its name and
    /// whether it is out of view.
    fn page_controls(
        &self,
        root: &IUIAutomationElement,
    ) -> windows::core::Result<Vec<(String, bool, IUIAutomationElement)>> {
        // SAFETY: reads through this thread's UIA client.
        unsafe {
            let cache = self.uia.CreateCacheRequest()?;
            cache.AddProperty(UIA_NamePropertyId)?;
            cache.AddProperty(UIA_IsOffscreenPropertyId)?;
            let mut kinds: Option<IUIAutomationCondition> = None;
            for kind in [
                control::BUTTON,
                control::HYPERLINK,
                control::SPLIT_BUTTON,
                control::TAB_ITEM,
                control::MENU_ITEM,
                control::CHECK_BOX,
                control::RADIO_BUTTON,
                control::COMBO_BOX,
                control::EDIT,
                control::SPINNER,
            ] {
                let is = self
                    .uia
                    .CreatePropertyCondition(UIA_ControlTypePropertyId, &kind.into())?;
                kinds = Some(match kinds {
                    Some(k) => self.uia.CreateOrCondition(&k, &is)?,
                    None => is,
                });
            }
            let Some(kinds) = kinds else {
                return Ok(Vec::new());
            };
            let all = root.FindAllBuildCache(TreeScope_Subtree, &kinds, &cache)?;
            // All of them, or a second one of the name could go untold.
            (0..all.Length()?)
                .map(|i| {
                    let e = all.GetElement(i)?;
                    Ok((e.CachedName()?.to_string(), e.CachedIsOffscreen()?.as_bool(), e))
                })
                .collect()
        }
    }

    /// A range's rectangles on screen, one per piece of a line.
    fn range_rects(&self, range: &IUIAutomationTextRange) -> Vec<[i64; 4]> {
        // SAFETY: UIA allocates the array and the RECTs copied out of it;
        // both are freed here.
        unsafe {
            let Ok(array) = range.GetBoundingRectangles() else {
                return Vec::new();
            };
            let mut rects = std::ptr::null_mut();
            let n = self.uia.SafeArrayToRectNativeArray(array, &mut rects).unwrap_or(0);
            let out = if rects.is_null() || n <= 0 {
                Vec::new()
            } else {
                std::slice::from_raw_parts(rects, n as usize)
                    .iter()
                    .map(|r| {
                        [
                            r.left as i64,
                            r.top as i64,
                            (r.right - r.left) as i64,
                            (r.bottom - r.top) as i64,
                        ]
                    })
                    .filter(|r| r[2] > 1 && r[3] > 1)
                    .collect()
            };
            CoTaskMemFree(Some(rects as *const _));
            if !array.is_null() {
                let _ = SafeArrayDestroy(array);
            }
            out
        }
    }

    fn patterns(e: &IUIAutomationElement) -> Patterns {
        // SAFETY: pattern queries on a live element; failures mean "not supported".
        unsafe {
            Patterns {
                invoke: e
                    .GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId)
                    .is_ok(),
                toggle: e
                    .GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId)
                    .is_ok(),
                selection_item: e
                    .GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId)
                    .is_ok(),
                expand_collapse: e
                    .GetCurrentPatternAs::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId)
                    .is_ok(),
                value: e
                    .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                    .is_ok(),
                default_action: e
                    .GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(UIA_LegacyIAccessiblePatternId)
                    .and_then(|p| p.CurrentDefaultAction())
                    .is_ok_and(|a| !a.is_empty()),
            }
        }
    }
}

/// Asks the page to scroll until `e` shows.
fn scroll_to(page: &IUIAutomationTextPattern, e: &IUIAutomationElement) -> bool {
    // SAFETY: a scroll request to an element of this thread's UIA client.
    unsafe {
        e.GetCurrentPatternAs::<IUIAutomationScrollItemPattern>(UIA_ScrollItemPatternId)
            .and_then(|p| p.ScrollIntoView())
            .or_else(|_| page.RangeFromChild(e)?.ScrollIntoView(true))
            .is_ok()
    }
}

fn map_rects(e: &mut UiaElement, region: [f64; 4], frame: [u32; 2]) {
    let r = e.rect;
    e.rect = uia::frame_rect([r[0] as f64, r[1] as f64, r[2] as f64, r[3] as f64], region, frame);
    for c in &mut e.children {
        map_rects(c, region, frame);
    }
}

impl Accessibility for WinAx {
    fn tree(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxNode>, String> {
        self.store.clear();
        self.last.clear();
        if probe::start_time(target.pid) != Some(target.start_time) {
            return Err("uia: the target app exited".into());
        }
        // Only the target's own top-level windows: no other process is read.
        // File Explorer's desktop and taskbars are left out (winlist::ax_windows).
        let windows = probe::windows();
        let classes: Vec<(isize, String)> = winlist::paint_order(&windows, target)
            .into_iter()
            .rev()
            .map(|(hwnd, _)| (hwnd, probe::class_name(probe::hwnd(hwnd))))
            .collect();
        let classes: Vec<(isize, &str)> = classes.iter().map(|(h, c)| (*h, c.as_str())).collect();
        let shown = winlist::ax_windows(&classes);
        for &hwnd in &shown {
            // A Store app is read from its CoreWindow: the frame around it
            // belongs to the frame host, and to_ax drops other processes' nodes.
            let (pid, root) = probe::owner_of(probe::hwnd(hwnd));
            if pid != target.pid {
                continue; // changed owner between the list and the read
            }
            // SAFETY: a window of the target, checked just above.
            let root = match unsafe { self.uia.ElementFromHandleBuildCache(probe::hwnd(root), &self.cache) } {
                Ok(r) => r,
                Err(_) => continue, // closed between the list and the read
            };
            let mut e = self.read(&root, false, 0)?;
            // What a click there would reach. Another app's window does not
            // count: in Background mode the target may be behind one.
            let covered = |x: i64, y: i64| {
                let at = POINT {
                    x: x as i32,
                    y: y as i32,
                };
                // SAFETY: plain window queries; a null window has no root.
                let top = unsafe { GetAncestor(WindowFromPoint(at), GA_ROOT) }.0 as isize;
                top != hwnd && shown.contains(&top)
            };
            uia::hide_unseen(&mut e, &|x, y| shown.len() > 1 && covered(x, y));
            map_rects(&mut e, region, frame);
            self.last.push(e);
        }
        let start = probe::memo_start_time();
        Ok(self.last.iter().map(|e| uia::to_ax(e, &start)).collect())
    }

    /// Only the documents, posts and list items, by their UIA conditions: a
    /// long page answers in about half the time its whole tree takes.
    fn areas(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxElement>, String> {
        let front = front_window();
        if front.0.is_null() || super::input::ours(front) {
            return Ok(Vec::new());
        }
        let (pid, root) = probe::owner_of(front);
        if pid != target.pid || probe::start_time(pid) != Some(target.start_time) {
            return Ok(Vec::new());
        }
        // SAFETY: reads through this thread's UIA client.
        let found = unsafe {
            (|| {
                let cache = self.uia.CreateCacheRequest()?;
                for id in [
                    UIA_BoundingRectanglePropertyId,
                    UIA_ControlTypePropertyId,
                    UIA_AriaRolePropertyId,
                    UIA_NamePropertyId,
                ] {
                    cache.AddProperty(id)?;
                }
                let is = |id, v: windows::Win32::System::Variant::VARIANT| self.uia.CreatePropertyCondition(id, &v);
                let mut any = is(UIA_ControlTypePropertyId, UIA_DocumentControlTypeId.0.into())?.cast()?;
                for role in ["article", "listitem", "row"] {
                    any = self
                        .uia
                        .CreateOrCondition(&any, &is(UIA_AriaRolePropertyId, BSTR::from(role).into())?)?;
                }
                let all = self.uia.ElementFromHandle(probe::hwnd(root))?.FindAllBuildCache(
                    TreeScope_Subtree,
                    &any,
                    &cache,
                )?;
                let mut out = Vec::new();
                for i in 0..all.Length()?.min(MAX_PIECES) {
                    let e = all.GetElement(i)?;
                    let document = e.CachedControlType()? == UIA_DocumentControlTypeId;
                    let r = e.CachedBoundingRectangle()?;
                    let rect = [r.left, r.top, r.right - r.left, r.bottom - r.top].map(f64::from);
                    let [x, y, w, h] = uia::frame_rect(rect, region, frame);
                    if w <= 2 || h <= 2 || x >= frame[0] as i64 || x + w <= 0 {
                        continue;
                    }
                    let role = match document {
                        true => "document",
                        false if e.CachedAriaRole()? == "article" => "article",
                        false => "row",
                    };
                    let title = if document {
                        Some(e.CachedName()?.to_string())
                    } else {
                        None
                    };
                    out.push(AxElement {
                        role: role.into(),
                        x,
                        y,
                        w,
                        h,
                        title: title.filter(|t| !t.is_empty()),
                        ..Default::default()
                    });
                }
                Ok::<_, windows::core::Error>(out)
            })()
        };
        Ok(glider_client_core::privacy::nearest_areas(
            found.unwrap_or_default(),
            frame,
        ))
    }

    /// Reads only the lines the page shows now: what is scrolled away is not
    /// found, and nothing read is kept or sent.
    fn find_text(
        &mut self,
        target: TargetBinding,
        region: [f64; 4],
        frame: [u32; 2],
        wanted: &str,
        deselect: bool,
    ) -> Result<Option<TextSpots>, String> {
        let Some((front, root, page)) = self.front_text(target) else {
            return Ok(None);
        };
        // SAFETY: calls on ranges of this thread's UIA client.
        unsafe {
            let selection = page.GetSelection().and_then(|s| s.GetElement(0)).ok();
            let selected = selection
                .as_ref()
                .and_then(|s| s.GetText(wanted.len() as i32 * 2 + 64).ok())
                .is_some_and(|s| text::same(&s.to_string(), wanted));
            let Ok(pieces) = self.shown_text(&root) else {
                return Ok(None);
            };
            let lines: Vec<String> = pieces.iter().map(|p| p.0.clone()).collect();
            let at = |(piece, ch): (usize, usize)| -> Option<IUIAutomationTextRange> {
                let r = page.RangeFromChild(&pieces[piece].1).ok()?;
                if ch > 0 {
                    r.MoveEndpointByUnit(TextPatternRangeEndpoint_Start, TextUnit_Character, ch as i32)
                        .ok()?;
                }
                Some(r)
            };
            let spots: Vec<Vec<[i64; 4]>> = text::find(&lines, wanted, MAX_SPOTS)
                .into_iter()
                .filter_map(|s| {
                    let (range, end) = (at(s.start)?, at(s.end)?);
                    range
                        .MoveEndpointByRange(TextPatternRangeEndpoint_End, &end, TextPatternRangeEndpoint_Start)
                        .ok()?;
                    // The app may count characters otherwise (an emoji): a
                    // place that does not read as the words is not one.
                    let read = range.GetText(wanted.len() as i32 * 2 + 64).ok()?.to_string();
                    if !text::same(&read, wanted) {
                        return None;
                    }
                    let rects = self.range_rects(&range);
                    // Under another window: a drag there would act on that one.
                    let seen = |r: &[i64; 4]| {
                        let mid = POINT {
                            x: (r[0] + r[2] / 2) as i32,
                            y: (r[1] + r[3] / 2) as i32,
                        };
                        GetAncestor(WindowFromPoint(mid), GA_ROOT).0 as isize == front
                    };
                    (!rects.is_empty() && rects.iter().all(seen)).then(|| {
                        rects
                            .iter()
                            .map(|r| uia::frame_rect(r.map(|v| v as f64), region, frame))
                            .collect()
                    })
                })
                .collect();
            if deselect
                && let Some(s) = selection
                && s.MoveEndpointByRange(TextPatternRangeEndpoint_End, &s, TextPatternRangeEndpoint_Start)
                    .is_ok()
            {
                let _ = s.Select();
            }
            Ok(Some(TextSpots { spots, selected }))
        }
    }

    /// Asks the page itself to scroll: no mouse, no keys, no selection, and
    /// nothing read is kept or sent.
    fn reveal_text(&mut self, target: TargetBinding, wanted: &str, place: u32) -> Result<Option<u32>, String> {
        let Some((_, root, page)) = self.front_text(target) else {
            return Ok(None);
        };
        let show = |e: &IUIAutomationElement| scroll_to(&page, e);
        let place = place as usize;
        let heads = self.page_headings(&root).unwrap_or_default();
        let names: Vec<String> = heads.iter().map(|h| h.0.clone()).collect();
        let best = text::headings(&names, wanted);
        if let Some(i) = best.get(place - 1) {
            return Ok(show(&heads[*i].1).then_some(place as u32));
        }
        let Ok(pieces) = self.page_text(&root, true) else {
            return Ok(None);
        };
        let lines: Vec<String> = pieces.iter().map(|p| p.0.clone()).collect();
        let spans: Vec<_> = text::find(&lines, wanted, MAX_PLACES)
            .into_iter()
            // A heading's own words are the heading, which was there already.
            .filter(|s| !best.iter().any(|h| text::same(&names[*h], &lines[s.start.0])))
            .collect();
        let Some(span) = spans.get(place - 1 - best.len()) else {
            return match (place, best.is_empty() && spans.is_empty()) {
                (_, true) => Ok(text::near_heading(&names, wanted)
                    .filter(|i| show(&heads[*i].1))
                    .map_or(Some(0), |_| Some(1))),
                (1, _) => Ok(None),
                _ => self.reveal_text(target, wanted, 1), // round again
            };
        };
        let (piece, ch) = span.start;
        let e = &pieces[piece].1;
        // SAFETY: calls on ranges of this thread's UIA client.
        let words = || unsafe {
            let r = page.RangeFromChild(e)?;
            r.MoveEndpointByUnit(TextPatternRangeEndpoint_Start, TextUnit_Character, ch as i32)?;
            r.ScrollIntoView(true)
        };
        let done = (lines[piece].chars().count() > LONG_PIECE && words().is_ok()) || show(e);
        Ok(done.then_some(place as u32))
    }

    /// The page scrolls itself, as in `reveal_text`. Pressing the control is
    /// for a later command, which finds it again and passes the safety check.
    fn reveal_control(&mut self, target: TargetBinding, name: &str) -> Result<Option<u32>, String> {
        let Some((_, root, page)) = self.front_text(target) else {
            return Ok(None);
        };
        let Ok(controls) = self.page_controls(&root) else {
            return Ok(None);
        };
        let names: Vec<(String, bool)> = controls.iter().map(|c| (c.0.clone(), c.1)).collect();
        let called = text::out_of_view(&names, name);
        if let [only] = called[..]
            && !scroll_to(&page, &controls[only].2)
        {
            return Ok(None);
        }
        Ok(Some(called.len() as u32))
    }

    /// The control background keys go to (`input::focus_window`: the
    /// target's focus, caret or only text box): its control type and name,
    /// read live from that one window. Never its value.
    fn focus(&mut self, target: TargetBinding) -> Result<Option<AxFocus>, String> {
        let Ok(h) = super::input::focus_window(target) else {
            return Ok(None);
        };
        // SAFETY: a UIA read of one window that belongs to the target.
        unsafe {
            let e = self.uia.ElementFromHandle(h).map_err(err("focus element"))?;
            if e.CurrentProcessId().map_err(err("focus pid"))? as u32 != target.pid {
                return Ok(None);
            }
            let control = e.CurrentControlType().map_err(err("focus control type"))?.0;
            let name = e.CurrentName().map_err(err("focus name"))?.to_string();
            let password = e.CurrentIsPassword().map_err(err("focus password"))?.as_bool();
            let control = uia::listed_type(control, password, || takes_text(&e));
            Ok(Some(uia::focus_report(control, &name, password)))
        }
    }

    /// Full screen: the focused control of the app in front (UI Automation's
    /// focused element, only when it belongs to the foreground window's
    /// process), by `focus`'s rules. Nothing for Glider's own window or an
    /// app Windows shields from our input (run as administrator): Drive
    /// refuses to type there anyway.
    fn focus_front(&mut self) -> Result<Option<AxFocus>, String> {
        // SAFETY: plain reads of the foreground window.
        let front = unsafe { windows::Win32::UI::WindowsAndMessaging::GetForegroundWindow() };
        if front.0.is_null() || super::input::ours(front) || super::input::shielded(front) {
            return Ok(None);
        }
        let Some(pid) = probe::window_pid(front) else {
            return Ok(None);
        };
        // SAFETY: a UIA read of the focused element; its process is checked
        // against the foreground window's before anything is reported.
        unsafe {
            let e = self.uia.GetFocusedElement().map_err(err("focused element"))?;
            if e.CurrentProcessId().map_err(err("focus pid"))? as u32 != pid {
                return Ok(None);
            }
            let control = e.CurrentControlType().map_err(err("focus control type"))?.0;
            let name = e.CurrentName().map_err(err("focus name"))?.to_string();
            let password = e.CurrentIsPassword().map_err(err("focus password"))?.as_bool();
            let control = uia::listed_type(control, password, || takes_text(&e));
            Ok(Some(uia::focus_report(control, &name, password)))
        }
    }

    fn act(&mut self, target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String> {
        let start = probe::memo_start_time();
        let found = uia::locate(&self.last, element, &start, target)
            .ok_or("stale_target")?
            .clone();
        let live = self.store.get(found.handle).ok_or("stale_target")?.clone();
        let mut e = found;
        e.patterns = Self::patterns(&live);
        // The current text, to append to (never read for a password field:
        // plan_act refuses those before anything is read or written).
        let current = if matches!(action, AxAction::Insert(_)) && !e.is_password {
            // SAFETY: ValuePattern on a live, non-password element of the target.
            unsafe {
                let p = live
                    .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                    .ok();
                if let Some(p) = &p
                    && p.CurrentIsReadOnly().map(|b| b.as_bool()).unwrap_or(true)
                {
                    return Err("bad_command: the field is read-only".into());
                }
                p.and_then(|p| p.CurrentValue().ok()).map(|v| v.to_string())
            }
        } else {
            None
        };
        let act = uia::plan_act(&e, action, current.as_deref(), self.background)?;
        // SAFETY: pattern calls on a live element of the bound target.
        unsafe {
            match &act {
                UiaAct::Invoke => live
                    .GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId)
                    .and_then(|p| p.Invoke()),
                UiaAct::Toggle => live
                    .GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId)
                    .and_then(|p| p.Toggle()),
                UiaAct::Select => live
                    .GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId)
                    .and_then(|p| p.Select()),
                UiaAct::Expand => live
                    .GetCurrentPatternAs::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId)
                    .and_then(|p| p.Expand()),
                UiaAct::DefaultAction => live
                    .GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(UIA_LegacyIAccessiblePatternId)
                    .and_then(|p| p.DoDefaultAction()),
                UiaAct::Focus => live.SetFocus(),
                UiaAct::SetValue(v) => live
                    .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                    .and_then(|p| p.SetValue(&BSTR::from(v.as_str()))),
            }
        }
        .map_err(err("act"))?;
        Ok(act.via())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use windows::Win32::Foundation::HWND;
    use windows::Win32::UI::WindowsAndMessaging::GetWindowTextW;

    pub(super) fn titled(start: &str) -> Option<HWND> {
        probe::windows().into_iter().map(|(h, _)| probe::hwnd(h)).find(|h| {
            let mut buf = [0u16; 512];
            // SAFETY: buf is valid for its length.
            let n = unsafe { GetWindowTextW(*h, &mut buf) };
            String::from_utf16_lossy(&buf[..n as usize]).starts_with(start)
        })
    }

    /// Where words are on the page of the window GLIDER_FRONT names, without
    /// touching the mouse: run on a desktop of its own, with GLIDER_SEL="a|b".
    #[test]
    #[ignore]
    fn words_on_a_real_page() {
        super::super::init().unwrap();
        let mut ax = WinAx::new(false).unwrap();
        let (mut target, mut hwnd) = (None, HWND::default());
        for _ in 0..40 {
            if let Some(h) = titled(&std::env::var("GLIDER_FRONT").unwrap()) {
                let pid = probe::pid_of(h);
                hwnd = h;
                target = probe::start_time(pid).map(|start_time| TargetBinding { pid, start_time });
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(250));
        }
        let target = target.expect("the page's window");
        let (region, frame) = ([0.0, 0.0, 1920.0, 1200.0], [1920, 1200]);
        for _ in 0..5 {
            let _ = ax.find_text(target, region, frame, "x", false);
            std::thread::sleep(std::time::Duration::from_millis(500));
        }
        println!("window {hwnd:?}");
        for words in std::env::var("GLIDER_SEL").unwrap().split('|') {
            let found = ax.find_text(target, region, frame, words, false).unwrap();
            println!("{words:?}: {:?}", found.map(|f| f.spots));
            let Some((_, root, page)) = ax.front_text(target) else {
                continue;
            };
            let pieces = ax.shown_text(&root).unwrap();
            let lines: Vec<String> = pieces.iter().map(|p| p.0.clone()).collect();
            for s in text::find(&lines, words, 4) {
                println!("  {s:?} in {:?} .. {:?}", lines[s.start.0], lines[s.end.0]);
                // SAFETY: calls on ranges of this thread's UIA client.
                unsafe {
                    for i in [s.start.0, s.end.0] {
                        let r = page.RangeFromChild(&pieces[i].1);
                        println!(
                            "    {:?} rects {:?}",
                            r.as_ref().map(|r| r.GetText(60)),
                            r.as_ref().map(|r| ax.range_rects(r))
                        );
                    }
                }
            }
        }
        let rows = glider_client_core::privacy::clickable(&ax.tree(target, region, frame).unwrap(), target, frame);
        println!("{} clickable", rows.len());
    }

    /// Reads and scrolls the page of the window GLIDER_FRONT names, for a
    /// script on 127.0.0.1:GLIDER_PORT: `read` lists what a scroll sees, and
    /// `wheel X Y LINES` turns the wheel there with a posted message, so the
    /// user's mouse stays theirs. Run on a desktop of its own.
    #[test]
    #[ignore]
    fn page_driver() {
        use glider_client_core::backend::Input;
        use glider_client_core::plan::PlannedEvent;
        use glider_client_core::privacy;
        use glider_client_core::protocol::Mode;
        use std::io::{BufRead, BufReader, Write};
        super::super::init().unwrap();
        let port = std::env::var("GLIDER_PORT").unwrap();
        let listener = std::net::TcpListener::bind(format!("127.0.0.1:{port}")).unwrap();
        let (stream, _) = listener.accept().unwrap();
        let mut out = stream.try_clone().unwrap();
        let mut ax = WinAx::new(false).unwrap();
        let frame = [1920u32, 1200];
        let mut input = super::super::input::WinInput::default();
        for line in BufReader::new(stream).lines() {
            let line = line.unwrap();
            let title = std::env::var("GLIDER_FRONT").unwrap();
            let Some(h) = titled(&title) else {
                writeln!(out, "gone\n.").unwrap();
                continue;
            };
            let pid = probe::pid_of(h);
            let target = TargetBinding {
                pid,
                start_time: probe::start_time(pid).unwrap(),
            };
            let words: Vec<&str> = line.split_whitespace().collect();
            if let [how @ ("wheel" | "turn"), x, y, lines] = words[..] {
                let (x, y): (f64, f64) = (x.parse().unwrap(), y.parse().unwrap());
                let events = [
                    PlannedEvent::MouseMove { x, y },
                    PlannedEvent::Scroll {
                        dx: 0,
                        dy: lines.parse().unwrap(),
                    },
                ];
                // `turn`: the user's own wheel, as Drive turns it.
                let mode = if how == "turn" { Mode::Drive } else { Mode::Background };
                writeln!(out, "{:?}\n.", input.post(&events, mode, Some(target))).unwrap();
                continue;
            }
            if line == "areas" {
                for r in ax.areas(target, [0.0, 0.0, 1920.0, 1200.0], frame).unwrap() {
                    let name = r.title.unwrap_or_default();
                    writeln!(out, "{}\t{}\t{}\t{}\t{}\t{}", r.role, r.x, r.y, r.w, r.h, name).unwrap();
                }
                writeln!(out, ".").unwrap();
                continue;
            }
            let tree = ax.tree(target, [0.0, 0.0, 1920.0, 1200.0], frame).unwrap();
            let mut rows = privacy::clickable(&tree, target, frame);
            rows.extend(privacy::areas(&tree, target, frame));
            for r in rows {
                let name = r.title.or(r.label).unwrap_or_default().replace(['\t', '\n', '\r'], " ");
                writeln!(out, "{}\t{}\t{}\t{}\t{}\t{}", r.role, r.x, r.y, r.w, r.h, name).unwrap();
            }
            writeln!(out, ".").unwrap();
        }
    }
}
