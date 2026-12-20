//! The shapes Freefall draws on screen (Guide's `circle`, `arrow` and
//! `highlight` lines, the brain's `ink.draw` flashes), as the macOS client
//! draws them (DrawLayer.swift, DrawGeometry.swift): a soft glow, a dark
//! halo for light backgrounds, then the ink, drawn in like a pen over 0.45 s,
//! held, then faded out. Platform-free and unit tested; `win::ink` shows each
//! shape in its own click-through window that screen capture leaves out.

use freefall_client_core::session::{Shape, ShapeKind};

/// Freefall's orange (the macOS palette's canopy).
pub const CANOPY: u32 = 0xFF6233;
/// How long a shape stays drawn before it fades (macOS DrawLimits.life).
pub const LIFE_S: f64 = 6.0;
const DRAW_S: f64 = 0.45;
const FADE_IN_S: f64 = 0.15;
const FADE_OUT_S: f64 = 0.8;
/// A flash from the brain (`ink.draw` with a time to live) fades this fast.
const FLASH_FADE_S: f64 = 0.3;

/// One shape's life on screen.
#[derive(Debug, Clone, PartialEq)]
pub struct Ink {
    pub kind: ShapeKind,
    pub colour: u32,
    pub start: f64,
    draw_time: f64,
    /// When it starts to fade.
    until: f64,
    fade: f64,
}

impl Ink {
    pub fn new(shape: &Shape, now: f64) -> Ink {
        // A flash (a time to live) shows at once and goes quickly.
        let (draw_time, until, fade) = match shape.life {
            Some(life) => (0.0, now + life.max(0.1), FLASH_FADE_S),
            None => (DRAW_S, now + DRAW_S + LIFE_S, FADE_OUT_S),
        };
        Ink {
            kind: shape.kind.clone(),
            colour: shape.colour.unwrap_or(CANOPY),
            start: now,
            draw_time,
            until,
            fade,
        }
    }

    /// 0..1: fades in, holds, fades out.
    pub fn opacity(&self, t: f64) -> f64 {
        let fade_in = if self.draw_time > 0.0 {
            ((t - self.start) / FADE_IN_S).clamp(0.0, 1.0)
        } else {
            1.0
        };
        fade_in * ((self.until + self.fade - t) / self.fade).clamp(0.0, 1.0)
    }

    /// 0..1 of the stroke drawn so far (ease-out).
    pub fn progress(&self, t: f64) -> f64 {
        if self.draw_time <= 0.0 {
            return 1.0;
        }
        let u = ((t - self.start) / self.draw_time).clamp(0.0, 1.0);
        1.0 - (1.0 - u).powi(3)
    }

    pub fn gone(&self, t: f64) -> bool {
        t > self.until + self.fade
    }

    /// Where the shape is, for the monitor its scale comes from.
    pub fn centre(&self) -> (f64, f64) {
        match self.kind {
            ShapeKind::Ellipse { x, y, w, h } | ShapeKind::Box { x, y, w, h } => (x + w / 2.0, y + h / 2.0),
            ShapeKind::Arrow { x2, y2, .. } => (x2, y2),
        }
    }
}

/// A shape's picture: premultiplied BGRA rows, top-down, placed with its top
/// left corner at `origin` (screen pixels).
pub struct InkPicture {
    pub width: usize,
    pub height: usize,
    pub bgra: Vec<u8>,
    pub origin: (i32, i32),
}

/// The ink's width in points (macOS: 3, arrows 3.5).
fn line_width(kind: &ShapeKind) -> f64 {
    match kind {
        ShapeKind::Arrow { .. } => 3.5,
        _ => 3.0,
    }
}

/// The curved arrow's control point (DrawGeometry.arrowControl): it bows up
/// the screen, at most 80 points.
fn arrow_control(a: (f64, f64), b: (f64, f64), scale: f64) -> Option<(f64, f64)> {
    let (dx, dy) = (b.0 - a.0, b.1 - a.1);
    let d = dx.hypot(dy);
    if d <= scale {
        return None;
    }
    let mut n = (-dy / d, dx / d);
    if n.1 > 0.0 || (n.1 == 0.0 && n.0 > 0.0) {
        n = (-n.0, -n.1);
    }
    let bend = (d * 0.2).min(80.0 * scale);
    Some(((a.0 + b.0) / 2.0 + n.0 * bend, (a.1 + b.1) / 2.0 + n.1 * bend))
}

