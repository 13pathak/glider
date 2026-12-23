//! Glider's own on-screen pointer, the Windows port of the macOS
//! companion ("the Drop", app/Sources/GliderClient/UI): an orange drop
//! whose tip is where Glider acts, with a white symbol in it for what Glider
//! is doing and, only when there is something to read, a bubble.
//! It flies to each action's spot on an arc that bows up the screen, leaning
//! into the flight with a fading trail. It is independent of the user's own
//! mouse: it appears beside it when a task starts, then stays where it last
//! acted, whatever the user's mouse does.
//!
//! This module is the platform-free part (shapes, colours, motion), unit
//! tested; `win::pointer` puts it in a click-through window that screen
//! capture leaves out.

/// The drop's box, in points (96 dpi pixels): a circle (r 9, centre 16,16)
/// with a tangent point at (3, 3), which is the tip, as on macOS.
pub const BOX: f64 = 28.0;
pub const TIP: (f64, f64) = (3.0, 3.0);
const CENTRE: (f64, f64) = (16.0, 16.0);
const RADIUS: f64 = 9.0;
/// The two tangent points from the tip to the circle.
const TANGENTS: [(f64, f64); 2] = [(18.43, 7.34), (7.34, 18.43)];
/// Where the drop rests from the user's cursor (its tip), as on macOS.
pub const REST_OFFSET: (f64, f64) = (24.0, 20.0);
/// After landing, the drop stays on the spot this long before it goes back
/// to the user's cursor.
pub const HOLD_S: f64 = 2.5;
/// Guide's `point`: the drop stays on the place this long (macOS
/// guideInkSeconds).
pub const POINT_HOLD_S: f64 = 6.0;
/// The click ripple (macOS Overlay.swift): a ring 26 points across that
/// grows from 0.4 to 1.6 times and fades out over 0.6 s.
const RIPPLE_S: f64 = 0.6;
const RIPPLE_D: f64 = 26.0;
/// The most the drop leans into a flight, in degrees (macOS maxTilt).
const MAX_TILT: f64 = 40.0;
const TRAIL_SAMPLES: usize = 12;
const TRAIL_STEP_S: f64 = 0.022;

/// The bubble, in points from the tip: beside the drop.
const BUBBLE: (f64, f64) = (28.0, 0.0);
const BUBBLE_PAD: (f64, f64) = (10.0, 7.0);
const BUBBLE_RADIUS: f64 = 10.0;
/// The widest a bubble's text may be, in points.
pub const BUBBLE_TEXT_MAX_W: f64 = 240.0;
/// The most characters a bubble shows.
const BUBBLE_MAX_CHARS: usize = 220;
/// Room for the soft shadow around the shapes.
const MARGIN: f64 = 4.0;

/// What the brain is doing, from its `computer.label.updated` labels.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Look {
    Idle,
    Listening,
    Thinking,
    Working,
    Waiting,
    Paused,
}

impl Look {
    pub fn of(label: &str) -> Look {
        match label {
            "Listening" => Look::Listening,
            "Thinking" => Look::Thinking,
            "Working" => Look::Working,
            "Waiting for you" => Look::Waiting,
            "Paused" => Look::Paused,
            _ => Look::Idle,
        }
    }
}

/// The white symbol inside the drop: what Glider does now, without a word
/// beside it that would cover the page.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Symbol {
    None,
    /// Three short bars: it listens.
    Bars,
    /// The bars move: it hears the user.
    Hearing,
    /// Three dots, one after the other larger: it works out what to do.
    Dots,
    /// A lightning bolt: it acts.
    Bolt,
    /// An exclamation mark in a yellow drop: it waits for the user.
    Alert,
    Pause,
}

impl Symbol {
    /// The steps the symbol moves through, [`STEPS_PER_S`] a second.
    fn steps(self) -> u32 {
        match self {
            Symbol::Hearing => 4,
            Symbol::Dots => 3,
            _ => 1,
        }
    }

    pub fn step(self, now: f64) -> u32 {
        (now.max(0.0) * STEPS_PER_S) as u32 % self.steps()
    }

    /// The drop's gradient, light (top left) to deep (bottom right), as RGB:
    /// the macOS palette's canopy, or hold while it waits for the user.
    pub fn colours(self) -> [u32; 3] {
        match self {
            Symbol::Alert | Symbol::Pause => [0xF6C040, 0xF2A600, 0xD48A00],
            _ => [0xFF8F61, 0xFF6233, 0xE34A1C],
        }
    }

    /// How far `p` is outside the symbol, in points from the circle's
    /// centre (negative: inside).
    fn distance(self, step: u32, p: (f64, f64)) -> f64 {
        // An upright bar with round ends.
        let bar = |x: f64, y: f64, half: f64, r: f64| (p.0 - x).hypot(((p.1 - y).abs() - half).max(0.0)) - r;
        let dot = |x: f64, y: f64, r: f64| (p.0 - x).hypot(p.1 - y) - r;
        match self {
            Symbol::None => f64::INFINITY,
            Symbol::Bars => bar(-3.6, 0.0, 0.9, 1.05)
                .min(bar(0.0, 0.0, 2.6, 1.05))
                .min(bar(3.6, 0.0, 0.9, 1.05)),
            Symbol::Hearing => {
                const HALF: [[f64; 3]; 4] = [[1.0, 4.4, 2.4], [3.2, 2.6, 4.0], [4.0, 4.2, 1.2], [2.2, 1.6, 3.4]];
                let h = HALF[step as usize % 4];
                bar(-3.6, 0.0, h[0], 1.05)
                    .min(bar(0.0, 0.0, h[1], 1.05))
                    .min(bar(3.6, 0.0, h[2], 1.05))
            }
            Symbol::Dots => {
                let r = |n: u32| if n == step % 3 { 1.8 } else { 1.05 };
                dot(-4.0, 0.0, r(0)).min(dot(0.0, 0.0, r(1))).min(dot(4.0, 0.0, r(2)))
            }
            Symbol::Bolt => polygon(&BOLT, p) - 0.3,
            Symbol::Alert => bar(0.0, -1.7, 2.5, 1.25).min(dot(0.0, 4.4, 1.4)),
            Symbol::Pause => bar(-2.3, 0.0, 2.9, 1.2).min(bar(2.3, 0.0, 2.9, 1.2)),
        }
    }
}

const STEPS_PER_S: f64 = 6.0;
const BOLT: [(f64, f64); 6] = [
    (1.6, -6.0),
    (-3.6, 1.0),
    (-0.5, 1.0),
    (-1.6, 6.0),
    (3.6, -1.2),
    (0.5, -1.2),
];

