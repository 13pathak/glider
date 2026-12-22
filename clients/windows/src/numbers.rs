//! "Show numbers": where each number goes and what it looks like. Pure;
//! `win::numbers` shows all of them in one click-through window that screen
//! capture leaves out. Which control has which number is the brain's to know.

use glider_client_core::session::NumberMark;

/// A number's box on screen: left, top, width, height in pixels.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Badge {
    pub n: u32,
    pub rect: [i32; 4],
}

fn apart(a: [i32; 4], b: [i32; 4]) -> bool {
    a[0] + a[2] <= b[0] || b[0] + b[2] <= a[0] || a[1] + a[3] <= b[1] || b[1] + b[3] <= a[1]
}

/// Put each number by its control: beside its left edge, else on its corner,
/// else at its other end; the first place inside `screen` that covers no
/// other number. `size` is a number's box, its text measured.
pub fn layout(marks: &[NumberMark], size: &dyn Fn(u32) -> (i32, i32), screen: [i32; 4]) -> Vec<Badge> {
    let mut out: Vec<Badge> = Vec::with_capacity(marks.len());
    for m in marks {
        let (w, h) = size(m.n);
        let [x, y, mw, mh] = [m.x, m.y, m.w, m.h].map(|v| v.round() as i32);
        let middle = y + (mh - h) / 2;
        let spots = [
            (x - w - 2, middle),
            (x - w / 3, y - h / 2),
            (x + 1, middle),
            (x + mw - w / 2, y - h / 2),
            (x, y + mh - h / 3),
            (x + mw + 2, middle),
        ];
        let fit = |(l, t): (i32, i32)| {
            [
                l.clamp(screen[0], (screen[0] + screen[2] - w).max(screen[0])),
                t.clamp(screen[1], (screen[1] + screen[3] - h).max(screen[1])),
                w,
                h,
            ]
        };
        let rect = spots
            .iter()
            .map(|&s| fit(s))
            .find(|r| out.iter().all(|b| apart(*r, b.rect)))
            .unwrap_or_else(|| fit(spots[1]));
        out.push(Badge { n: m.n, rect });
    }
    out
}

/// The part of the screen the badges cover (left, top, width, height).
pub fn bounds(badges: &[Badge]) -> Option<[i32; 4]> {
    let l = badges.iter().map(|b| b.rect[0]).min()?;
    let t = badges.iter().map(|b| b.rect[1]).min()?;
    let r = badges.iter().map(|b| b.rect[0] + b.rect[2]).max()?;
    let b = badges.iter().map(|b| b.rect[1] + b.rect[3]).max()?;
    Some([l, t, r - l, b - t])
}

const FILL: [f64; 3] = [51.0, 98.0, 255.0]; // Glider's orange, BGR
const EDGE: [f64; 3] = [255.0, 255.0, 255.0];

/// Paint the badges' boxes (no text) as premultiplied BGRA, top-down.
/// Returns the pixels and which of them are fully opaque: GDI's text clears
/// their alpha.
pub fn paint(badges: &[Badge], area: [i32; 4], scale: f64) -> (Vec<u8>, Vec<bool>) {
    let (w, h) = (area[2] as usize, area[3] as usize);
    let mut px = vec![0u8; w * h * 4];
    let mut opaque = vec![false; w * h];
    for b in badges {
        let [l, t, bw, bh] = b.rect;
        let radius = (4.0 * scale).min(bh as f64 / 2.0);
        for y in t..t + bh {
            for x in l..l + bw {
                let (cx, cy) = (
                    (x - l) as f64 + 0.5 - bw as f64 / 2.0,
                    (y - t) as f64 + 0.5 - bh as f64 / 2.0,
                );
                let (qx, qy) = (cx.abs() - bw as f64 / 2.0 + radius, cy.abs() - bh as f64 / 2.0 + radius);
                let d = qx.max(0.0).hypot(qy.max(0.0)) + qx.max(qy).min(0.0) - radius;
                let cover = (0.5 - d).clamp(0.0, 1.0);
                if cover <= 0.0 {
                    continue;
                }
                let edge = (d + 1.2 * scale + 0.5).clamp(0.0, 1.0);
                let i = (y - area[1]) as usize * w + (x - area[0]) as usize;
                for c in 0..3 {
                    px[i * 4 + c] = ((FILL[c] + (EDGE[c] - FILL[c]) * edge) * cover).round() as u8;
                }
                px[i * 4 + 3] = (255.0 * cover).round() as u8;
                opaque[i] = cover >= 1.0;
            }
        }
    }
    (px, opaque)
}

#[cfg(test)]
mod tests {
    use super::*;

    const SCREEN: [i32; 4] = [0, 0, 1920, 1080];

    fn mark(n: u32, x: f64, y: f64, w: f64, h: f64) -> NumberMark {
        NumberMark { n, x, y, w, h }
    }

    fn size(n: u32) -> (i32, i32) {
        (12 + 8 * n.to_string().len() as i32, 18)
    }

    #[test]
    fn numbers_sit_beside_their_controls_and_never_on_each_other() {
        // A crowded list: short links side by side, rows close together.
        let marks: Vec<NumberMark> = (0..150)
            .map(|i| {
                mark(
                    i + 1,
                    60.0 + (i % 10) as f64 * 90.0,
                    100.0 + (i / 10) as f64 * 40.0,
                    50.0,
                    16.0,
                )
            })
            .collect();
        let out = layout(&marks, &size, SCREEN);
        assert_eq!(out[0].rect, [60 - 20 - 2, 99, 20, 18]);
        for (i, a) in out.iter().enumerate() {
            assert!(out[i + 1..].iter().all(|b| apart(a.rect, b.rect)), "{a:?}");
        }
    }

    #[test]
    fn numbers_stay_on_the_screen() {
        let out = layout(
            &[
                mark(1, -5.0, -5.0, 20.0, 10.0),
                mark(2, 1910.0, 1075.0, 20.0, 10.0),
                mark(104, 0.0, 500.0, 1920.0, 30.0),
            ],
            &size,
            SCREEN,
        );
        for b in &out {
            let [l, t, w, h] = b.rect;
            assert!(l >= 0 && t >= 0 && l + w <= 1920 && t + h <= 1080, "{b:?}");
        }
        assert_eq!(bounds(&[]), None);
    }

    #[test]
    fn a_painted_number_is_solid_inside_and_clear_outside() {
        let b = [
            Badge {
                n: 1,
                rect: [10, 10, 24, 18],
            },
            Badge {
                n: 2,
                rect: [60, 40, 24, 18],
            },
        ];
        let area = bounds(&b).unwrap();
        assert_eq!(area, [10, 10, 74, 48]);
        let (px, opaque) = paint(&b, area, 1.0);
        let at = |x: usize, y: usize| (y * 74 + x) * 4;
        assert_eq!(px[at(12, 9)..at(12, 9) + 4], [51, 98, 255, 255]);
        assert!(opaque[at(12, 9) / 4] && !opaque[0]);
        assert_eq!(px[at(40, 20) + 3], 0);
        assert!(px[at(0, 9)] > 200, "a white edge, seen on any page");
    }
}
