//! The OS seams. Each client implements these for its platform; `fakes`
//! implements them for tests on any OS.

use crate::plan::PlannedEvent;
use crate::privacy::{AxNode, CapturePlan, ProcessProbe, TargetBinding, WindowInfo};
use crate::protocol::brain::AxFocus;
use crate::protocol::{AxElement, DisplayInfo, Mode, Point};

/// One encoded frame.
#[derive(Debug, Clone)]
pub struct Frame {
    pub jpeg: Vec<u8>,
    pub width: u32,
    pub height: u32,
    /// The process the pixels came from: Some(binding) for a Private-mode
    /// frame built only from that process's windows, None for full screen.
    pub owner: Option<TargetBinding>,
}

pub trait Capture {
    /// Re-read the display layout before bounds are used for a frame
    /// (#748). Default: no-op for backends that already read live
    /// coordinates (X11) or cannot change (portal snapshots). The session
    /// calls this at the top of every capture cycle.
    fn refresh(&mut self) {}
    fn displays(&self) -> Vec<DisplayInfo>;
    /// `[x, y, w, h]` of a display in global points.
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]>;
    /// Top-level windows with their owning process (for Private mode).
    fn windows(&self) -> Vec<WindowInfo>;
    /// Capture what `plan` allows: its region, masked to `plan.keep` when set.
    /// Windows: Windows.Graphics.Capture (per window in Private mode).
    /// Linux: X11 per-window capture, or the ScreenCast portal on Wayland.
    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String>;
}

#[derive(Debug, Clone, PartialEq)]
pub enum AxAction {
    Press,
    Focus,
    Insert(String),
}

/// Where a text shows (`Accessibility::find_text`): places, not words.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct TextSpots {
    /// Each place, as one rectangle per line of it.
    pub spots: Vec<Vec<[i64; 4]>>,
    pub selected: bool,
}

pub trait Accessibility {
    /// The bound target's accessibility tree, rects in pixels of the frame
    /// that shows `region` at `frame` size. Reads only that process.
    /// Windows: UI Automation. Linux: AT-SPI.
    fn tree(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxNode>, String>;
    /// Act on an element without the pointer (invoke, focus, set value).
    /// Returns the `observed.via` value: ax-press, ax-focus, ax-insert, ax-value.
    fn act(&mut self, target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String>;
    /// The target's pages and the posts in them (`privacy::areas`), alone: a
    /// system that can ask for just these answers sooner than with the tree.
    fn areas(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxElement>, String> {
        Ok(crate::privacy::areas(&self.tree(target, region, frame)?, target, frame))
    }
    /// Where `wanted` shows on the target's page or document, in frame pixels,
    /// and whether it is what is selected there. `deselect` first drops the
    /// selection. None when this system or app cannot tell.
    fn find_text(
        &mut self,
        _target: TargetBinding,
        _region: [f64; 4],
        _frame: [u32; 2],
        _wanted: &str,
        _deselect: bool,
    ) -> Result<Option<TextSpots>, String> {
        Ok(None)
    }
    /// Scroll the target's page so that the `place`th place of `wanted` (from
    /// 1, and round again past the last) shows, wherever on the page it is.
    /// The place it went to, 0 for none; None when this cannot be told.
    fn reveal_text(&mut self, _target: TargetBinding, _wanted: &str, _place: u32) -> Result<Option<u32>, String> {
        Ok(None)
    }
    /// Scroll the target's page to the control called `name`, if exactly one
    /// out of view has that name and none in view. How many out of view do
    /// (0 when one is in view); None when this cannot be told.
    fn reveal_control(&mut self, _target: TargetBinding, _name: &str) -> Result<Option<u32>, String> {
        Ok(None)
    }
    /// What Space or Return would press in the target now (`client.state`
    /// `ax_focus`): role and name, never a value. None when it cannot be
    /// named; the safety gate then asks before typing a space or a line break.
    fn focus(&mut self, _target: TargetBinding) -> Result<Option<AxFocus>, String> {
        Ok(None)
    }
    /// [`focus`](Self::focus) for a full-screen session (no bound app): the
    /// focused control of the app in front, by the same rules (role and
    /// name, never a value; a password field only says so). None when it
    /// cannot be named, or the front app is one input would not reach.
    fn focus_front(&mut self) -> Result<Option<AxFocus>, String> {
        Ok(None)
    }
}

/// What `Input::open` started: the app's name as the system shows it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Opened {
    App(String),
    Folder,
    Link,
}

pub trait Input {
    /// `input_backend` in session.create.
    fn name(&self) -> &'static str;
    /// Post events. Background mode delivers to `target` only (no pointer
    /// takeover); drive mode posts system input. Returns `observed.via`.
    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String>;
    /// Open an app or a folder by its name, or a web address (drive mode
    /// only). Starts nothing unless one app clearly has that name.
    fn open(&mut self, _name: &str) -> Result<Opened, String> {
        Err("bad_command: this client cannot open apps or folders yet".into())
    }
    /// Keys and buttons the agent holds down now (`plan::Held::names`). A
    /// backend that posts system input tracks them, leaves them out of its
    /// "user holds a modifier" check, and lets go of them in `release_all`.
    fn held(&self) -> Vec<String> {
        Vec::new()
    }
    /// The pointer in global points, for `client.state`. None: not known.
    fn pointer(&self) -> Option<Point> {
        None
    }
    /// The app instance in front, for `client.state` `frontmost_app` (sent
    /// only when it is the target). None: not known.
    fn frontmost(&self) -> Option<TargetBinding> {
        None
    }
    /// The window in front covers its whole display (a film, a game, a slide
    /// show). A maximized window does not. False: not known.
    fn full_screen(&self) -> bool {
        false
    }
    /// Let go of everything the agent holds; returns what was released. The
    /// session calls it on Esc twice, user takeover, a failed post, `release
    /// all` and exit. A backend whose post fails part way through also
    /// releases before returning the error.
    fn release_all(&mut self) -> Result<Vec<String>, String> {
        Ok(Vec::new())
    }
    /// Let go as a stop does (Esc twice, takeover, a failed post, exit): a
    /// held mouse button first goes back to where it went down
    /// (`Held::let_go_events`), so the control it was dragged onto does not
    /// fire. Backends that hold a button override it.
    fn let_go(&mut self) -> Result<Vec<String>, String> {
        self.release_all()
    }
}

/// Every OS seam a client needs, boxed so the session is OS-neutral.
pub struct Backends {
    pub capture: Box<dyn Capture>,
    pub ax: Box<dyn Accessibility>,
    pub input: Box<dyn Input>,
    pub probe: Box<dyn ProcessProbe>,
}