/// The signed distance from `p` to a polygon's outline (negative inside).
fn polygon(corners: &[(f64, f64)], p: (f64, f64)) -> f64 {
    let mut nearest = f64::INFINITY;
    let mut inside = false;
    for (i, a) in corners.iter().enumerate() {
        let b = corners[(i + 1) % corners.len()];
        let (ex, ey) = (b.0 - a.0, b.1 - a.1);
        let (wx, wy) = (p.0 - a.0, p.1 - a.1);
        let t = ((wx * ex + wy * ey) / (ex * ex + ey * ey)).clamp(0.0, 1.0);
        nearest = nearest.min((wx - ex * t).hypot(wy - ey * t));
        if (a.1 > p.1) != (b.1 > p.1) && p.0 < ex * (p.1 - a.1) / ey + a.0 {
            inside = !inside;
        }
    }
    if inside { -nearest } else { nearest }
}

/// An act can be over in 5 ms: the bolt shows this long at least.
const ACTED_S: f64 = 0.7;
/// After the user stopped speaking, the dots show until something happens,
/// and this long at most (a noise asks for nothing).
const THINKING_S: f64 = 8.0;
/// Speech that never ends was not speech.
const HEARING_S: f64 = 20.0;

/// Which symbol shows, from what the session reports.
#[derive(Debug, Clone, Copy)]
pub struct Status {
    look: Look,
    hearing: Option<f64>,
    /// When the user stopped speaking, until Glider did or said something.
    asked: Option<f64>,
    acted: Option<f64>,
}

impl Status {
    pub fn new() -> Status {
        Status {
            look: Look::Idle,
            hearing: None,
            asked: None,
            acted: None,
        }
    }

    pub fn look(&mut self, look: Look, now: f64) {
        if self.look == Look::Working && look != Look::Working {
            self.acted = Some(now);
            self.asked = None;
        }
        self.look = look;
    }

    pub fn hearing(&mut self, active: bool, now: f64) {
        if active {
            self.hearing = Some(now);
            self.asked = None;
        } else if self.hearing.take().is_some() {
            self.asked = Some(now);
        }
    }

    /// Glider answered, or showed what was asked for: nothing is pending.
    pub fn answered(&mut self) {
        self.asked = None;
    }

    pub fn symbol(&self, now: f64) -> Symbol {
        let within = |since: Option<f64>, s: f64| since.is_some_and(|t| now - t < s);
        match self.look {
            Look::Waiting => Symbol::Alert,
            Look::Paused => Symbol::Pause,
            Look::Working => Symbol::Bolt,
            _ if within(self.acted, ACTED_S) => Symbol::Bolt,
            _ if within(self.hearing, HEARING_S) => Symbol::Hearing,
            Look::Thinking => Symbol::Dots,
            _ if within(self.asked, THINKING_S) => Symbol::Dots,
            Look::Listening => Symbol::Bars,
            Look::Idle => Symbol::None,
        }
    }
}

impl Default for Status {
    fn default() -> Self {
        Status::new()
    }
}

// ------------------------------------------------------------------ bubble

/// Whether Live's spoken answer has to be read. Windows plays no voice, so a
/// question, a refusal or an answer must show; "On it" and "Scrolling down
/// for you..." say what the symbol shows, and only cover the page. When in
/// doubt it shows; the tray's Activity box keeps every word.
pub fn worth_reading(text: &str) -> bool {
    let t = text.trim().to_lowercase().replace('\u{2019}', "'");
    let words: Vec<&str> = t
        .split(|c: char| !(c.is_alphanumeric() || c == '\''))
        .filter(|w| !w.is_empty())
        .collect();
    const PROBLEM: [&str; 16] = [
        "not", "no", "cannot", "unable", "sorry", "which", "what", "where", "who", "error", "failed", "wrong", "busy",
        "but", "only", "blocked",
    ];
    if t.contains('?') || words.iter().any(|w| w.ends_with("n't") || PROBLEM.contains(w)) {
        return true;
    }
    const AGREED: [&str; 14] = [
        "ok",
        "okay",
        "done",
        "sure",
        "right",
        "got",
        "understood",
        "alright",
        "all",
        "great",
        "yes",
        "certainly",
        "absolutely",
        "perfect",
    ];
    let trails_off = t.ends_with("...") || t.ends_with('…');
    let agrees = words.first().is_none_or(|w| AGREED.contains(w));
    let figures = t.contains(|c: char| c.is_ascii_digit());
    !(trails_off && words.len() <= 16 || agrees && !figures && words.len() <= 8)
}

#[derive(Debug, Clone, PartialEq)]
pub struct Bubble {
    pub text: String,
    pub start: f64,
}

impl Bubble {
    /// None for empty text. Long text is cut with an ellipsis.
    pub fn new(text: &str, now: f64) -> Option<Bubble> {
        let text = text.split_whitespace().collect::<Vec<_>>().join(" ");
        if text.is_empty() {
            return None;
        }
        let text = if text.chars().count() > BUBBLE_MAX_CHARS {
            let cut: String = text.chars().take(BUBBLE_MAX_CHARS - 1).collect();
            format!("{}…", cut.trim_end())
        } else {
            text
        };
        Some(Bubble { text, start: now })
    }

    /// Long enough to read (macOS: 3 s, plus a little per word).
    pub fn expired(&self, now: f64) -> bool {
        let chars = self.text.chars().count() as f64;
        let words = self.text.split(' ').count() as f64;
        now > self.start + (0.022 * chars).min(0.9) + 3.0 + 0.04 * words + 0.4
    }
}

// ------------------------------------------------------------------ motion

/// The drop's look in flight: its lean, its size, and the trail behind it.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Pose {
    /// Degrees, clockwise on screen.
    pub tilt: f64,
    /// 1 at rest, up to 1.12 mid-flight.
    pub size: f64,
    /// Newest first.
    pub trail: Vec<Dot>,
}

impl Pose {
    pub fn rest() -> Pose {
        Pose {
            tilt: 0.0,
            size: 1.0,
            trail: Vec::new(),
        }
    }

    pub fn at_rest(&self) -> bool {
        self.tilt == 0.0 && self.size == 1.0 && self.trail.is_empty()
    }
}

/// One trail dot: where (screen pixels), how big (points) and how strong.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Dot {
    pub at: (f64, f64),
    pub diameter: f64,
    pub alpha: f64,
}

/// A flight from `start` to `end`: a quadratic Bezier that bows up the
/// screen, eased in and out (Flight.swift).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Flight {
    pub start: (f64, f64),
    pub control: (f64, f64),
    pub end: (f64, f64),
    pub start_time: f64,
    pub duration: f64,
}

