//! What a client may capture and read.
//!
//! Two capture scopes. Full screen is the default: the display the user picked.
//! Private mode binds the session to one app instance (pid plus process start
//! time) and fails closed: frames hold only that process's windows, a frame
//! from anything else or after the process is gone stops capture for good, and
//! no window means no frame (never a fallback to the full display).
//!
//! Accessibility reads are always limited to the bound target: element tables
//! never hold another process's elements, and secure (password) fields and
//! everything under them are never listed. The OS crates normalize roles
//! (UI Automation control types, AT-SPI roles) before calling in here.

use crate::protocol::{AxElement, DisplayInfo};

/// One app instance. A pid alone can be reused; the start time pins it.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct TargetBinding {
    pub pid: u32,
    /// OS process start time (Windows: creation FILETIME, Linux: /proc start ticks).
    pub start_time: u64,
}

#[derive(Debug, Clone, PartialEq)]
pub enum CaptureScope {
    FullScreen {
        display: u32,
    },
    Private {
        display: u32,
        binding: TargetBinding,
        name: String,
    },
}

impl CaptureScope {
    pub fn binding(&self) -> Option<TargetBinding> {
        match self {
            CaptureScope::Private { binding, .. } => Some(*binding),
            CaptureScope::FullScreen { .. } => None,
        }
    }
    pub fn display(&self) -> u32 {
        match self {
            CaptureScope::FullScreen { display } | CaptureScope::Private { display, .. } => *display,
        }
    }
}