/// The shape's outline as points along it, in screen pixels, in the order a
/// hand draws it (an ellipse from the top, clockwise).
pub fn path(kind: &ShapeKind, scale: f64) -> Vec<(f64, f64)> {
    match *kind {
        ShapeKind::Ellipse { x, y, w, h } => {
            let (cx, cy, rx, ry) = (x + w / 2.0, y + h / 2.0, w / 2.0, h / 2.0);
            let n = 96;
            (0..=n)
                .map(|i| {
                    let a = i as f64 / n as f64 * std::f64::consts::TAU;
                    (cx + rx * a.sin(), cy - ry * a.cos())
                })
                .collect()
        }
        ShapeKind::Box { x, y, w, h } => {
            let r = (8.0 * scale).min(w.min(h) / 3.0).max(0.0);
            let mut pts = Vec::new();
            // From the top left, clockwise: each corner's arc, then the
            // straight side to the next.
            let corners = [
                (x + w - r, y + r, -90.0f64),
                (x + w - r, y + h - r, 0.0),
                (x + r, y + h - r, 90.0),
                (x + r, y + r, 180.0),
            ];
            pts.push((x + r, y));
            for (cx, cy, from) in corners {
                for i in 0..=8 {
                    let a = (from + 90.0 * i as f64 / 8.0).to_radians();
                    pts.push((cx + r * a.cos(), cy + r * a.sin()));
                }
            }
            pts.push((x + r, y));
            pts
        }
        ShapeKind::Arrow { x1, y1, x2, y2 } => {
            let (a, b) = ((x1, y1), (x2, y2));
            let Some(c) = arrow_control(a, b, scale) else {
                return vec![a, b];
            };
            let n = 48;
            (0..=n)
                .map(|i| {
                    let t = i as f64 / n as f64;
                    let (p, q, s) = ((1.0 - t) * (1.0 - t), 2.0 * (1.0 - t) * t, t * t);
                    (p * a.0 + q * c.0 + s * b.0, p * a.1 + q * c.1 + s * b.1)
                })
                .collect()
        }
    }
}

/// The first `k` (0..1) of the path by length.
fn trimmed(points: &[(f64, f64)], k: f64) -> Vec<(f64, f64)> {
    if k >= 1.0 || points.len() < 2 {
        return points.to_vec();
    }
    let lens: Vec<f64> = points
        .windows(2)
        .map(|s| (s[1].0 - s[0].0).hypot(s[1].1 - s[0].1))
        .collect();
    let mut left = lens.iter().sum::<f64>() * k.max(0.0);
    let mut out = vec![points[0]];
    for (i, len) in lens.iter().enumerate() {
        if left >= *len {
            out.push(points[i + 1]);
            left -= len;
            continue;
        }
        if *len > 0.0 {
            let f = left / len;
            let (a, b) = (points[i], points[i + 1]);
            out.push((a.0 + (b.0 - a.0) * f, a.1 + (b.1 - a.1) * f));
        }
        break;
    }
    out
}

/// The arrow head's three corners (DrawGeometry.headCorners): a triangle at
/// the tip, turned along the curve's end.
fn head(kind: &ShapeKind, scale: f64) -> Option<[(f64, f64); 3]> {
    let ShapeKind::Arrow { x1, y1, x2, y2 } = *kind else {
        return None;
    };
    let from = arrow_control((x1, y1), (x2, y2), scale).unwrap_or((x1, y1));
    let angle = (y2 - from.1).atan2(x2 - from.0);
    let size = (11.0 + line_width(kind) * 1.6) * scale;
    let spread = std::f64::consts::PI / 7.0;
    Some([
        (x2, y2),
        (x2 - (angle - spread).cos() * size, y2 - (angle - spread).sin() * size),
        (x2 - (angle + spread).cos() * size, y2 - (angle + spread).sin() * size),
    ])
}

