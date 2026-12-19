//! Freefall's own on-screen pointer, the Windows port of the macOS
//! companion ("the Drop", app/Sources/FreefallClient/UI): an orange drop
//! whose tip is where Freefall acts, with a small label for the brain's
//! state. It flies to each action's spot on an arc that bows up the screen,
//! and between actions it rests beside the user's own cursor.
//!
//! This module is the platform-free part (shape, colours, motion), unit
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

/// The label pill, in points, to the right of the drop.
pub const PILL_X: f64 = 31.0;
pub const PILL_Y: f64 = 5.0;
pub const PILL_H: f64 = 22.0;
/// From the pill's left edge to the start of the text (dot and gaps).
pub const PILL_TEXT_X: f64 = 22.0;
const PILL_RIGHT_PAD: f64 = 10.0;
const DOT: (f64, f64, f64) = (12.0, 11.0, 3.5); // x, y in the pill, radius
/// Room for the soft shadow around the shapes.
const MARGIN: f64 = 3.0;

/// What the drop shows, from the brain's `computer.label.updated` labels.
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

    /// The label's text ("" shows no pill).
    pub fn word(self) -> &'static str {
        match self {
            Look::Idle => "",
            Look::Listening => "Listening",
            Look::Thinking => "Thinking",
            Look::Working => "Working",
            Look::Waiting => "Waiting for you",
            Look::Paused => "Paused",
        }
    }

    /// The drop's gradient, light (top left) to deep (bottom right), as RGB:
    /// the macOS palette's canopy, or hold while it waits for the user.
    pub fn colours(self) -> [u32; 3] {
        match self {
            Look::Waiting | Look::Paused => [0xF6C040, 0xF2A600, 0xD48A00],
            _ => [0xFF8F61, 0xFF6233, 0xE34A1C],
        }
    }

    /// The drop rests beside the user's cursor in these; it stays where it
    /// acted while Freefall works or waits for an answer.
    pub fn follows(self) -> bool {
        !matches!(self, Look::Working | Look::Waiting)
    }
}

// ------------------------------------------------------------------ motion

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

    pub fn point_at(&self, time: f64) -> (f64, f64) {
        let u = ((time - self.start_time) / self.duration).clamp(0.0, 1.0);
        let e = if u < 0.5 {
            4.0 * u * u * u
        } else {
            1.0 - (-2.0 * u + 2.0).powi(3) / 2.0
        };
        let (a, b, c) = ((1.0 - e) * (1.0 - e), 2.0 * (1.0 - e) * e, e * e);
        (
            a * self.start.0 + b * self.control.0 + c * self.end.0,
            a * self.start.1 + b * self.control.1 + c * self.end.1,
        )
    }

    pub fn done(&self, time: f64) -> bool {
        time >= self.start_time + self.duration
    }
}

/// Where the drop's tip is, in screen pixels, and where it is going.
#[derive(Debug, Clone, PartialEq)]
pub struct Motion {
    pub tip: (f64, f64),
    velocity: (f64, f64),
    flight: Option<Flight>,
    hold_until: f64,
}

impl Motion {
    pub fn new(tip: (f64, f64)) -> Self {
        Motion {
            tip,
            velocity: (0.0, 0.0),
            flight: None,
            hold_until: f64::NEG_INFINITY,
        }
    }

    /// Fly to where an action lands. A new action mid-flight starts from
    /// where the drop is now.
    pub fn fly_to(&mut self, target: (f64, f64), now: f64, scale: f64) {
        self.flight = Some(Flight::plan(self.tip, target, now, scale));
        self.velocity = (0.0, 0.0);
    }