/// A top-level window as the OS lists it, rect in global points.
#[derive(Debug, Clone, PartialEq)]
pub struct WindowInfo {
    pub owner: TargetBinding,
    pub rect: [f64; 4],
    pub on_screen: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct CapturePlan {
    /// Area captured, `[x, y, w, h]` in global points.
    pub region: [f64; 4],
    /// Private mode: everything outside these rects (global points) is blacked out.
    pub keep: Option<Vec<[f64; 4]>>,
    /// Private mode: number of the target's windows in the frame.
    pub windows: Option<u32>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Refusal {
    /// Private mode and the target has no on-screen window: capture nothing.
    NoTargetWindow,
}

pub const CROP_PADDING_PT: f64 = 8.0;

fn intersect(a: [f64; 4], b: [f64; 4]) -> Option<[f64; 4]> {
    let x1 = a[0].max(b[0]);
    let y1 = a[1].max(b[1]);
    let x2 = (a[0] + a[2]).min(b[0] + b[2]);
    let y2 = (a[1] + a[3]).min(b[1] + b[3]);
    (x2 > x1 && y2 > y1).then_some([x1, y1, x2 - x1, y2 - y1])
}

/// Windows lists windows topmost first. For the first visible window of
/// this app instance, pick the display showing the largest part of it.
/// On equal areas keep the earlier display (primary first).
pub(crate) fn private_display(binding: TargetBinding, displays: &[DisplayInfo], windows: &[WindowInfo]) -> Option<u32> {
    for window in windows.iter().filter(|w| w.owner == binding && w.on_screen) {
        let mut best = None;
        let mut area = 0.0;
        for d in displays {
            let [x, y] = d.origin;
            if let Some([_, _, w, h]) = intersect(window.rect, [x, y, d.width_pt, d.height_pt])
                && w * h > area
            {
                area = w * h;
                best = Some(d.id);
            }
        }
        if best.is_some() {
            return best;
        }
    }
    None
}

/// Decide what one frame may show.
pub fn plan_capture(
    scope: &CaptureScope,
    display_bounds: [f64; 4],
    windows: &[WindowInfo],
) -> Result<CapturePlan, Refusal> {
    let binding = match scope {
        CaptureScope::FullScreen { .. } => {
            return Ok(CapturePlan {
                region: display_bounds,
                keep: None,
                windows: None,
            });
        }
        CaptureScope::Private { binding, .. } => *binding,
    };
    let mine: Vec<[f64; 4]> = windows
        .iter()
        .filter(|w| w.owner == binding && w.on_screen && w.rect[2] > 0.0 && w.rect[3] > 0.0)
        .filter_map(|w| intersect(w.rect, display_bounds))
        .collect();
    if mine.is_empty() {
        return Err(Refusal::NoTargetWindow);
    }
    let (mut x1, mut y1, mut x2, mut y2) = (f64::MAX, f64::MAX, f64::MIN, f64::MIN);
    for r in &mine {
        x1 = x1.min(r[0]);
        y1 = y1.min(r[1]);
        x2 = x2.max(r[0] + r[2]);
        y2 = y2.max(r[1] + r[3]);
    }
    let p = CROP_PADDING_PT;
    let region = intersect([x1 - p, y1 - p, x2 - x1 + 2.0 * p, y2 - y1 + 2.0 * p], display_bounds)
        .ok_or(Refusal::NoTargetWindow)?;
    Ok(CapturePlan {
        region,
        windows: Some(mine.len() as u32),
        keep: Some(mine),
    })
}

/// Answers whether a pid is still the same process.
pub trait ProcessProbe {
    fn start_time(&self, pid: u32) -> Option<u64>;
}

/// Checks every frame before it is sent. In Private mode the first frame from
/// another process, or any frame after the target exited or its pid was
/// reused, latches the guard: capture stops for the rest of the session.
#[derive(Debug, Clone)]
pub struct FrameGuard {
    binding: Option<TargetBinding>,
    tripped: Option<String>,
}

impl FrameGuard {
    pub fn new(scope: &CaptureScope) -> Self {
        FrameGuard {
            binding: scope.binding(),
            tripped: None,
        }
    }
    pub fn tripped(&self) -> Option<&str> {
        self.tripped.as_deref()
    }
    /// `owner` is the process the capture backend says the frame came from.
    pub fn allow(&mut self, owner: Option<TargetBinding>, probe: &dyn ProcessProbe) -> bool {
        if self.tripped.is_some() {
            return false;
        }
        let Some(binding) = self.binding else { return true };
        let why = if owner != Some(binding) {
            Some("frame not from the bound target")
        } else if probe.start_time(binding.pid) != Some(binding.start_time) {
            Some("target exited or its pid was reused")
        } else {
            None
        };
        if let Some(why) = why {
            self.tripped = Some(why.to_string());
            return false;
        }
        true
    }
}

/// One accessibility node as an OS backend reads it, rect in frame pixels.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct AxNode {
    /// Normalized role: button, field, link, tab, menuitem, cell, row, checkbox,
    /// radio, combobox, slider, text, image, article, group, window, ...
    pub role: String,
    pub title: Option<String>,
    pub label: Option<String>,
    pub placeholder: Option<String>,
    pub id: Option<String>,
    pub value: Option<String>,
    pub enabled: bool,
    /// Password or other protected text: never listed, nor anything under it.
    pub secure: bool,
    pub owner: Option<TargetBinding>,
    pub rect: [i64; 4],
    /// A dialog, sheet or alert (AT-SPI dialog, alert or file chooser; a UI
    /// Automation dialog or modal window). Its title and text become the
    /// `dialog` of every element under it, as on macOS: the gate reads an OK
    /// button under "Delete Report 12? This cannot be undone." as a delete.
    pub dialog: bool,
    pub children: Vec<AxNode>,
}

/// Longest `dialog` text, in characters (as on macOS).
pub const DIALOG_LIMIT: usize = 200;
/// Nodes read under a dialog for its text.
const DIALOG_NODES: usize = 80;

/// A dialog's title (its name, else its description), then the text nodes
/// under it, whitespace collapsed, repeats dropped, on one line and capped
/// at DIALOG_LIMIT characters. A bounded walk that never reads under a
/// secure field nor into another process's nodes.
pub fn dialog_text(d: &AxNode, binding: TargetBinding) -> String {
    let own = d
        .title
        .as_deref()
        .filter(|t| !t.trim().is_empty())
        .or(d.label.as_deref());
    let mut parts: Vec<&str> = own.into_iter().collect();
    let mut stack: Vec<&AxNode> = d.children.iter().rev().collect();
    let mut seen = 0;
    while let Some(n) = stack.pop() {
        if seen >= DIALOG_NODES {
            break;
        }
        seen += 1;
        if n.secure || n.owner != Some(binding) {
            continue; // and nothing under it
        }
        if n.role == "text"
            && let Some(t) = n.title.as_deref().or(n.value.as_deref())
        {
            parts.push(t);
        }
        stack.extend(n.children.iter().rev());
    }
    let mut out: Vec<String> = Vec::new();
    for p in parts {
        let p = p.split_whitespace().collect::<Vec<_>>().join(" ");
        if !p.is_empty() && !out.contains(&p) {
            out.push(p);
        }
    }
    out.join(" ").chars().take(DIALOG_LIMIT).collect()
}

pub const MAX_ELEMENTS: usize = 150;
const CONTROLS: [&str; 13] = [
    "button", "field", "link", "tab", "menuitem", "cell", "row", "checkbox", "radio", "combobox", "slider", "document",
    "terminal",
];
const CONTENT: [&str; 2] = ["text", "image"];

/// Build the numbered element table of the bound target: enabled controls,
/// then disabled ones, then text and images, each in reading order; at most
/// 150 (`truncated` when more). Nodes of other processes, secure fields and
/// their subtrees, and nodes whose centre is outside the frame are dropped.
pub fn element_table(roots: &[AxNode], binding: TargetBinding, frame: [u32; 2]) -> (Vec<AxElement>, bool) {
    query_table(roots, binding, frame, &[], false)
}

/// Whether `a` starts with `b`, ASCII case ignored.
fn starts_with_ci(a: &str, b: &str) -> bool {
    a.len() >= b.len() && a.as_bytes()[..b.len()].eq_ignore_ascii_case(b.as_bytes())
}

/// Count distinct name hints without copying field values or dialog text.
/// Mirror the Live resolver's ASCII word boundaries, simple plural rule and
/// word matching (`score_candidate`): a hint hits a word it equals, or, for
/// a name word longer than two letters, one either starts with the other
/// ("chat" keeps "ChatGPT", "pre" keeps "Pre-Board").
fn name_hits(n: &AxNode, terms: &[String]) -> u8 {
    if !n.enabled || n.rect[2] <= 0 || n.rect[3] <= 0 {
        return 0;
    }
    let mut hits = 0u8;
    for field in [&n.title, &n.label, &n.placeholder, &n.id].into_iter().flatten() {
        for word in field
            .split(|c: char| !c.is_ascii_alphanumeric())
            .filter(|w| !w.is_empty())
        {
            let bytes = word.as_bytes();
            let len = bytes.len();
            let plural =
                len > 3 && bytes[len - 1].eq_ignore_ascii_case(&b's') && !bytes[len - 2].eq_ignore_ascii_case(&b's');
            let stem = if plural { &word[..len - 1] } else { word };
            for (i, term) in terms.iter().take(8).enumerate() {
                let hit = stem.eq_ignore_ascii_case(term)
                    || (stem.len() > 2 && (starts_with_ci(stem, term) || starts_with_ci(term, stem)));
                if term.len() <= 64 && hit {
                    hits |= 1 << i;
                }
            }
        }
    }
    hits.count_ones() as u8
}

/// Unnamed ARIA group boundaries appear only in explicit scoped queries.
pub(crate) fn query_role(role: &str) -> &str {
    match role {
        "aria_row" => "row",
        "aria_cell" => "cell",
        _ => role,
    }
}

/// Only ax.query can supply hints. Filter first, then choose which rows fit.
/// A scoped query includes web item bounds for grouping repeated controls.
/// Numbered tables used to validate actions always use the original ordering.
pub(crate) fn query_table(
    roots: &[AxNode],
    binding: TargetBinding,
    frame: [u32; 2],
    terms: &[String],
    scoped: bool,
) -> (Vec<AxElement>, bool) {
    use std::rc::Rc;

    struct Row<'a> {
        node: &'a AxNode,
        dialog: Option<Rc<str>>,
        group: u8,
        order: usize,
        hits: u8,
        in_item: bool,
    }
    let mut found = Vec::new();
    /// `dialog`: the text of the innermost dialog `n` sits in. A dialog with
    /// no text keeps the one around it: the field is never dropped.
    fn walk<'a>(
        n: &'a AxNode,
        binding: TargetBinding,
        frame: [u32; 2],
        dialog: Option<&Rc<str>>,
        scoped: bool,
        in_item: bool,
        out: &mut Vec<Row<'a>>,
    ) {
        if n.secure || n.owner != Some(binding) {
            return; // the whole subtree
        }
        let [x, y, w, h] = n.rect;
        let item = scoped && matches!(query_role(&n.role), "article" | "row" | "cell");
        // A tall article's controls may be on screen while its centre is off
        // screen. Keep its original bounds, including a partially scrolled top.
        let inside = if item {
            w > 0 && h > 0 && x < frame[0] as i64 && y < frame[1] as i64 && x + w > 0 && y + h > 0
        } else {
            let (cx, cy) = (x + w / 2, y + h / 2);
            cx >= 0 && cy >= 0 && cx < frame[0] as i64 && cy < frame[1] as i64
        };
        let group = if CONTROLS.contains(&n.role.as_str()) {
            Some(if n.enabled { 0 } else { 1 })
        } else if item || CONTENT.contains(&n.role.as_str()) {
            Some(2)
        } else {
            None
        };
        if let (Some(g), true) = (group, inside) {
            out.push(Row {
                node: n,
                dialog: dialog.cloned(),
                group: g,
                order: out.len(),
                hits: 0,
                in_item,
            });
        }
        let own = n
            .dialog
            .then(|| dialog_text(n, binding))
            .filter(|t| !t.is_empty())
            .map(Rc::<str>::from);
        let inner = own.as_ref().or(dialog);
        for c in &n.children {
            walk(c, binding, frame, inner, scoped, in_item || (item && inside), out);
        }
    }
    for r in roots {
        walk(r, binding, frame, None, scoped, false, &mut found);
    }
    let truncated = found.len() > MAX_ELEMENTS;
    let reading_order = |r: &Row<'_>| (r.group, r.node.rect[1], r.node.rect[0], r.order);
    if truncated {
        if scoped {
            // Keep the page, post bounds, matching controls and their context
            // ahead of unrelated browser chrome. A document is a container
            // for the whole page, so ordinary best-match expansion would
            // promote the entire page and lose the post on crowded screens.
            for row in &mut found {
                let hits = name_hits(row.node, terms);
                row.hits = match query_role(&row.node.role) {
                    "article" | "row" | "cell" | "document" => u8::MAX,
                    "field" | "combobox" | "button" | "link" | "checkbox" if hits > 0 => u8::MAX,
                    "button" | "checkbox" if row.in_item => u8::MAX - 1,
                    "link" | "text" if row.in_item => 9 + hits, // at most eight hints
                    _ => hits,
                };
            }
        } else if !terms.is_empty() {
            for row in &mut found {
                row.hits = name_hits(row.node, terms);
            }
            // What sits inside a best match (a link or chip in a text box,
            // a button on a tile) stays with it: the brain clicks around it.
            let best = found.iter().map(|r| r.hits).max().unwrap_or(0);
            if best > 0 {
                let rects: Vec<[i64; 4]> = found
                    .iter()
                    .filter(|r| r.hits == best)
                    .take(32)
                    .map(|r| r.node.rect)
                    .collect();
                let within = |c: [i64; 4], p: [i64; 4]| {
                    c[0] >= p[0] && c[1] >= p[1] && c[0] + c[2] <= p[0] + p[2] && c[1] + c[3] <= p[1] + p[3]
                };
                for row in &mut found {
                    if row.hits < best && rects.iter().any(|&p| within(row.node.rect, p)) {
                        row.hits = best;
                    }
                }
            }
        }
        // Partition in linear time. The traversal index breaks ties exactly as
        // the old stable sort did, including overlapping controls.
        found.select_nth_unstable_by_key(MAX_ELEMENTS, |r| (std::cmp::Reverse(r.hits), reading_order(r)));
        found.truncate(MAX_ELEMENTS);
    }
    found.sort_unstable_by_key(reading_order);
    let table = found
        .into_iter()
        .enumerate()
        .map(|(i, Row { node: n, dialog, .. })| {
            let mut el = AxElement {
                n: Some(i as u32 + 1),
                role: query_role(&n.role).to_owned(),
                x: n.rect[0],
                y: n.rect[1],
                w: n.rect[2],
                h: n.rect[3],
                ..Default::default()
            };
            // A group name can aggregate hidden descendants. Send only the
            // rectangle, and let the normal filters govern its children.
            if !matches!(n.role.as_str(), "article" | "aria_row" | "aria_cell") {
                el.title = n.title.clone();
                el.label = n.label.clone();
                el.placeholder = n.placeholder.clone();
                el.id = n.id.clone();
                el.value = n.value.clone();
                el.enabled = (!n.enabled).then_some(false);
                el.dialog = dialog.as_deref().map(str::to_owned);
            }
            el
        })
        .collect();
    (table, truncated)
}