fn segment_distance(p: (f64, f64), a: (f64, f64), b: (f64, f64)) -> f64 {
    let (ex, ey) = (b.0 - a.0, b.1 - a.1);
    let len2 = ex * ex + ey * ey;
    let t = if len2 > 0.0 {
        (((p.0 - a.0) * ex + (p.1 - a.1) * ey) / len2).clamp(0.0, 1.0)
    } else {
        0.0
    };
    (p.0 - a.0 - ex * t).hypot(p.1 - a.1 - ey * t)
}

/// Signed distance from a convex polygon (negative inside).
fn polygon_distance(p: (f64, f64), corners: &[(f64, f64)]) -> f64 {
    let n = corners.len();
    let edge = (0..n)
        .map(|i| segment_distance(p, corners[i], corners[(i + 1) % n]))
        .fold(f64::MAX, f64::min);
    let mut sign = 0.0;
    let mut inside = true;
    for i in 0..n {
        let (a, b) = (corners[i], corners[(i + 1) % n]);
        let cross = (b.0 - a.0) * (p.1 - a.1) - (b.1 - a.1) * (p.0 - a.0);
        if sign == 0.0 {
            sign = cross.signum();
        } else if cross.signum() != sign && cross != 0.0 {
            inside = false;
        }
    }
    if inside { -edge } else { edge }
}

/// Signed distance from a rounded box (negative inside).
fn box_distance(p: (f64, f64), x: f64, y: f64, w: f64, h: f64, r: f64) -> f64 {
    let (cx, cy) = (x + w / 2.0, y + h / 2.0);
    let qx = (p.0 - cx).abs() - (w / 2.0 - r);
    let qy = (p.1 - cy).abs() - (h / 2.0 - r);
    qx.max(0.0).hypot(qy.max(0.0)) + qx.max(qy).min(0.0) - r
}

/// The picture of `ink` at progress `k`, `scale` pixels per point. Opacity
/// is the window's (its constant alpha), not the picture's.
pub fn picture(ink: &Ink, k: f64, scale: f64) -> InkPicture {
    let w = line_width(&ink.kind) * scale;
    let glow_r = w / 2.0 + 7.0 * scale;
    let full = path(&ink.kind, scale);
    let head = head(&ink.kind, scale);
    // Bounds: the whole outline (so the window keeps its place as the ink
    // is drawn in), the head, and room for the glow.
    let mut b = [f64::MAX, f64::MAX, f64::MIN, f64::MIN];
    for p in full.iter().chain(head.iter().flatten()) {
        b = [b[0].min(p.0), b[1].min(p.1), b[2].max(p.0), b[3].max(p.1)];
    }
    let pad = glow_r + 2.0;
    let origin = ((b[0] - pad).floor(), (b[1] - pad).floor());
    let width = ((b[2] + pad).ceil() - origin.0).max(1.0) as usize;
    let height = ((b[3] + pad).ceil() - origin.1).max(1.0) as usize;

    // Each pixel's distance from the drawn part of the outline, measured
    // only near each piece of it.
    let mut dist = vec![f64::MAX; width * height];
    // An arrow's shaft stops inside its head, so no round end shows past
    // the head's point.
    let shaft = match head {
        Some(h) => {
            let len: f64 = full.windows(2).map(|s| (s[1].0 - s[0].0).hypot(s[1].1 - s[0].1)).sum();
            let back = (h[0].0 - h[1].0).hypot(h[0].1 - h[1].1) * 0.5;
            ((len - back) / len.max(1e-9)).clamp(0.0, 1.0)
        }
        None => 1.0,
    };
    let drawn = trimmed(&full, k * shaft);
    for s in drawn.windows(2) {
        let (a, c) = (s[0], s[1]);
        let x0 = ((a.0.min(c.0) - pad - origin.0).floor().max(0.0)) as usize;
        let x1 = (((a.0.max(c.0) + pad - origin.0).ceil()) as usize).min(width);
        let y0 = ((a.1.min(c.1) - pad - origin.1).floor().max(0.0)) as usize;
        let y1 = (((a.1.max(c.1) + pad - origin.1).ceil()) as usize).min(height);
        for y in y0..y1 {
            for x in x0..x1 {
                let p = (origin.0 + x as f64 + 0.5, origin.1 + y as f64 + 0.5);
                let d = segment_distance(p, a, c);
                let i = y * width + x;
                if d < dist[i] {
                    dist[i] = d;
                }
            }
        }
    }
    let colour = rgb(ink.colour);
    let head_alpha = ((k - 0.8) / 0.2).clamp(0.0, 1.0);
    let fill = match ink.kind {
        ShapeKind::Box { x, y, w: bw, h: bh } if k >= 1.0 => Some((x, y, bw, bh, (8.0 * scale).min(bw.min(bh) / 3.0))),
        _ => None,
    };
    let mut bgra = vec![0u8; width * height * 4];
    for y in 0..height {
        for x in 0..width {
            let i = y * width + x;
            let p = (origin.0 + x as f64 + 0.5, origin.1 + y as f64 + 0.5);
            let mut px = [0.0f64; 4];
            if let Some((fx, fy, fw, fh, r)) = fill {
                let a = coverage(box_distance(p, fx, fy, fw, fh, r));
                over(&mut px, colour, 0.08 * a);
            }
            let d = dist[i];
            if d < glow_r {
                // A soft glow, a dark halo, then the ink, as on macOS.
                over(&mut px, colour, 0.4 * (1.0 - smooth(d, w / 2.0 - scale, glow_r)));
                over(&mut px, [0.0; 3], 0.28 * coverage(d - (w + 2.5 * scale) / 2.0));
                over(&mut px, colour, coverage(d - w / 2.0));
            }
            if let Some(h) = head.filter(|_| head_alpha > 0.0) {
                let hd = polygon_distance(p, &h);
                over(&mut px, [0.0; 3], head_alpha * 0.28 * coverage(hd - 1.25 * scale));
                over(&mut px, colour, head_alpha * coverage(hd));
            }
            bgra[i * 4] = (px[2] * 255.0).round() as u8;
            bgra[i * 4 + 1] = (px[1] * 255.0).round() as u8;
            bgra[i * 4 + 2] = (px[0] * 255.0).round() as u8;
            bgra[i * 4 + 3] = (px[3] * 255.0).round() as u8;
        }
    }
    InkPicture {
        width,
        height,
        bgra,
        origin: (origin.0 as i32, origin.1 as i32),
    }
}