impl Flight {
    /// `scale`: pixels per point, so a flight looks the same at any DPI.
    pub fn plan(start: (f64, f64), end: (f64, f64), at: f64, scale: f64) -> Flight {
        let (dx, dy) = (end.0 - start.0, end.1 - start.1);
        let d = dx.hypot(dy).max(0.001);
        let mid = ((start.0 + end.0) / 2.0, (start.1 + end.1) / 2.0);
        // The unit normal of start -> end that points up the screen.
        let mut n = (-dy / d, dx / d);
        if n.1 > 0.0 || (n.1 == 0.0 && n.0 > 0.0) {
            n = (-n.0, -n.1);
        }
        let points = d / scale;
        let lift = (points * 0.22).min(110.0) * scale;
        Flight {
            start,
            control: (mid.0 + n.0 * lift, mid.1 + n.1 * lift),
            end,
            start_time: at,
            duration: (points / 900.0).clamp(0.55, 1.2),
        }
    }

    fn progress(&self, time: f64) -> f64 {
        ((time - self.start_time) / self.duration).clamp(0.0, 1.0)
    }

    fn ease(u: f64) -> f64 {
        if u < 0.5 {
            4.0 * u * u * u
        } else {
            1.0 - (-2.0 * u + 2.0).powi(3) / 2.0
        }
    }

    fn bezier(&self, e: f64) -> (f64, f64) {
        let (a, b, c) = ((1.0 - e) * (1.0 - e), 2.0 * (1.0 - e) * e, e * e);
        (
            a * self.start.0 + b * self.control.0 + c * self.end.0,
            a * self.start.1 + b * self.control.1 + c * self.end.1,
        )
    }

    pub fn point_at(&self, time: f64) -> (f64, f64) {
        self.bezier(Self::ease(self.progress(time)))
    }

    pub fn done(&self, time: f64) -> bool {
        time >= self.start_time + self.duration
    }

    /// The drop's lean, size and trail at `time` (Flight.swift `pose`,
    /// `trail`): it turns toward its travel, most at mid-flight.
    pub fn pose(&self, time: f64) -> Pose {
        let u = self.progress(time);
        let e = Self::ease(u);
        let tan = (
            2.0 * (1.0 - e) * (self.control.0 - self.start.0) + 2.0 * e * (self.end.0 - self.control.0),
            2.0 * (1.0 - e) * (self.control.1 - self.start.1) + 2.0 * e * (self.end.1 - self.control.1),
        );
        // The tip points up-left (-135 degrees) at rest.
        let mut angle = tan.1.atan2(tan.0).to_degrees() + 135.0;
        while angle > 180.0 {
            angle -= 360.0;
        }
        while angle < -180.0 {
            angle += 360.0;
        }
        let w = (std::f64::consts::PI * u).sin();
        let mut trail = Vec::new();
        if !self.done(time) {
            for i in 1..=TRAIL_SAMPLES {
                let t = time - i as f64 * TRAIL_STEP_S;
                if t <= self.start_time {
                    break;
                }
                let k = (i - 1) as f64 / (TRAIL_SAMPLES - 1) as f64;
                trail.push(Dot {
                    at: self.point_at(t),
                    diameter: 7.0 - 6.0 * k,
                    alpha: 0.45 * (1.0 - k),
                });
            }
        }
        Pose {
            tilt: (angle * w).clamp(-MAX_TILT, MAX_TILT),
            size: 1.0 + 0.12 * w,
            trail,
        }
    }
}

/// Where the drop's tip is, in screen pixels, and where it is going.
#[derive(Debug, Clone, PartialEq)]
pub struct Motion {
    pub tip: (f64, f64),
    velocity: (f64, f64),
    flight: Option<Flight>,
    hold_until: f64,
    /// How long the current flight holds after landing, and whether it lands
    /// with a click ripple.
    hold: f64,
    ripples: bool,
    ripple_at: Option<f64>,
}

impl Motion {
    pub fn new(tip: (f64, f64)) -> Self {
        Motion {
            tip,
            velocity: (0.0, 0.0),
            flight: None,
            hold_until: f64::NEG_INFINITY,
            hold: HOLD_S,
            ripples: false,
            ripple_at: None,
        }
    }

    /// Fly to where an action lands. A new action mid-flight starts from
    /// where the drop is now.
    pub fn fly_to(&mut self, target: (f64, f64), now: f64, scale: f64) {
        self.fly(target, now, scale, HOLD_S, false);
    }

    /// Fly to `target` and stay `hold` seconds; `ripple`: a click went out
    /// there, shown with a ring when the drop lands.
    pub fn fly(&mut self, target: (f64, f64), now: f64, scale: f64, hold: f64, ripple: bool) {
        self.flight = Some(Flight::plan(self.tip, target, now, scale));
        self.velocity = (0.0, 0.0);
        self.hold = hold;
        self.ripples = ripple;
    }

    /// The click ripple's progress (0..1) at `now`, while it shows.
    pub fn ripple(&self, now: f64) -> Option<f64> {
        let k = (now - self.ripple_at?) / RIPPLE_S;
        (0.0..1.0).contains(&k).then_some(k)
    }

    /// Advance to `now` (`dt` seconds since the last step). `rest`: where the
    /// drop rests beside the user's cursor, or None to stay put. Returns
    /// whether it still moves.
    pub fn step(&mut self, now: f64, dt: f64, rest: Option<(f64, f64)>) -> bool {
        if let Some(f) = self.flight {
            self.tip = f.point_at(now);
            if f.done(now) {
                self.tip = f.end;
                self.flight = None;
                self.hold_until = now + self.hold;
                if self.ripples {
                    self.ripple_at = Some(now);
                }
            }
            return true;
        }
        let Some(goal) = rest.filter(|_| now >= self.hold_until) else {
            return now < self.hold_until;
        };
        // A spring toward the rest spot (BuddyModel.swift), stepped in small
        // slices so a slow frame cannot overshoot.
        let (k, damp) = (120.0, 2.0 * 120f64.sqrt() * 0.72);
        let mut left = dt.clamp(0.0, 0.1);
        while left > 0.0 {
            let h = left.min(1.0 / 120.0);
            let ax = k * (goal.0 - self.tip.0) - damp * self.velocity.0;
            let ay = k * (goal.1 - self.tip.1) - damp * self.velocity.1;
            self.velocity = (self.velocity.0 + ax * h, self.velocity.1 + ay * h);
            self.tip = (self.tip.0 + self.velocity.0 * h, self.tip.1 + self.velocity.1 * h);
            left -= h;
        }
        let far = (goal.0 - self.tip.0).hypot(goal.1 - self.tip.1) > 0.5;
        let moving = self.velocity.0.hypot(self.velocity.1) > 1.0;
        if !far && !moving {
            self.tip = goal;
            self.velocity = (0.0, 0.0);
        }
        far || moving
    }