/// The most controls "show numbers" gives a number.
pub const MAX_CLICKABLE: usize = 300;

/// Every control of the target that a click does something to, top to
/// bottom, by the same privacy rules as the table. A row or cell counts only
/// when nothing in it does: clicking it is clicking what it holds.
pub fn clickable(roots: &[AxNode], binding: TargetBinding, frame: [u32; 2]) -> Vec<AxElement> {
    fn walk(n: &AxNode, binding: TargetBinding, frame: [u32; 2], out: &mut Vec<AxElement>) {
        if n.secure || n.owner != Some(binding) {
            return; // the whole subtree
        }
        let before = out.len();
        for c in &n.children {
            walk(c, binding, frame, out);
        }
        let [x, y, w, h] = n.rect;
        let (cx, cy) = (x + w / 2, y + h / 2);
        let seen = w > 2 && h > 2 && cx >= 0 && cy >= 0 && cx < frame[0] as i64 && cy < frame[1] as i64;
        let takes_clicks = match n.role.as_str() {
            "button" | "field" | "link" | "tab" | "menuitem" | "checkbox" | "radio" | "combobox" | "slider" => true,
            "row" | "cell" => out.len() == before,
            _ => false,
        };
        if n.enabled && seen && takes_clicks {
            out.push(AxElement {
                role: n.role.clone(),
                title: n.title.clone(),
                label: n.label.clone(),
                placeholder: n.placeholder.clone(),
                id: n.id.clone(),
                x,
                y,
                w,
                h,
                ..Default::default()
            });
        }
    }
    let mut out = Vec::new();
    for r in roots {
        walk(r, binding, frame, &mut out);
    }
    out.sort_by_key(|e| (e.y, e.x));
    // A link around a button, or a control read twice: one number for both.
    let mut kept: Vec<AxElement> = Vec::new();
    for e in out {
        if !kept.iter().any(|k| (k.x, k.y, k.w, k.h) == (e.x, e.y, e.w, e.h)) {
            kept.push(e);
        }
    }
    kept.truncate(MAX_CLICKABLE);
    for (i, e) in kept.iter_mut().enumerate() {
        e.n = Some(i as u32 + 1);
    }
    kept
}