/// Anti-aliased coverage of a signed distance in pixels (negative inside).
fn coverage(d: f64) -> f64 {
    (0.5 - d).clamp(0.0, 1.0)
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

    fn shape(kind: ShapeKind) -> Shape {
        Shape {
            kind,
            colour: None,
            life: None,
        }
    }

    fn at(p: &InkPicture, x: f64, y: f64) -> [u8; 4] {
        let (px, py) = ((x as i32 - p.origin.0) as usize, (y as i32 - p.origin.1) as usize);
        let i = (py * p.width + px) * 4;
        [p.bgra[i], p.bgra[i + 1], p.bgra[i + 2], p.bgra[i + 3]]
    }

    #[test]
    fn a_shape_draws_in_holds_then_fades() {
        let ink = Ink::new(
            &shape(ShapeKind::Box {
                x: 0.0,
                y: 0.0,
                w: 10.0,
                h: 10.0,
            }),
            10.0,
        );
        assert_eq!(ink.opacity(10.0), 0.0);
        assert_eq!(ink.opacity(10.2), 1.0);
        assert!(ink.progress(10.1) > 0.0 && ink.progress(10.1) < 1.0);
        assert_eq!(ink.progress(10.5), 1.0);
        assert_eq!(ink.opacity(16.4), 1.0, "held for 6 s after it is drawn");
        assert!(ink.opacity(17.0) > 0.0 && ink.opacity(17.0) < 1.0);
        assert!(!ink.gone(17.2) && ink.gone(17.3));
        assert_eq!(ink.colour, CANOPY);
        // A brain flash: at once, its own colour, gone after its time.
        let flash = Ink::new(
            &Shape {
                kind: ShapeKind::Box {
                    x: 0.0,
                    y: 0.0,
                    w: 10.0,
                    h: 10.0,
                },
                colour: Some(0x4285FF),
                life: Some(1.2),
            },
            0.0,
        );
        assert_eq!((flash.opacity(0.0), flash.progress(0.0)), (1.0, 1.0));
        assert!(flash.gone(1.6) && !flash.gone(1.4));
    }

    #[test]
    fn an_ellipse_starts_at_the_top_and_goes_clockwise() {
        let p = path(
            &ShapeKind::Ellipse {
                x: 0.0,
                y: 0.0,
                w: 100.0,
                h: 50.0,
            },
            1.0,
        );
        assert!((p[0].0 - 50.0).abs() < 1e-9 && p[0].1.abs() < 1e-9);
        assert!(p[1].0 > 50.0, "clockwise on screen: right first");
        assert!((p[p.len() - 1].0 - p[0].0).abs() < 1e-9);
        let half = trimmed(&p, 0.5);
        let last = half[half.len() - 1];
        assert!(
            (last.0 - 50.0).abs() < 1.0 && (last.1 - 50.0).abs() < 1.0,
            "half way: the bottom"
        );
    }

    #[test]
    fn arrows_bow_up_and_end_in_a_head() {
        let kind = ShapeKind::Arrow {
            x1: 100.0,
            y1: 300.0,
            x2: 500.0,
            y2: 300.0,
        };
        let p = path(&kind, 1.0);
        assert!(p[p.len() / 2].1 < 300.0, "the curve bows up the screen");
        let h = head(&kind, 1.0).unwrap();
        assert_eq!(h[0], (500.0, 300.0));
        assert!(h[1].0 < 500.0 && h[2].0 < 500.0, "the head points along the end");
        assert!(polygon_distance((490.0, 300.0), &h) < 0.0);
        assert!(polygon_distance((510.0, 300.0), &h) > 0.0);
    }

    #[test]
    fn the_picture_has_ink_on_the_outline_and_little_inside() {
        let ink = Ink::new(
            &shape(ShapeKind::Box {
                x: 100.0,
                y: 100.0,
                w: 200.0,
                h: 100.0,
            }),
            0.0,
        );
        let p = picture(&ink, 1.0, 1.5);
        assert!(p.origin.0 < 100 && p.origin.1 < 100);
        assert!(p.origin.0 + p.width as i32 > 300 && p.origin.1 + p.height as i32 > 200);
        let edge = at(&p, 200.0, 100.0);
        assert_eq!(edge[3], 255, "the ink is opaque");
        assert!(edge[2] > 200 && edge[0] < 100, "orange");
        let inside = at(&p, 200.0, 150.0);
        assert!(inside[3] > 0 && inside[3] < 40, "a faint fill: {inside:?}");
        assert_eq!(
            at(&p, p.origin.0 as f64, p.origin.1 as f64)[3],
            0,
            "the corner is clear"
        );
        // Half drawn: the outline's start has ink, its end does not yet, and
        // there is no fill until it is done.
        let half = picture(&ink, 0.5, 1.5);
        assert_eq!(
            (half.width, half.height),
            (p.width, p.height),
            "the window keeps its size"
        );
        assert_eq!(at(&half, 200.0, 100.0)[3], 255);
        assert_eq!(at(&half, 100.0, 160.0)[3], 0, "the left side comes last");
        assert_eq!(at(&half, 200.0, 150.0)[3], 0);
    }

    #[test]
    fn an_arrow_picture_shows_its_head_only_at_the_end_of_drawing() {
        let ink = Ink::new(
            &shape(ShapeKind::Arrow {
                x1: 100.0,
                y1: 300.0,
                x2: 500.0,
                y2: 300.0,
            }),
            0.0,
        );
        let done = picture(&ink, 1.0, 1.0);
        let h = head(&ink.kind, 1.0).unwrap();
        let inside = ((h[0].0 + h[1].0 + h[2].0) / 3.0, (h[0].1 + h[1].1 + h[2].1) / 3.0);
        assert_eq!(at(&done, inside.0, inside.1)[3], 255);
        let past = at(&done, 504.0, 300.0);
        assert!(past[3] < 200, "nothing solid past the head's point: {past:?}");
        let early = picture(&ink, 0.5, 1.0);
        assert!(at(&early, inside.0, inside.1)[3] < 255);
    }
}