    pub fn flying(&self) -> bool {
        self.flight.is_some()
    }

    /// The drop's pose now: leaning with a trail in flight, else at rest.
    pub fn pose(&self, now: f64) -> Pose {
        match self.flight {
            Some(f) => f.pose(now),
            None => Pose::rest(),
        }
    }
}

/// The rest spot for the user's cursor at `cursor`, `scale` pixels per point.
pub fn rest_for(cursor: (f64, f64), scale: f64) -> (f64, f64) {
    (cursor.0 + REST_OFFSET.0 * scale, cursor.1 + REST_OFFSET.1 * scale)
}

// ------------------------------------------------------------------ drawing

/// What one picture shows. Text is measured by GDI first: sizes in pixels.
pub struct Scene<'a> {
    pub symbol: Symbol,
    /// The symbol's step (`Symbol::step`).
    pub step: u32,
    pub pose: &'a Pose,
    /// The tip on screen (pixels): the trail's dots are placed from it.
    pub tip: (f64, f64),
    /// The bubble's wrapped text's width and height; shown only at rest.
    pub bubble: Option<(i32, i32)>,
    /// The click ripple's progress, around the tip.
    pub ripple: Option<f64>,
}

/// The picture for a layered window: premultiplied BGRA, top-down rows.
/// `opaque` marks the bubble's fully opaque pixels: GDI draws the text there and clears their alpha, which [`restore_alpha`] gives back.
pub struct Picture {
    pub width: usize,
    pub height: usize,
    pub bgra: Vec<u8>,
    pub opaque: Vec<bool>,
    /// Where the bubble's text goes, in pixels: left, top, right, bottom.
    pub bubble_text: Option<[i32; 4]>,
    /// The tip, in pixels from the picture's top left.
    pub tip: (i32, i32),
}

/// A rounded box, in points from the tip.
#[derive(Clone, Copy)]
struct RoundBox {
    x: f64,
    y: f64,
    w: f64,
    h: f64,
    r: f64,
}

impl RoundBox {
    fn distance(&self, p: (f64, f64)) -> f64 {
        let (cx, cy) = (self.x + self.w / 2.0, self.y + self.h / 2.0);
        let qx = ((p.0 - cx).abs() - (self.w / 2.0 - self.r)).max(0.0);
        let qy = ((p.1 - cy).abs() - (self.h / 2.0 - self.r)).max(0.0);
        qx.hypot(qy) - self.r
    }
}

/// Bounds in points from the tip: left, top, right, bottom.
type Bounds = [f64; 4];

fn union(a: Bounds, b: Bounds) -> Bounds {
    [a[0].min(b[0]), a[1].min(b[1]), a[2].max(b[2]), a[3].max(b[3])]
}