/// The most posts and pages `areas` lists.
pub const MAX_AREAS: usize = 120;

/// Where the target's pages are, and the posts and list items in them, for
/// scrolling one to the top: rectangles, and the page's title, never a word
/// of a post. A post
/// below the screen counts too; one inside another (a quoted post) does not.
pub fn areas(roots: &[AxNode], binding: TargetBinding, frame: [u32; 2]) -> Vec<AxElement> {
    fn walk(n: &AxNode, binding: TargetBinding, frame: [u32; 2], out: &mut Vec<AxElement>) {
        if n.secure || n.owner != Some(binding) {
            return; // the whole subtree
        }
        let [x, y, w, h] = n.rect;
        let role = match n.role.as_str() {
            "document" => Some("document"),
            "article" => Some("article"),
            "aria_row" | "row" => Some("row"),
            _ => None,
        };
        let across = w > 2 && h > 2 && x < frame[0] as i64 && x + w > 0;
        if let (Some(role), true) = (role, across) {
            out.push(AxElement {
                role: role.into(),
                x,
                y,
                w,
                h,
                title: n.title.clone().filter(|_| role == "document"),
                ..Default::default()
            });
            if role == "article" {
                return;
            }
        }
        for c in &n.children {
            walk(c, binding, frame, out);
        }
    }
    let mut out = Vec::new();
    for r in roots {
        walk(r, binding, frame, &mut out);
    }
    nearest_areas(out, frame)
}