    /// Advance to `now` (`dt` seconds since the last step). `rest`: where the
    /// drop rests beside the user's cursor, or None to stay put. Returns
    /// whether it still moves (the window keeps its timer only then).
    pub fn step(&mut self, now: f64, dt: f64, rest: Option<(f64, f64)>) -> bool {
        if let Some(f) = self.flight {
            self.tip = f.point_at(now);
            if f.done(now) {
                self.tip = f.end;
                self.flight = None;
                self.hold_until = now + HOLD_S;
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
}

/// The rest spot for the user's cursor at `cursor`, `scale` pixels per point.
pub fn rest_for(cursor: (f64, f64), scale: f64) -> (f64, f64) {
    (cursor.0 + REST_OFFSET.0 * scale, cursor.1 + REST_OFFSET.1 * scale)
}

// ------------------------------------------------------------------ drawing

/// The picture for a layered window: premultiplied BGRA, top-down rows.
/// `opaque` marks the pixels of the pill that are fully opaque: GDI draws
/// the text there and clears their alpha, which `win::pointer` restores.
pub struct Picture {
    pub width: usize,
    pub height: usize,
    pub bgra: Vec<u8>,
    pub opaque: Vec<bool>,
    /// Where the text goes, in pixels: left, top, right, bottom.
    pub text: Option<[i32; 4]>,
    /// The tip, in pixels from the picture's top left.
    pub tip: (i32, i32),
}

/// The picture of the drop for `look`, with its label pill when the look has
/// a word. `text_width`: the word's width in pixels at this scale (GDI
/// measures it). `scale`: pixels per point (dpi / 96).
pub fn picture(look: Look, text_width: i32, scale: f64) -> Picture {
    let px = |pt: f64| (pt * scale).ceil() as usize;
    let pill_w = if look.word().is_empty() {
        0.0
    } else {
        PILL_TEXT_X + text_width as f64 / scale + PILL_RIGHT_PAD
    };
    let width_pt = if pill_w > 0.0 { PILL_X + pill_w } else { BOX } + MARGIN;
    let (width, height) = (px(width_pt), px(BOX + MARGIN + 1.0));
    let mut bgra = vec![0u8; width * height * 4];
    let mut opaque = vec![false; width * height];
    let [hi, mid, deep] = look.colours();
    for y in 0..height {
        for x in 0..width {
            // The pixel's centre, in points.
            let p = ((x as f64 + 0.5) / scale, (y as f64 + 0.5) / scale);
            let aa = 0.5 / scale; // half a pixel, in points
            let mut out = [0.0f64; 4]; // premultiplied r, g, b, a in 0..1
            // Soft shadow under both shapes, 1 pt lower.
            let below = (p.0, p.1 - 1.0);
            let shadow_d = drop_distance(below).min(if pill_w > 0.0 {
                pill_distance(below, pill_w)
            } else {
                f64::MAX
            });
            let shadow = 0.22 * (1.0 - smooth(shadow_d, 0.0, 2.5));
            over(&mut out, [0.0, 0.0, 0.0], shadow);
            if pill_w > 0.0 {
                let d = pill_distance(p, pill_w);
                over(&mut out, rgb(0xDADBDD), coverage(d, aa));
                let inside = coverage(d + 1.0 / scale, aa);
                over(&mut out, rgb(0xFFFFFF), inside);
                let dot = ((p.0 - PILL_X - DOT.0).hypot(p.1 - PILL_Y - DOT.1)) - DOT.2;
                over(&mut out, rgb(mid), coverage(dot, aa));
                if inside >= 1.0 && dot > aa {
                    opaque[y * width + x] = true;
                }
            }
            // The drop: a white rim, then the gradient body.
            let d = drop_distance(p);
            over(&mut out, rgb(0xFFFFFF), coverage(d - 1.5, aa));
            let t = ((p.0 + p.1) / (2.0 * BOX)).clamp(0.0, 1.0);
            let body = if t < 0.5 {
                mix(rgb(hi), rgb(mid), t * 2.0)
            } else {
                mix(rgb(mid), rgb(deep), t * 2.0 - 1.0)
            };
            over(&mut out, body, coverage(d, aa));
            let i = (y * width + x) * 4;
            bgra[i] = (out[2] * 255.0).round() as u8;
            bgra[i + 1] = (out[1] * 255.0).round() as u8;
            bgra[i + 2] = (out[0] * 255.0).round() as u8;
            bgra[i + 3] = (out[3] * 255.0).round() as u8;
        }
    }
    let text = (pill_w > 0.0).then(|| {
        [
            ((PILL_X + PILL_TEXT_X) * scale).round() as i32,
            (PILL_Y * scale).round() as i32,
            ((PILL_X + pill_w - PILL_RIGHT_PAD / 2.0) * scale).round() as i32,
            ((PILL_Y + PILL_H) * scale).round() as i32,
        ]
    });
    Picture {
        width,
        height,
        bgra,
        opaque,
        text,
        tip: ((TIP.0 * scale).round() as i32, (TIP.1 * scale).round() as i32),
    }
}

/// After GDI drew the text: the pill's opaque pixels get their alpha back
/// (GDI writes colour only and leaves alpha 0).
pub fn restore_alpha(bgra: &mut [u8], opaque: &[bool]) {
    for (i, o) in opaque.iter().enumerate() {
        if *o {
            bgra[i * 4 + 3] = 255;
        }
    }
}

/// Signed distance in points from the drop's outline (negative inside).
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

fn pill_distance(p: (f64, f64), w: f64) -> f64 {
    let r = PILL_H / 2.0;
    let (cx, cy) = (PILL_X + w / 2.0, PILL_Y + PILL_H / 2.0);
    let (hx, hy) = (w / 2.0 - r, PILL_H / 2.0 - r);
    let qx = ((p.0 - cx).abs() - hx).max(0.0);
    let qy = ((p.1 - cy).abs() - hy).max(0.0);
    qx.hypot(qy) - r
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

    #[test]
    fn labels_map_to_looks_and_words() {
        assert_eq!(Look::of("Working"), Look::Working);
        assert_eq!(Look::of("Waiting for you").word(), "Waiting for you");
        assert_eq!(Look::of("something else"), Look::Idle);
        assert_eq!(Look::Idle.word(), "");
        assert!(Look::Listening.follows() && !Look::Working.follows() && !Look::Waiting.follows());
        assert_ne!(Look::Waiting.colours(), Look::Working.colours());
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
        // Short flights take at least 0.55 s, long ones at most 1.2 s.
        assert_eq!(Flight::plan((0.0, 0.0), (1.0, 0.0), 0.0, 1.0).duration, 0.55);
        assert_eq!(Flight::plan((0.0, 0.0), (5000.0, 0.0), 0.0, 1.0).duration, 1.2);
        // The same flight in points at 150 %.
        let big = Flight::plan((150.0, 750.0), (1050.0, 750.0), 10.0, 1.5);
        assert!((big.duration - f.duration).abs() < 1e-9);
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
        // Holds on the spot.
        m.step(t + 1.0, 1.0 / 60.0, rest);
        assert_eq!(m.tip, (500.0, 300.0));
        // Then springs back to rest and settles.
        let mut now = t + HOLD_S + 0.01;
        for _ in 0..400 {
            now += 1.0 / 60.0;
            if !m.step(now, 1.0 / 60.0, rest) {
                break;
            }
        }
        assert_eq!(m.tip, (50.0, 50.0));
        // No rest spot (Freefall is working): it stays put.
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
    fn the_picture_has_the_drop_the_pill_and_room_for_the_text() {
        let p = picture(Look::Working, 60, 1.5);
        assert_eq!(p.bgra.len(), p.width * p.height * 4);
        assert_eq!(p.tip, (5, 5));
        // The drop's centre is opaque orange.
        let at = |x: f64, y: f64| {
            let i = (((y * 1.5) as usize) * p.width + (x * 1.5) as usize) * 4;
            [p.bgra[i], p.bgra[i + 1], p.bgra[i + 2], p.bgra[i + 3]]
        };
        let c = at(16.0, 16.0);
        assert_eq!(c[3], 255);
        assert!(c[2] > 200 && c[0] < 100, "orange: red high, blue low");
        // Far corner of the box: nothing.
        assert_eq!(at(0.2, 27.5)[3], 0);
        // The text sits inside the pill, and the pill's middle is opaque.
        let [l, t, r, b] = p.text.unwrap();
        assert!(l > (PILL_X * 1.5) as i32 && r <= p.width as i32 && t >= 0 && b <= p.height as i32);
        assert!(r - l >= 60);
        let mid = ((t + b) / 2) as usize * p.width + (l as usize + 10);
        assert!(p.opaque[mid]);
        // No word, no pill: a smaller picture with no text.
        let idle = picture(Look::Idle, 0, 1.0);
        assert!(idle.text.is_none() && idle.width < p.width);
        assert!(idle.opaque.iter().all(|o| !o));
    }

    #[test]
    fn gdi_text_gets_its_alpha_back_only_inside_the_pill() {
        let p = picture(Look::Listening, 50, 1.0);
        let mut px = p.bgra.clone();
        for i in 0..p.opaque.len() {
            px[i * 4 + 3] = 0; // as GDI leaves it where it drew
        }
        restore_alpha(&mut px, &p.opaque);
        for (i, o) in p.opaque.iter().enumerate() {
            assert_eq!(px[i * 4 + 3] == 255, *o);
        }
    }
}