/// The picture for `scene` at `scale` pixels per point (dpi / 96).
pub fn picture(scene: &Scene, scale: f64) -> Picture {
    let pose = scene.pose;
    let resting = pose.at_rest();
    // The drop, in points from the tip: its box at rest; leaning, any
    // direction its corners can turn to.
    let reach = (BOX - TIP.0).hypot(BOX - TIP.1) * pose.size;
    let drop_bounds = if resting {
        [-TIP.0, -TIP.1, BOX - TIP.0, BOX - TIP.1]
    } else {
        [-reach, -reach, reach, reach]
    };
    let mut bounds = drop_bounds;
    let dots: Vec<((f64, f64), f64, f64)> = pose
        .trail
        .iter()
        .map(|d| {
            (
                ((d.at.0 - scene.tip.0) / scale, (d.at.1 - scene.tip.1) / scale),
                d.diameter / 2.0,
                d.alpha,
            )
        })
        .collect();
    for (c, r, _) in &dots {
        bounds = union(bounds, [c.0 - r, c.1 - r, c.0 + r, c.1 + r]);
    }
    let bubble = scene.bubble.filter(|_| resting).map(|(w, h)| RoundBox {
        x: BUBBLE.0,
        y: BUBBLE.1,
        w: w as f64 / scale + 2.0 * BUBBLE_PAD.0,
        h: h as f64 / scale + 2.0 * BUBBLE_PAD.1,
        r: BUBBLE_RADIUS,
    });
    if let Some(b) = bubble {
        bounds = union(bounds, [b.x, b.y, b.x + b.w, b.y + b.h]);
    }
    let ring = scene
        .ripple
        .map(|k| (RIPPLE_D / 2.0 * (0.4 + 1.2 * k), 0.4 + 1.2 * k, 0.7 * (1.0 - k)));
    if let Some((r, _, _)) = ring {
        bounds = union(bounds, [-r - 2.0, -r - 2.0, r + 2.0, r + 2.0]);
    }
    let bounds = [
        bounds[0] - MARGIN,
        bounds[1] - MARGIN,
        bounds[2] + MARGIN,
        bounds[3] + MARGIN + 1.0,
    ];
    let origin = ((bounds[0] * scale).floor(), (bounds[1] * scale).floor());
    let width = ((bounds[2] * scale).ceil() - origin.0) as usize;
    let height = ((bounds[3] * scale).ceil() - origin.1) as usize;
    let mut c = Canvas {
        width,
        height,
        scale,
        origin,
        px: vec![[0.0; 4]; width * height],
        opaque: vec![false; width * height],
    };
    let aa = 0.5 / scale; // half a pixel, in points
    let [hi, mid, deep] = scene.symbol.colours();
    // The drop in its own space: undo the lean and the size, about the tip.
    let (sin, cos) = pose.tilt.to_radians().sin_cos();
    let size = pose.size.max(0.01);
    let to_drop = move |p: (f64, f64)| {
        let (x, y) = (p.0 * cos + p.1 * sin, -p.0 * sin + p.1 * cos);
        (x / size + TIP.0, y / size + TIP.1)
    };
    let drop_d = move |p: (f64, f64)| drop_distance(to_drop(p)) * size;

    // Shadows, 1 pt lower, under the drop and the bubble.
    let shadow = |d: f64| 0.22 * (1.0 - smooth(d, 0.0, 2.5));
    c.paint(grow(drop_bounds, 3.0), |p| {
        Some(([0.0; 3], shadow(drop_d((p.0, p.1 - 1.0)))))
    });
    if let Some(b) = bubble {
        c.paint(grow([b.x, b.y, b.x + b.w, b.y + b.h], 3.0), |p| {
            Some(([0.0; 3], 0.6 * shadow(b.distance((p.0, p.1 - 1.0)))))
        });
    }
    // The click ripple: a ring around the tip, under the drop.
    if let Some((r, grow, alpha)) = ring {
        let half = grow; // a 2 pt stroke, grown with the ring
        c.paint(
            [-r - half - 1.0, -r - half - 1.0, r + half + 1.0, r + half + 1.0],
            |p| {
                let d = (p.0.hypot(p.1) - r).abs() - half;
                Some((rgb(0xFF6233), alpha * coverage(d, aa)))
            },
        );
    }
    // The trail, oldest first so the newest dots lie on top.
    for (centre, r, alpha) in dots.iter().rev() {
        c.paint(
            [
                centre.0 - r - 1.0,
                centre.1 - r - 1.0,
                centre.0 + r + 1.0,
                centre.1 + r + 1.0,
            ],
            |p| {
                let d = (p.0 - centre.0).hypot(p.1 - centre.1) - r;
                Some((rgb(mid), alpha * coverage(d, aa)))
            },
        );
    }
    if let Some(b) = bubble {
        c.paint_box(b, 0xFFFFFF, aa);
    }
    // The drop: a white rim, then the gradient body.
    c.paint(grow(drop_bounds, 2.0), |p| {
        let d = drop_d(p);
        let rim = coverage(d - 1.5, aa);
        (rim > 0.0).then_some(([1.0; 3], rim))
    });
    c.paint(drop_bounds, |p| {
        let a = coverage(drop_d(p), aa);
        if a <= 0.0 {
            return None;
        }
        let q = to_drop(p);
        let t = ((q.0 + q.1) / (2.0 * BOX)).clamp(0.0, 1.0);
        let body = if t < 0.5 {
            mix(rgb(hi), rgb(mid), t * 2.0)
        } else {
            mix(rgb(mid), rgb(deep), t * 2.0 - 1.0)
        };
        Some((body, a))
    });
    // The symbol, in white, leaning with the drop.
    if scene.symbol != Symbol::None {
        c.paint(drop_bounds, |p| {
            let q = to_drop(p);
            let d = scene.symbol.distance(scene.step, (q.0 - CENTRE.0, q.1 - CENTRE.1)) * size;
            let a = coverage(d, aa);
            (a > 0.0).then_some(([1.0; 3], a))
        });
    }

    let rect = |x0: f64, y0: f64, x1: f64, y1: f64| {
        [
            (x0 * scale - origin.0).round() as i32,
            (y0 * scale - origin.1).round() as i32,
            (x1 * scale - origin.0).round() as i32,
            (y1 * scale - origin.1).round() as i32,
        ]
    };
    let bubble_text = bubble.map(|b| {
        let [l, t, _, _] = rect(b.x + BUBBLE_PAD.0, b.y + BUBBLE_PAD.1, 0.0, 0.0);
        let (w, h) = scene.bubble.unwrap_or((0, 0));
        [l, t, l + w, t + h]
    });
    let mut bgra = vec![0u8; width * height * 4];
    for (i, p) in c.px.iter().enumerate() {
        bgra[i * 4] = (p[2] * 255.0).round() as u8;
        bgra[i * 4 + 1] = (p[1] * 255.0).round() as u8;
        bgra[i * 4 + 2] = (p[0] * 255.0).round() as u8;
        bgra[i * 4 + 3] = (p[3] * 255.0).round() as u8;
    }
    Picture {
        width,
        height,
        bgra,
        opaque: c.opaque,
        bubble_text,
        tip: ((-origin.0) as i32, (-origin.1) as i32),
    }
}

/// Premultiplied RGBA pixels with their place in points from the tip.
struct Canvas {
    width: usize,
    height: usize,
    scale: f64,
    /// The top left pixel's corner, in pixels from the tip.
    origin: (f64, f64),
    px: Vec<[f64; 4]>,
    opaque: Vec<bool>,
}

impl Canvas {
    /// The pixels whose centres fall in `b` (points from the tip).
    fn pixels(&self, b: Bounds) -> impl Iterator<Item = (usize, (f64, f64))> + use<> {
        let (w, h, s, o) = (self.width as i64, self.height as i64, self.scale, self.origin);
        let x0 = ((b[0] * s - o.0).floor() as i64).clamp(0, w);
        let x1 = ((b[2] * s - o.0).ceil() as i64).clamp(0, w);
        let y0 = ((b[1] * s - o.1).floor() as i64).clamp(0, h);
        let y1 = ((b[3] * s - o.1).ceil() as i64).clamp(0, h);
        (y0..y1).flat_map(move |y| {
            (x0..x1).map(move |x| {
                let p = ((x as f64 + 0.5 + o.0) / s, (y as f64 + 0.5 + o.1) / s);
                ((y * w + x) as usize, p)
            })
        })
    }

    /// Paint over the pixels in `b`: `f` gives a colour and its alpha.
    fn paint(&mut self, b: Bounds, f: impl Fn((f64, f64)) -> Option<([f64; 3], f64)>) {
        for (i, p) in self.pixels(b) {
            if let Some((colour, alpha)) = f(p) {
                over(&mut self.px[i], colour, alpha);
            }
        }
    }

    /// A rounded box with a hairline edge; its fully opaque inside is marked
    /// for the text.
    fn paint_box(&mut self, b: RoundBox, fill: u32, aa: f64) {
        let edge = 1.0 / self.scale;
        for (i, p) in self.pixels([b.x - 1.0, b.y - 1.0, b.x + b.w + 1.0, b.y + b.h + 1.0]) {
            let d = b.distance(p);
            over(&mut self.px[i], rgb(0xDADBDD), coverage(d, aa));
            let inside = coverage(d + edge, aa);
            over(&mut self.px[i], rgb(fill), inside);
            if inside >= 1.0 {
                self.opaque[i] = true;
            }
        }
    }
}

fn grow(b: Bounds, by: f64) -> Bounds {
    [b[0] - by, b[1] - by, b[2] + by, b[3] + by]
}

/// After GDI drew the text: the boxes' opaque pixels get their alpha back
/// (GDI writes colour only and leaves alpha 0).
pub fn restore_alpha(bgra: &mut [u8], opaque: &[bool]) {
    for (i, o) in opaque.iter().enumerate() {
        if *o {
            bgra[i * 4 + 3] = 255;
        }
    }
}