/// The part of the screen the target's page or document has: its largest one.
pub fn page(roots: &[AxNode], binding: TargetBinding, frame: [u32; 2]) -> Option<[i64; 4]> {
    areas(roots, binding, frame)
        .into_iter()
        .filter(|e| e.role == "document")
        .map(|e| {
            let (l, t) = (e.x.max(0), e.y.max(0));
            let (r, b) = ((e.x + e.w).min(frame[0] as i64), (e.y + e.h).min(frame[1] as i64));
            [l, t, r - l, b - t]
        })
        .filter(|r| r[2] > 0 && r[3] > 0)
        .max_by_key(|r| r[2] * r[3])
}

/// The areas nearest the screen (a long page can have thousands), without
/// those inside another: a quoted post is part of its post.
pub fn nearest_areas(mut out: Vec<AxElement>, frame: [u32; 2]) -> Vec<AxElement> {
    let middle = frame[1] as i64 / 2;
    out.sort_by_key(|e| (e.role != "document", (e.y + e.h / 2 - middle).abs()));
    out.truncate(MAX_AREAS);
    let within = |a: &AxElement, b: &AxElement| {
        b.role != "document"
            && !(b.role == "row" && a.role == "article") // X: a post in a list item
            && (a.w, a.h) != (b.w, b.h)
            && a.x >= b.x
            && a.y >= b.y
            && a.x + a.w <= b.x + b.w
            && a.y + a.h <= b.y + b.h
    };
    let keep: Vec<bool> = out
        .iter()
        .map(|a| a.role == "document" || !out.iter().any(|b| within(a, b)))
        .collect();
    let mut keep = keep.into_iter();
    out.retain(|_| keep.next().unwrap_or(false));
    out
}