/// Signed distance in points from the drop's outline (negative inside), in
/// the drop's own box.
pub fn drop_distance(p: (f64, f64)) -> f64 {
    let circle = (p.0 - CENTRE.0).hypot(p.1 - CENTRE.1) - RADIUS;
    // The triangle tip, tangent, tangent: convex, so the largest signed
    // distance to its edge lines (outward normals) is the distance inside
    // and close enough outside.
    let corners = [TIP, TANGENTS[0], TANGENTS[1]];
    let mut tri = f64::MIN;
    for i in 0..3 {
        let (a, b) = (corners[i], corners[(i + 1) % 3]);
        let (ex, ey) = (b.0 - a.0, b.1 - a.1);
        let len = ex.hypot(ey);
        // Outward normal for this (clockwise on screen) winding.
        let (nx, ny) = (ey / len, -ex / len);
        tri = tri.max((p.0 - a.0) * nx + (p.1 - a.1) * ny);
    }
    circle.min(tri)
}

fn coverage(d: f64, aa: f64) -> f64 {
    (0.5 - d / (2.0 * aa)).clamp(0.0, 1.0)
}

fn smooth(x: f64, a: f64, b: f64) -> f64 {
    let t = ((x - a) / (b - a)).clamp(0.0, 1.0);
    t * t * (3.0 - 2.0 * t)
}

fn rgb(c: u32) -> [f64; 3] {
    [
        ((c >> 16) & 0xFF) as f64 / 255.0,
        ((c >> 8) & 0xFF) as f64 / 255.0,
        (c & 0xFF) as f64 / 255.0,
    ]
}

fn mix(a: [f64; 3], b: [f64; 3], t: f64) -> [f64; 3] {
    [
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
    ]
}

/// Paint `colour` at `alpha` over the premultiplied pixel.
fn over(px: &mut [f64; 4], colour: [f64; 3], alpha: f64) {
    if alpha <= 0.0 {
        return;
    }
    for c in 0..3 {
        px[c] = colour[c] * alpha + px[c] * (1.0 - alpha);
    }
    px[3] = alpha + px[3] * (1.0 - alpha);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scene<'a>(symbol: Symbol, pose: &'a Pose, bubble: Option<(i32, i32)>) -> Scene<'a> {
        Scene {
            symbol,
            step: 0,
            pose,
            tip: (500.0, 400.0),
            bubble,
            ripple: None,
        }
    }

    /// The pixel at `p` points from the tip.
    fn at(pic: &Picture, scale: f64, p: (f64, f64)) -> [u8; 4] {
        let x = (pic.tip.0 as f64 + p.0 * scale) as usize;
        let y = (pic.tip.1 as f64 + p.1 * scale) as usize;
        let i = (y * pic.width + x) * 4;
        [pic.bgra[i], pic.bgra[i + 1], pic.bgra[i + 2], pic.bgra[i + 3]]
    }

    #[test]
    fn labels_map_to_looks() {
        assert_eq!(Look::of("Working"), Look::Working);
        assert_eq!(Look::of("Waiting for you"), Look::Waiting);
        assert_eq!(Look::of("something else"), Look::Idle);
        assert_ne!(Symbol::Alert.colours(), Symbol::Bolt.colours());
    }

    #[test]
    fn the_symbol_follows_a_spoken_request() {
        let mut s = Status::new();
        assert_eq!(s.symbol(0.0), Symbol::None);
        s.look(Look::Listening, 1.0);
        assert_eq!(s.symbol(1.0), Symbol::Bars);
        s.hearing(true, 2.0);
        assert_eq!(s.symbol(2.5), Symbol::Hearing);
        s.hearing(false, 3.0);
        assert_eq!(s.symbol(3.1), Symbol::Dots, "it works out what to do");
        // An act takes 5 ms: the bolt is still seen.
        s.look(Look::Working, 4.0);
        assert_eq!(s.symbol(4.0), Symbol::Bolt);
        s.look(Look::Listening, 4.005);
        assert_eq!(s.symbol(4.5), Symbol::Bolt);
        assert_eq!(s.symbol(4.8), Symbol::Bars, "done, not thinking again");
        // Answered without an act; a noise; speech that never ends.
        s.hearing(true, 5.0);
        s.hearing(false, 6.0);
        s.answered();
        assert_eq!(s.symbol(6.1), Symbol::Bars);
        s.hearing(true, 7.0);
        s.hearing(false, 8.0);
        assert_eq!(s.symbol(15.9), Symbol::Dots);
        assert_eq!(s.symbol(16.1), Symbol::Bars);
        s.hearing(true, 20.0);
        assert_eq!(s.symbol(41.0), Symbol::Bars);
        // It waits for the user whatever else goes on.
        s.look(Look::Waiting, 42.0);
        assert_eq!(s.symbol(42.0), Symbol::Alert);
        s.look(Look::Paused, 43.0);
        assert_eq!(s.symbol(43.0), Symbol::Pause);
    }

    #[test]
    fn only_words_that_must_be_read_are_shown() {
        for quiet in [
            "Going into full screen mode...",
            "Got it, clicking right here...",
            "Moving down the page…",
            "Done.",
            "Okay, opening it now.",
            "Understood, let's go on.",
            "",
        ] {
            assert!(!worth_reading(quiet), "{quiet}");
        }
        for shown in [
            "I'm ready, where would you like me to click?",
            "Which one, 4 or 7?",
            "I can't do that here, but I can show you where it is.",
            "I can\u{2019}t find it...",
            "Sorry, that did not work...",
            "It is half past five.",
            "Right, it is 5:30.",
            "The article says that two studies disagree about the dose.",
        ] {
            assert!(worth_reading(shown), "{shown}");
        }
    }

    #[test]
    fn every_symbol_is_its_own_and_stays_in_the_drop() {
        let all = [
            Symbol::Bars,
            Symbol::Hearing,
            Symbol::Dots,
            Symbol::Bolt,
            Symbol::Alert,
            Symbol::Pause,
        ];
        let rest = Pose::rest();
        let plain = picture(&scene(Symbol::None, &rest, None), 1.25);
        let mut seen: Vec<Vec<u8>> = vec![plain.bgra.clone()];
        for symbol in all {
            for step in 0..symbol.steps() {
                for a in 0..72 {
                    let (sin, cos) = (a as f64 * 5.0).to_radians().sin_cos();
                    assert!(
                        symbol.distance(step, (8.0 * cos, 8.0 * sin)) > 0.5,
                        "{symbol:?} {step} leaves the drop"
                    );
                }
                let mut s = scene(symbol, &rest, None);
                s.step = step;
                let p = picture(&s, 1.25);
                assert_eq!(
                    (p.width, p.height),
                    (plain.width, plain.height),
                    "no more room than the drop"
                );
                assert!(!seen.contains(&p.bgra), "{symbol:?} {step} looks like another");
                seen.push(p.bgra);
            }
        }
        assert_eq!(Symbol::Dots.step(0.0), 0);
        assert_eq!(Symbol::Dots.step(0.2), 1);
        assert_eq!(Symbol::Bars.step(9.9), 0, "a still symbol costs no redraw");
    }

    #[test]
    fn the_drop_is_a_circle_with_its_tip_at_three_three() {
        assert!(drop_distance(CENTRE) < -8.9);
        assert!(drop_distance(TIP).abs() < 0.01, "the tip is on the outline");
        assert!(drop_distance((5.0, 5.0)) < 0.0, "just inside the tip");
        assert!(drop_distance((2.0, 2.0)) > 0.0, "past the tip");
        assert!(drop_distance((26.0, 26.0)) > 0.0, "outside the circle");
        assert!(drop_distance((3.0, 20.0)) > 0.0, "beside the point");
    }

    #[test]
    fn flights_bow_up_the_screen_and_land_on_the_target() {
        let f = Flight::plan((100.0, 500.0), (700.0, 500.0), 10.0, 1.0);
        assert!(f.control.1 < 500.0, "the arc bows up");
        let (x, y) = f.point_at(10.0 + f.duration / 2.0);
        assert!((x - 400.0).abs() < 1.0 && y < 500.0);
        assert_eq!(f.point_at(10.0), (100.0, 500.0));
        assert_eq!(f.point_at(99.0), (700.0, 500.0));
        assert!(!f.done(10.1) && f.done(10.0 + f.duration));
        assert_eq!(Flight::plan((0.0, 0.0), (1.0, 0.0), 0.0, 1.0).duration, 0.55);
        assert_eq!(Flight::plan((0.0, 0.0), (5000.0, 0.0), 0.0, 1.0).duration, 1.2);
        let big = Flight::plan((150.0, 750.0), (1050.0, 750.0), 10.0, 1.5);
        assert!((big.duration - f.duration).abs() < 1e-9);
    }

    #[test]
    fn in_flight_the_drop_leans_grows_and_trails_then_rests() {
        let f = Flight::plan((100.0, 500.0), (700.0, 500.0), 0.0, 1.0);
        assert_eq!(f.pose(0.0).trail.len(), 0, "no trail at the start");
        let mid = f.pose(f.duration / 2.0);
        assert!(mid.tilt.abs() > 1.0 && mid.tilt.abs() <= 40.0);
        assert!((mid.size - 1.12).abs() < 0.01);
        assert_eq!(mid.trail.len(), TRAIL_SAMPLES);
        assert!(mid.trail[0].diameter > mid.trail[TRAIL_SAMPLES - 1].diameter);
        assert!(mid.trail[0].alpha > mid.trail[TRAIL_SAMPLES - 1].alpha);
        // The newest dot is behind the drop: to its left, flying right.
        assert!(mid.trail[0].at.0 < f.point_at(f.duration / 2.0).0);
        let end = f.pose(f.duration + 0.1);
        assert!(end.trail.is_empty() && end.tilt.abs() < 1e-9 && (end.size - 1.0).abs() < 1e-9);
    }

    #[test]
    fn after_landing_the_drop_holds_then_goes_back_to_the_cursor() {
        let mut m = Motion::new((0.0, 0.0));
        m.fly_to((500.0, 300.0), 0.0, 1.0);
        let rest = Some((50.0, 50.0));
        let mut t = 0.0;
        while m.flying() {
            t += 1.0 / 60.0;
            m.step(t, 1.0 / 60.0, rest);
        }
        assert_eq!(m.tip, (500.0, 300.0));
        assert!(m.pose(t).at_rest());
        m.step(t + 1.0, 1.0 / 60.0, rest);
        assert_eq!(m.tip, (500.0, 300.0), "holds on the spot");
        let mut now = t + HOLD_S + 0.01;
        for _ in 0..400 {
            now += 1.0 / 60.0;
            if !m.step(now, 1.0 / 60.0, rest) {
                break;
            }
        }
        assert_eq!(m.tip, (50.0, 50.0));
        m.fly_to((10.0, 10.0), now, 1.0);
        let mut later = now;
        while m.flying() {
            later += 0.05;
            m.step(later, 0.05, None);
        }
        assert!(!m.step(later + HOLD_S + 1.0, 0.05, None));
        assert_eq!(m.tip, (10.0, 10.0));
    }

    #[test]
    fn at_rest_the_picture_has_the_drop_and_the_bubble() {
        let rest = Pose::rest();
        let p = picture(&scene(Symbol::None, &rest, None), 1.5);
        assert_eq!(p.bgra.len(), p.width * p.height * 4);
        let centre = at(&p, 1.5, (13.0, 13.0));
        assert_eq!(centre[3], 255);
        assert!(centre[2] > 200 && centre[0] < 100, "orange: red high, blue low");
        assert_eq!(at(&p, 1.5, (-3.0, 24.0))[3], 0, "beside the drop's point: nothing");
        assert!(p.bubble_text.is_none() && p.opaque.iter().all(|o| !o));
        assert!(
            at(&picture(&scene(Symbol::Bars, &rest, None), 1.5), 1.5, (13.0, 13.0))[0] > 240,
            "white bars"
        );
        // With a bubble: it sits beside the drop and the picture grows.
        let with = picture(&scene(Symbol::Bars, &rest, Some((200, 40))), 1.5);
        let [bl, bt, br, bb] = with.bubble_text.unwrap();
        assert!(bl > with.tip.0 + 37 && br - bl == 200 && bb - bt == 40);
        assert!(with.width > p.width && bb <= with.height as i32);
        assert!(with.opaque[((bt + bb) / 2) as usize * with.width + (bl + 5) as usize]);
    }

    #[test]
    fn in_flight_the_picture_leans_trails_and_drops_the_boxes() {
        let f = Flight::plan((100.0, 400.0), (900.0, 400.0), 0.0, 1.0);
        let t = f.duration / 2.0;
        let pose = f.pose(t);
        let tip = f.point_at(t);
        let s = Scene {
            symbol: Symbol::Bolt,
            step: 0,
            pose: &pose,
            tip,
            bubble: Some((100, 20)),
            ripple: None,
        };
        let p = picture(&s, 1.0);
        assert!(p.bubble_text.is_none(), "no bubble in flight");
        // The tip is on the drop's outline whatever the lean.
        assert!(at(&p, 1.0, (1.5, 1.5))[3] > 0 || at(&p, 1.0, (0.5, 0.5))[3] > 0);
        // The newest trail dot is painted, behind the drop.
        let dot = pose.trail[0];
        let rel = (dot.at.0 - tip.0, dot.at.1 - tip.1);
        assert!(at(&p, 1.0, rel)[3] > 0, "a trail dot at {rel:?}");
    }

    #[test]
    fn gdi_text_gets_its_alpha_back_only_in_the_boxes() {
        let rest = Pose::rest();
        let p = picture(&scene(Symbol::Bars, &rest, Some((80, 18))), 1.0);
        let mut px = p.bgra.clone();
        for i in 0..p.opaque.len() {
            px[i * 4 + 3] = 0;
        }
        restore_alpha(&mut px, &p.opaque);
        for (i, o) in p.opaque.iter().enumerate() {
            assert_eq!(px[i * 4 + 3] == 255, *o);
        }
    }

    #[test]
    fn a_click_flight_ripples_when_it_lands_and_a_point_holds_longer() {
        let mut m = Motion::new((0.0, 0.0));
        m.fly((300.0, 0.0), 0.0, 1.0, POINT_HOLD_S, false);
        let mut t = 0.0;
        while m.flying() {
            t += 0.02;
            m.step(t, 0.02, Some((0.0, 0.0)));
        }
        assert!(m.ripple(t).is_none(), "a point does not ripple");
        m.step(t + 5.0, 0.02, Some((0.0, 0.0)));
        assert_eq!(m.tip, (300.0, 0.0), "a point holds 6 s");
        m.fly((600.0, 0.0), t + 6.5, 1.0, HOLD_S, true);
        assert!(m.ripple(t + 6.6).is_none(), "no ripple before landing");
        let mut t = t + 6.5;
        while m.flying() {
            t += 0.02;
            m.step(t, 0.02, None);
        }
        assert_eq!(m.ripple(t), Some(0.0));
        assert!(m.ripple(t + 0.59).is_some() && m.ripple(t + 0.61).is_none());
        // The ring is drawn around the tip, under the drop.
        let rest = Pose::rest();
        let mut s = scene(Symbol::None, &rest, None);
        s.ripple = Some(0.5);
        let p = picture(&s, 1.0);
        let ring_r = 13.0 * (0.4 + 1.2 * 0.5);
        assert!(at(&p, 1.0, (-ring_r, 0.0))[3] > 0, "the ring left of the tip");
        assert_eq!(at(&p, 1.0, (-ring_r / 2.0, 0.0))[3], 0, "inside the ring: clear");
    }

    #[test]
    fn bubbles_say_enough_then_go() {
        assert!(Bubble::new("   ", 0.0).is_none());
        let b = Bubble::new("  Opening   your  notes ", 10.0).unwrap();
        assert_eq!(b.text, "Opening your notes");
        assert!(!b.expired(13.0) && b.expired(15.0));
        let long = Bubble::new(&"word ".repeat(100), 0.0).unwrap();
        assert_eq!(long.text.chars().count(), BUBBLE_MAX_CHARS);
        assert!(long.text.ends_with('…'));
        assert!(!long.expired(5.0) && long.expired(9.0));
    }
}