/// `client.state.frontmost_app`: the target's name when it is frontmost, else
/// None. Another app's name never leaves the client.
pub fn frontmost_for_wire(frontmost: Option<TargetBinding>, scope: &CaptureScope) -> Option<String> {
    match scope {
        CaptureScope::Private { binding, name, .. } if frontmost == Some(*binding) => Some(name.clone()),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const APP: TargetBinding = TargetBinding {
        pid: 42,
        start_time: 1000,
    };
    const OTHER: TargetBinding = TargetBinding { pid: 7, start_time: 5 };
    const REUSED: TargetBinding = TargetBinding {
        pid: 42,
        start_time: 2000,
    };

    fn private() -> CaptureScope {
        CaptureScope::Private {
            display: 1,
            binding: APP,
            name: "FixtureApp".into(),
        }
    }

    struct Probe(Option<u64>);
    impl ProcessProbe for Probe {
        fn start_time(&self, _pid: u32) -> Option<u64> {
            self.0
        }
    }

    #[test]
    fn everything_clickable_is_listed_once_and_nothing_private() {
        let node = |role: &str, title: &str, rect: [i64; 4], children: Vec<AxNode>| AxNode {
            role: role.into(),
            title: Some(title.into()),
            enabled: true,
            owner: Some(APP),
            rect,
            children,
            ..Default::default()
        };
        let mut secret = node("field", "Password", [10, 300, 90, 20], vec![]);
        secret.secure = true;
        let mut off = node("button", "Greyed out", [10, 340, 90, 20], vec![]);
        off.enabled = false;
        let mut foreign = node("button", "Other app", [10, 360, 90, 20], vec![]);
        foreign.owner = Some(OTHER);
        let tree = [node(
            "document",
            "Page",
            [0, 0, 800, 600],
            vec![
                node(
                    "row",
                    "Mail from Ann",
                    [10, 100, 700, 30],
                    vec![node("button", "Star", [600, 105, 20, 20], vec![])],
                ),
                node("row", "Plain row", [10, 140, 700, 30], vec![]),
                node(
                    "link",
                    "Story",
                    [10, 50, 200, 20],
                    vec![node("button", "Story", [10, 50, 200, 20], vec![])],
                ),
                node("text", "Just text", [10, 200, 200, 20], vec![]),
                node("button", "Scrolled away", [10, 900, 90, 20], vec![]),
                secret,
                off,
                foreign,
            ],
        )];
        let out = clickable(&tree, APP, [800, 600]);
        let names: Vec<&str> = out.iter().filter_map(|e| e.title.as_deref()).collect();
        assert_eq!(names, ["Story", "Star", "Plain row"]);
        assert_eq!(out[2].n, Some(3));
        let framed = [
            node("document", "Side", [0, 0, 100, 600], vec![]),
            node("document", "Page", [100, 80, 900, 900], vec![]),
        ];
        assert_eq!(page(&framed, APP, [800, 600]), Some([100, 80, 700, 520]));
        assert_eq!(
            page(&[node("button", "Save", [0, 0, 9, 9], vec![])], APP, [800, 600]),
            None
        );
        let many = vec![node(
            "group",
            "",
            [0, 0, 1, 1],
            (0..400).map(|i| node("link", "x", [i, 10, 5, 5], vec![])).collect(),
        )];
        assert_eq!(clickable(&many, APP, [800, 600]).len(), MAX_CLICKABLE);
    }

    #[test]
    fn areas_are_posts_and_pages_without_a_word_of_them() {
        let node = |role: &str, rect: [i64; 4], children: Vec<AxNode>| AxNode {
            role: role.into(),
            title: Some("private words".into()),
            enabled: true,
            owner: Some(APP),
            rect,
            children,
            ..Default::default()
        };
        let quoted = node("article", [120, 260, 300, 60], vec![]);
        let mut foreign = node("article", [100, 700, 400, 90], vec![]);
        foreign.owner = Some(OTHER);
        let tree = [node(
            "document",
            [0, 80, 800, 520],
            vec![
                node("article", [100, -150, 400, 300], vec![]),
                node("article", [100, 160, 400, 300], vec![quoted]),
                node(
                    "group",
                    [0, 0, 1, 1],
                    vec![node("article", [100, 900, 400, 300], vec![])],
                ),
                node("aria_row", [500, 160, 200, 40], vec![]),
                node(
                    "aria_row",
                    [100, 460, 410, 400],
                    vec![node("article", [105, 465, 400, 390], vec![])],
                ),
                node("button", [10, 10, 20, 20], vec![]),
                node("article", [2000, 160, 400, 300], vec![]),
                foreign,
            ],
        )];
        let out = areas(&tree, APP, [800, 600]);
        let got: Vec<(&str, i64)> = out.iter().map(|e| (e.role.as_str(), e.y)).collect();
        assert_eq!(got[0], ("document", 80));
        assert_eq!(got.len(), 7, "{got:?}");
        assert!(got.contains(&("article", 465)), "a post in a list item is a post");
        assert!(got.contains(&("article", -150)) && got.contains(&("article", 900)) && got.contains(&("row", 160)));
        assert!(!got.contains(&("article", 260)), "a quoted post is part of its post");
        assert!(out.iter().all(|e| e.label.is_none()));
        assert!(out[1..].iter().all(|e| e.title.is_none()), "no words of a post");
    }

    #[test]
    fn full_screen_is_the_default_scope_and_captures_the_display() {
        let plan = plan_capture(
            &CaptureScope::FullScreen { display: 1 },
            [0.0, 0.0, 1920.0, 1080.0],
            &[],
        )
        .unwrap();
        assert_eq!(
            plan,
            CapturePlan {
                region: [0.0, 0.0, 1920.0, 1080.0],
                keep: None,
                windows: None
            }
        );
    }

    #[test]
    fn private_display_follows_the_top_window_of_the_bound_instance() {
        let display = |id, origin| DisplayInfo {
            id,
            origin,
            width_pt: 1280.0,
            height_pt: 800.0,
            scale: 1.0,
        };
        let displays = [display(1, [0.0, 0.0]), display(7, [-1280.0, -200.0])];
        let win = |owner, rect, on_screen| WindowInfo { owner, rect, on_screen };
        let primary = [50.0, 50.0, 800.0, 500.0];
        let windows = [
            win(OTHER, primary, true),
            win(REUSED, primary, true),
            win(APP, primary, false),
            win(APP, [10.0, -150.0, 100.0, 50.0], true), // gap between displays
            win(APP, [-320.0, 50.0, 400.0, 200.0], true),
            win(APP, primary, true),
        ];
        assert_eq!(private_display(APP, &displays, &windows), Some(7));
        assert_eq!(private_display(APP, &displays, &windows[..4]), None);
        let tie = win(APP, [-100.0, 10.0, 200.0, 50.0], true);
        assert_eq!(private_display(APP, &displays, &[tie]), Some(1));
    }

    #[test]
    fn private_mode_crops_to_the_target_and_fails_closed() {
        let win = |owner, rect, on_screen| WindowInfo { owner, rect, on_screen };
        let windows = [
            win(APP, [100.0, 100.0, 400.0, 300.0], true),
            win(APP, [600.0, 120.0, 100.0, 100.0], true),
            win(OTHER, [0.0, 0.0, 1920.0, 1080.0], true),
            win(REUSED, [50.0, 50.0, 10.0, 10.0], true),
            win(APP, [900.0, 900.0, 50.0, 50.0], false),
        ];
        let plan = plan_capture(&private(), [0.0, 0.0, 1920.0, 1080.0], &windows).unwrap();
        assert_eq!(plan.region, [92.0, 92.0, 616.0, 316.0]);
        assert_eq!(plan.windows, Some(2));
        assert_eq!(plan.keep.unwrap().len(), 2);
        // Only other apps' windows, or the target minimized: nothing at all.
        assert_eq!(
            plan_capture(&private(), [0.0, 0.0, 1920.0, 1080.0], &windows[2..]),
            Err(Refusal::NoTargetWindow)
        );
    }

    #[test]
    fn frame_guard_latches_on_a_foreign_frame_or_pid_reuse() {
        let alive = Probe(Some(1000));
        let mut g = FrameGuard::new(&private());
        assert!(g.allow(Some(APP), &alive));
        assert!(!g.allow(Some(OTHER), &alive));
        assert!(!g.allow(Some(APP), &alive), "stays stopped for good");
        let mut g = FrameGuard::new(&private());
        assert!(!g.allow(Some(APP), &Probe(Some(2000))), "pid reused");
        let mut g = FrameGuard::new(&private());
        assert!(!g.allow(None, &alive), "unknown owner");
        let mut g = FrameGuard::new(&CaptureScope::FullScreen { display: 1 });
        assert!(g.allow(None, &Probe(None)));
    }

    fn node(role: &str, title: &str, owner: TargetBinding, rect: [i64; 4]) -> AxNode {
        AxNode {
            role: role.into(),
            title: Some(title.into()),
            enabled: true,
            owner: Some(owner),
            rect,
            ..Default::default()
        }
    }

    #[test]
    fn element_table_holds_only_the_target_and_skips_secure_fields() {
        let mut login = node("group", "login", APP, [0, 0, 400, 300]);
        let mut password = node("field", "Password", APP, [10, 50, 200, 20]);
        password.secure = true;
        password.children.push(node("text", "inner", APP, [12, 52, 10, 10]));
        let mut disabled = node("button", "Later", APP, [10, 10, 50, 20]);
        disabled.enabled = false;
        login.children = vec![
            node("text", "Welcome", APP, [10, 0, 80, 10]),
            password,
            node("button", "Sign in", APP, [100, 100, 60, 20]),
            disabled,
            node("field", "User", APP, [10, 20, 200, 20]),
            node("button", "Other app", OTHER, [10, 200, 60, 20]),
            node("button", "Offscreen", APP, [5000, 5000, 10, 10]),
        ];
        let (table, truncated) = element_table(&[login], APP, [400, 300]);
        let names: Vec<_> = table
            .iter()
            .map(|e| (e.n.unwrap(), e.title.clone().unwrap(), e.enabled))
            .collect();
        assert_eq!(
            names,
            vec![
                (1, "User".to_string(), None),
                (2, "Sign in".to_string(), None),
                (3, "Later".to_string(), Some(false)),
                (4, "Welcome".to_string(), None),
            ]
        );
        assert!(!truncated);
        let many: Vec<AxNode> = (0..200).map(|i| node("button", "b", APP, [i, 0, 1, 1])).collect();
        let (table, truncated) = element_table(&many, APP, [400, 300]);
        assert_eq!((table.len(), truncated), (MAX_ELEMENTS, true));
    }

    #[test]
    fn article_hints_return_only_intersecting_bounds_and_filtered_children() {
        let mut post = node("article", "aggregate text", APP, [30, -500, 300, 560]);
        post.label = Some("hidden".into());
        post.value = Some("hidden".into());
        post.children = vec![
            node("button", "Like", APP, [50, 20, 40, 20]),
            node("text", "Scrolled out", APP, [60, -80, 50, 20]),
            node("article", "Nested", OTHER, [50, 10, 90, 20]),
        ];
        let mut secret = node("field", "Password", APP, [5, 20, 150, 20]);
        secret.secure = true;
        secret.children.push(node("article", "Hidden", APP, [5, 20, 80, 20]));
        let roots = [
            post,
            secret,
            node("article", "Outside", APP, [30, 300, 200, 90]),
            node("article", "Empty", APP, [30, 20, 0, 10]),
        ];
        let size = [400, 300];
        let ordinary = element_table(&roots, APP, size);
        assert_eq!(ordinary.0.len(), 1);
        assert_eq!(ordinary, query_table(&roots, APP, size, &["like".into()], false));
        let (rows, truncated) = query_table(&roots, APP, size, &["article".into()], true);
        assert!(!truncated);
        assert_eq!(rows.len(), 2);
        assert_eq!(rows[0], ordinary.0[0]);
        assert_eq!(
            serde_json::to_value(&rows[1]).unwrap(),
            serde_json::json!({"n": 2, "role": "article", "x": 30, "y": -500, "w": 300, "h": 560})
        );
    }

    #[test]
    fn a_crowded_feed_retains_the_page_and_post_context() {
        let mut roots: Vec<_> = (0..200)
            .map(|i| node("button", "Unrelated", APP, [0, i, 10, 1]))
            .collect();
        let mut post = node("article", "", APP, [300, 500, 400, 300]);
        post.children = vec![
            node("link", "@author", APP, [350, 510, 100, 30]),
            node("text", "Body", APP, [350, 600, 200, 30]),
            node("button", "2 likes. Unlike", APP, [350, 750, 60, 30]),
        ];
        let mut doc = node("document", "Home / X", APP, [0, 100, 1000, 900]);
        doc.children.push(post);
        roots.push(doc);
        roots.push(node("field", "Address and search bar", APP, [150, 60, 450, 30]));
        roots.push(node("button", "Like", APP, [350, 900, 60, 30]));
        let hints = ["article", "address", "like", "unlike"].map(String::from);
        let (rows, truncated) = query_table(&roots, APP, [1000, 1000], &hints, true);
        assert!(truncated);
        assert_eq!(rows.len(), MAX_ELEMENTS);
        assert!(rows.iter().any(|e| e.role == "article"));
        for name in [
            "Home / X",
            "Address and search bar",
            "@author",
            "Body",
            "2 likes. Unlike",
            "Like",
        ] {
            assert!(rows.iter().any(|e| e.title.as_deref() == Some(name)), "{name}");
        }
    }

    #[test]
    fn name_hints_match_word_starts_like_the_resolver() {
        let terms = vec!["chat".to_string(), "pre".to_string()];
        let composer = node("field", "Work with ChatGPT", APP, [0, 0, 100, 20]);
        assert_eq!(name_hits(&composer, &terms), 1);
        let folder = node("cell", "10th Pre-Board", APP, [0, 0, 100, 20]);
        assert_eq!(name_hits(&folder, &terms), 1);
        // A short name word ("on") never matches by its start.
        let on = node("button", "On", APP, [0, 0, 10, 10]);
        assert_eq!(name_hits(&on, &["only".to_string()]), 0);
        assert_eq!(name_hits(&on, &["on".to_string()]), 1);
    }

    #[test]
    fn a_crowded_table_keeps_the_match_and_what_sits_inside_it() {
        // 200 rows above the message box: without hints it is cut off.
        let mut roots: Vec<AxNode> = (0..200)
            .map(|i| node("button", "Archive", APP, [0, i, 10, 1]))
            .collect();
        roots.push(node("field", "Work with ChatGPT", APP, [400, 900, 500, 60]));
        roots.push(node("link", "github.com/x/y", APP, [420, 910, 200, 30])); // inside the box
        roots.push(node("link", "elsewhere", APP, [10, 950, 50, 20]));
        let (table, truncated) = query_table(&roots, APP, [1000, 1000], &["chat".to_string()], false);
        assert!(truncated);
        let names: Vec<_> = table.iter().filter_map(|e| e.title.clone()).collect();
        assert!(names.contains(&"Work with ChatGPT".to_string()), "{names:?}");
        assert!(names.contains(&"github.com/x/y".to_string()), "the link inside stays");
        assert!(!names.contains(&"elsewhere".to_string()));
        assert_eq!(table.len(), MAX_ELEMENTS);
    }

    #[test]
    fn elements_in_a_dialog_carry_its_title_and_text() {
        let mut win = node("window", "Reports", APP, [0, 0, 400, 300]);
        let mut dialog = node("group", "Delete report", APP, [50, 50, 300, 200]);
        dialog.dialog = true;
        let mut pw = node("field", "Password", APP, [60, 100, 100, 20]);
        pw.secure = true;
        pw.children.push(node("text", "hunter2", APP, [60, 100, 10, 10]));
        dialog.children = vec![
            node("text", "Delete  \"Report 12\"?", APP, [60, 60, 200, 20]),
            node("text", "This cannot\nbe undone.", APP, [60, 80, 200, 20]),
            node("text", "Delete report", APP, [60, 90, 200, 5]), // the title again: once
            pw,
            node("text", "Other app", OTHER, [60, 120, 50, 10]),
            node("button", "OK", APP, [60, 150, 50, 20]),
        ];
        win.children = vec![node("button", "New", APP, [10, 10, 50, 20]), dialog];
        let (table, _) = element_table(&[win], APP, [400, 300]);
        let ok = table.iter().find(|e| e.title.as_deref() == Some("OK")).unwrap();
        let text = "Delete report Delete \"Report 12\"? This cannot be undone.";
        assert_eq!(ok.dialog.as_deref(), Some(text));
        let new = table.iter().find(|e| e.title.as_deref() == Some("New")).unwrap();
        assert_eq!(new.dialog, None, "outside the dialog");
        assert!(
            serde_json::to_value(new).unwrap().get("dialog").is_none(),
            "omitted outside"
        );
        assert_eq!(serde_json::to_value(ok).unwrap()["dialog"], text);
    }

    #[test]
    fn dialog_text_is_capped_and_an_empty_inner_dialog_keeps_the_outer_one() {
        let mut outer = node("window", "Erase disk?", APP, [0, 0, 400, 300]);
        outer.dialog = true;
        let mut inner = node("group", "", APP, [0, 0, 400, 300]);
        inner.title = None;
        inner.dialog = true;
        inner.children = vec![node("button", "Erase", APP, [10, 10, 50, 20])];
        outer.children = vec![inner];
        let (table, _) = element_table(&[outer], APP, [400, 300]);
        assert_eq!(table[0].dialog.as_deref(), Some("Erase disk?"));
        let mut long = node("window", &"x".repeat(500), APP, [0, 0, 400, 300]);
        long.dialog = true;
        assert_eq!(dialog_text(&long, APP).chars().count(), DIALOG_LIMIT);
    }

    #[test]
    fn other_apps_names_never_reach_the_wire() {
        assert_eq!(frontmost_for_wire(Some(APP), &private()), Some("FixtureApp".into()));
        assert_eq!(frontmost_for_wire(Some(OTHER), &private()), None);
        assert_eq!(
            frontmost_for_wire(Some(OTHER), &CaptureScope::FullScreen { display: 1 }),
            None
        );
    }
}