#[cfg(test)]
mod look_at {
    use super::*;

    /// Writes the pictures as raw BGRA with their sizes, to look at by eye
    /// (assets/pointer-symbols.png is made of them, at GLIDER_POINTER_SCALE=4):
    /// `cargo test -p glider-windows --lib look_at -- --ignored`.
    #[test]
    #[ignore]
    fn write_pictures() {
        let dir = std::env::var("GLIDER_POINTER_DUMP").unwrap_or_else(|_| "pointer-pictures".into());
        std::fs::create_dir_all(&dir).unwrap();
        let rest = Pose::rest();
        let f = Flight::plan((100.0, 600.0), (900.0, 300.0), 0.0, 1.5);
        let t = f.duration * 0.45;
        let flying = f.pose(t);
        let scale: f64 = std::env::var("GLIDER_POINTER_SCALE").map_or(1.5, |s| s.parse().unwrap());
        let still = |symbol, step, bubble| Scene {
            symbol,
            step,
            pose: &rest,
            tip: (0.0, 0.0),
            bubble,
            ripple: None,
        };
        let shots = [
            ("1-bars", still(Symbol::Bars, 0, None)),
            ("2-hearing", still(Symbol::Hearing, 0, None)),
            ("2-hearing-b", still(Symbol::Hearing, 2, None)),
            ("3-dots", still(Symbol::Dots, 0, None)),
            ("4-bolt", still(Symbol::Bolt, 0, None)),
            ("5-alert", still(Symbol::Alert, 0, None)),
            ("6-pause", still(Symbol::Pause, 0, None)),
            (
                "7-bubble",
                still(Symbol::Bars, 0, Some(((116.0 * scale) as i32, (18.0 * scale) as i32))),
            ),
            (
                "9-clicked",
                Scene {
                    ripple: Some(0.35),
                    ..still(Symbol::Bolt, 0, None)
                },
            ),
            (
                "8-flying",
                Scene {
                    symbol: Symbol::Bolt,
                    step: 0,
                    pose: &flying,
                    tip: f.point_at(t),
                    bubble: None,
                    ripple: None,
                },
            ),
        ];
        for (name, scene) in shots {
            let p = picture(&scene, scale);
            std::fs::write(format!("{dir}/{name}-{}x{}.bgra", p.width, p.height), &p.bgra).unwrap();
        }
        use glider_client_core::session::{Shape, ShapeKind};
        let shapes = [
            (
                "ink-box",
                ShapeKind::Box {
                    x: 0.0,
                    y: 0.0,
                    w: 240.0,
                    h: 90.0,
                },
                1.0,
            ),
            (
                "ink-circle",
                ShapeKind::Ellipse {
                    x: 0.0,
                    y: 0.0,
                    w: 120.0,
                    h: 120.0,
                },
                1.0,
            ),
            (
                "ink-arrow",
                ShapeKind::Arrow {
                    x1: 0.0,
                    y1: 200.0,
                    x2: 300.0,
                    y2: 120.0,
                },
                1.0,
            ),
            (
                "ink-half",
                ShapeKind::Ellipse {
                    x: 0.0,
                    y: 0.0,
                    w: 120.0,
                    h: 120.0,
                },
                0.6,
            ),
        ];
        for (name, kind, k) in shapes {
            let ink = crate::ink::Ink::new(
                &Shape {
                    kind,
                    colour: None,
                    life: None,
                },
                0.0,
            );
            let p = crate::ink::picture(&ink, k, 1.5);
            std::fs::write(format!("{dir}/{name}-{}x{}.bgra", p.width, p.height), &p.bgra).unwrap();
        }
    }
}
