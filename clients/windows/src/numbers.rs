//! "Show numbers" and "show grid": where each number goes and what it looks
//! like. Pure; `win::numbers` shows all of them in one click-through window
//! that screen capture leaves out. What a number stands for is the brain's to
//! know.
//!
//! The numbers that stay on screen all the time (a setting) are in `tags`.

use glider_client_core::session::NumberMark;

/// A number's box on screen: left, top, width, height in pixels.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Badge {
    pub n: u32,
    pub rect: [i32; 4],
}

pub(crate) fn apart(a: [i32; 4], b: [i32; 4]) -> bool {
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

/// A grid on screen.
#[derive(Debug, Clone, PartialEq)]
pub struct Grid {
    /// What it covers (left, top, width, height).
    pub area: [i32; 4],
    /// The part of the screen shown magnified in `area`.
    pub source: Option<[i32; 4]>,
    /// Where its lines are, from `area`'s left and top.
    pub columns: Vec<i32>,
    pub rows: Vec<i32>,
    /// A number in the middle of each square.
    pub badges: Vec<Badge>,
    /// A letter in the middle of each quarter of each square, where "53B"
    /// clicks; `n` is 1 for A to 4 for D.
    pub letters: Vec<Badge>,
}

/// The letter a quarter's badge shows.
pub fn letter(n: u32) -> char {
    char::from(b'A' + (n.clamp(1, 4) - 1) as u8)
}

/// An opened square is magnified this much, and takes at most this part of
/// the monitor.
const MAGNIFY: f64 = 4.0;
const MOST: f64 = 0.8;

/// Lay out the grid of `cells`. `zoom`: the part of the screen they divide,
/// shown magnified over its own place, inside `monitor`. `letter`: the size of
/// a letter's box, when the squares' quarters are lettered.
pub fn grid(
    cells: &[NumberMark],
    zoom: Option<[f64; 4]>,
    letter: Option<(i32, i32)>,
    size: &dyn Fn(u32) -> (i32, i32),
    monitor: [i32; 4],
) -> Option<Grid> {
    let edge = |f: fn(f64, f64) -> f64, v: &dyn Fn(&NumberMark) -> f64| cells.iter().map(v).reduce(f);
    let (l, t) = (edge(f64::min, &|c| c.x)?, edge(f64::min, &|c| c.y)?);
    let (r, b) = (edge(f64::max, &|c| c.x + c.w)?, edge(f64::max, &|c| c.y + c.h)?);
    let whole = zoom.unwrap_or([l, t, r - l, b - t]);
    if whole[2] < 1.0 || whole[3] < 1.0 {
        return None;
    }
    let k = match zoom {
        Some([_, _, w, h]) => MAGNIFY
            .min(monitor[2] as f64 * MOST / w)
            .min(monitor[3] as f64 * MOST / h)
            .max(1.0),
        None => 1.0,
    };
    let (w, h) = ((whole[2] * k).round() as i32, (whole[3] * k).round() as i32);
    let place = |at: f64, len: f64, size: i32, from: i32, most: i32| {
        ((at + len / 2.0 - size as f64 / 2.0).round() as i32).clamp(from, (from + most - size).max(from))
    };
    let area = [
        place(whole[0], whole[2], w, monitor[0], monitor[2]),
        place(whole[1], whole[3], h, monitor[1], monitor[3]),
        w,
        h,
    ];
    let lines = |ends: Vec<f64>, from: f64, most: i32| {
        let mut v: Vec<i32> = ends
            .iter()
            .map(|e| (((e - from) * k).round() as i32).clamp(0, most - 1))
            .collect();
        v.sort_unstable();
        v.dedup_by(|a, b| (*a - *b).abs() <= 2); // one square's end is the next one's start
        v
    };
    let badge = |n: u32, x: f64, y: f64, (bw, bh): (i32, i32)| Badge {
        n,
        rect: [
            area[0] + ((x - whole[0]) * k).round() as i32 - bw / 2,
            area[1] + ((y - whole[1]) * k).round() as i32 - bh / 2,
            bw,
            bh,
        ],
    };
    let badges = cells
        .iter()
        .map(|c| badge(c.n, c.x + c.w / 2.0, c.y + c.h / 2.0, size(c.n)))
        .collect();
    let letters = letter.map_or_else(Vec::new, |size| {
        let quarter = |c: &NumberMark, i: u32| {
            let (right, down) = ((i % 2) as f64, (i / 2) as f64);
            let (x, y) = (c.x + c.w * (0.25 + right / 2.0), c.y + c.h * (0.25 + down / 2.0));
            badge(i + 1, x, y, size)
        };
        cells.iter().flat_map(|c| (0..4).map(move |i| quarter(c, i))).collect()
    });
    Some(Grid {
        area,
        source: zoom.map(|z| z.map(|v| v.round() as i32)),
        columns: lines(cells.iter().flat_map(|c| [c.x, c.x + c.w]).collect(), whole[0], w),
        rows: lines(cells.iter().flat_map(|c| [c.y, c.y + c.h]).collect(), whole[1], h),
        badges,
        letters,
    })
}

/// Lay a colour over a premultiplied BGRA pixel.
pub(crate) fn over(px: &mut [u8], colour: [f64; 3], alpha: f64) {
    for c in 0..3 {
        px[c] = (colour[c] * alpha + px[c] as f64 * (1.0 - alpha)).round() as u8;
    }
    px[3] = (255.0 * alpha + px[3] as f64 * (1.0 - alpha)).round() as u8;
}

/// Paint a grid's lines over `px`: light with a dark side, so they show on
/// any page. A magnified square gets a frame in Glider's colour.
pub fn paint_lines(px: &mut [u8], grid: &Grid, scale: f64) {
    let (w, h) = (grid.area[2], grid.area[3]);
    let mut dot = |x: i32, y: i32, colour: [f64; 3], alpha: f64| {
        if (0..w).contains(&x) && (0..h).contains(&y) {
            let i = (y * w + x) as usize * 4;
            over(&mut px[i..i + 4], colour, alpha);
        }
    };
    let light = scale.round().max(1.0) as i32;
    for (i, colour, alpha) in (0..light)
        .map(|i| (i, EDGE, 0.75))
        .chain((light..2 * light).map(|i| (i, [0.0; 3], 0.4)))
    {
        for &x in &grid.columns {
            (0..h).for_each(|y| dot(x + i, y, colour, alpha));
        }
        for &y in &grid.rows {
            (0..w).for_each(|x| dot(x, y + i, colour, alpha));
        }
    }
    if !grid.letters.is_empty() {
        // Dots between the quarters.
        let step = 6 * light;
        let mut dots = |x: i32, y: i32| {
            for (i, j) in (0..light).flat_map(|i| (0..light).map(move |j| (i, j))) {
                dot(x + i, y + j, EDGE, 0.75);
                dot(x + i + light, y + j, [0.0; 3], 0.4);
            }
        };
        for x in grid.columns.windows(2).map(|c| (c[0] + c[1]) / 2) {
            (0..h).step_by(step as usize).for_each(|y| dots(x, y));
        }
        for y in grid.rows.windows(2).map(|r| (r[0] + r[1]) / 2) {
            (0..w).step_by(step as usize).for_each(|x| dots(x, y));
        }
    }
    if grid.source.is_some() {
        let thick = (3.0 * scale).round() as i32;
        for i in 0..thick {
            (0..w).for_each(|x| [i, h - 1 - i].iter().for_each(|&y| dot(x, y, FILL, 1.0)));
            (0..h).for_each(|y| [i, w - 1 - i].iter().for_each(|&x| dot(x, y, FILL, 1.0)));
        }
    }
}

pub(crate) const FILL: [f64; 3] = [51.0, 98.0, 255.0]; // Glider's orange, BGR
const EDGE: [f64; 3] = [255.0, 255.0, 255.0];
const INK: [f64; 3] = [25.0, 25.0, 25.0];

/// Paint the badges' boxes (no text) over premultiplied BGRA, top-down.
/// Returns which pixels are fully opaque: GDI's text clears their alpha.
pub fn paint_numbers(px: &mut [u8], badges: &[Badge], area: [i32; 4], scale: f64) -> Vec<bool> {
    let mut opaque: Vec<bool> = px.chunks_exact(4).map(|p| p[3] == 255).collect();
    paint_on(px, badges, area, scale, [FILL, EDGE], &mut opaque);
    opaque
}

/// Paint a grid's letters, white, and its numbers over `px`.
pub fn paint_grid(px: &mut [u8], grid: &Grid, scale: f64) -> Vec<bool> {
    let mut opaque = vec![false; px.len() / 4];
    paint_on(px, &grid.letters, grid.area, scale, [EDGE, INK], &mut opaque);
    paint_numbers(px, &grid.badges, grid.area, scale)
}

/// Paint boxes in these colours: inside and edge. Notes the pixels they cover
/// fully.
pub(crate) fn paint_on(
    px: &mut [u8],
    badges: &[Badge],
    area: [i32; 4],
    scale: f64,
    [fill, rim]: [[f64; 3]; 2],
    opaque: &mut [bool],
) {
    let (w, h) = (area[2], area[3]);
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
                let (px_x, px_y) = (x - area[0], y - area[1]);
                if cover <= 0.0 || !(0..w).contains(&px_x) || !(0..h).contains(&px_y) {
                    continue;
                }
                let edge = (d + 1.2 * scale + 0.5).clamp(0.0, 1.0);
                let i = (px_y * w + px_x) as usize;
                let colour = [0, 1, 2].map(|c| fill[c] + (rim[c] - fill[c]) * edge);
                over(&mut px[i * 4..i * 4 + 4], colour, cover);
                opaque[i] |= cover >= 1.0;
            }
        }
    }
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

    fn squares(region: [f64; 4], cols: u32, rows: u32) -> Vec<NumberMark> {
        let (w, h) = (region[2] / cols as f64, region[3] / rows as f64);
        (0..cols * rows)
            .map(|i| {
                let (c, r) = ((i % cols) as f64, (i / cols) as f64);
                mark(i + 1, region[0] + c * w, region[1] + r * h, w, h)
            })
            .collect()
    }

    #[test]
    fn a_grid_covers_the_screen_with_a_number_in_each_square() {
        let g = grid(&squares([0.0, 0.0, 1920.0, 1080.0], 12, 7), None, None, &size, SCREEN).unwrap();
        assert_eq!((g.area, g.source), (SCREEN, None));
        assert_eq!((g.columns.len(), g.rows.len()), (13, 8));
        assert_eq!((g.columns[1], g.rows[1]), (160, 154));
        let [l, t, w, h] = g.badges[0].rect;
        assert_eq!((l + w / 2, t + h / 2), (80, 77));
        assert!(g.letters.is_empty());
        assert_eq!(grid(&[], None, None, &size, SCREEN), None);
    }

    #[test]
    fn each_quarter_of_a_square_has_its_letter_in_the_middle() {
        for (w, h) in [(1920, 1080), (1366, 768)] {
            let cells = squares([0.0, 0.0, w as f64, h as f64], 12, 7);
            let g = grid(&cells, None, Some((16, 16)), &size, [0, 0, w, h]).unwrap();
            assert_eq!(g.letters.len(), 4 * 84);
            assert_eq!(g.letters[..4].iter().map(|b| letter(b.n)).collect::<String>(), "ABCD");
            let mid = |b: &Badge| (b.rect[0] + 8, b.rect[1] + 8);
            let (a, b, c) = (mid(&g.letters[0]), mid(&g.letters[1]), mid(&g.letters[2]));
            assert!((a.0 - w / 48).abs() <= 1 && (a.1 - h / 28).abs() <= 1, "{a:?}");
            assert!((b.0 - w / 16).abs() <= 1 && b.1 == a.1, "{b:?}");
            assert!((c.1 - 3 * h / 28).abs() <= 1 && c.0 == a.0, "{c:?}");
            for (i, l) in g.letters.iter().enumerate() {
                assert!(g.badges.iter().all(|b| apart(b.rect, l.rect)), "{l:?}");
                assert!(g.letters[i + 1..].iter().all(|b| apart(b.rect, l.rect)), "{l:?}");
            }
            let mut px = vec![0u8; (w * h) as usize * 4];
            paint_lines(&mut px, &g, 1.0);
            paint_grid(&mut px, &g, 1.0);
            let clear = px.chunks_exact(4).filter(|p| p[3] == 0).count();
            assert!(clear as f64 > 0.8 * (w * h) as f64, "{clear}: the page shows");
        }
    }

    #[test]
    fn an_opened_square_is_magnified_over_its_place_and_stays_on_the_monitor() {
        for (region, monitor) in [
            ([800.0, 460.0, 176.0, 170.0], SCREEN),
            ([0.0, 0.0, 168.0, 162.0], SCREEN),
            ([1752.0, 918.0, 168.0, 162.0], SCREEN),
            ([-1900.0, 40.0, 176.0, 170.0], [-1920, 0, 1920, 1080]),
            ([600.0, 300.0, 300.0, 300.0], [0, 0, 1366, 768]),
        ] {
            let cells = squares(region, 9, 9);
            let g = grid(&cells, Some(region), None, &size, monitor).unwrap();
            let [l, t, w, h] = g.area;
            assert!(l >= monitor[0] && l + w <= monitor[0] + monitor[2], "{g:?}");
            assert!(t >= monitor[1] && t + h <= monitor[1] + monitor[3], "{g:?}");
            assert!(w >= 2 * region[2] as i32 && w <= 4 * region[2] as i32);
            assert_eq!((g.columns.len(), g.rows.len()), (10, 10));
            for (i, a) in g.badges.iter().enumerate() {
                assert!(g.badges[i + 1..].iter().all(|b| apart(a.rect, b.rect)));
                // In its own square, as the brain numbers them.
                let (c, r) = (i % 9, i / 9);
                let mid = (a.rect[0] + a.rect[2] / 2 - l, a.rect[1] + a.rect[3] / 2 - t);
                assert!(g.columns[c] < mid.0 && mid.0 < g.columns[c + 1], "{i} {mid:?}");
                assert!(g.rows[r] < mid.1 && mid.1 < g.rows[r + 1], "{i} {mid:?}");
            }
        }
    }

    #[test]
    fn a_grid_is_painted_over_the_picture_under_it() {
        let region = [100.0, 100.0, 90.0, 90.0];
        let g = grid(&squares(region, 9, 9), Some(region), None, &size, SCREEN).unwrap();
        let (w, h) = (g.area[2] as usize, g.area[3] as usize);
        let mut px = [200u8, 180, 160, 255].repeat(w * h);
        paint_lines(&mut px, &g, 1.0);
        let opaque = paint_grid(&mut px, &g, 1.0);
        assert!(opaque.iter().all(|o| *o) && px.chunks_exact(4).all(|p| p[3] == 255));
        assert_eq!(px[..4], [51, 98, 255, 255], "the frame");
        let at = |x: i32, y: i32| (y as usize * w + x as usize) * 4;
        let (x, y) = (g.columns[4], g.rows[4]);
        assert!(px[at(x, y + 8)] > 220, "a light line");
        assert_eq!(
            px[at(x + 6, y + 6)..at(x + 6, y + 6) + 4],
            [200, 180, 160, 255],
            "the picture shows"
        );
        // Without a picture only the lines and the numbers cover the page.
        let g = grid(
            &squares([0.0, 0.0, 480.0, 270.0], 12, 7),
            None,
            None,
            &size,
            [0, 0, 480, 270],
        )
        .unwrap();
        let mut px = vec![0u8; 480 * 270 * 4];
        paint_lines(&mut px, &g, 1.0);
        paint_grid(&mut px, &g, 1.0);
        let clear = px.chunks_exact(4).filter(|p| p[3] == 0).count();
        assert!(clear > 480 * 270 / 3, "{clear}");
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
        let mut px = vec![0u8; 74 * 48 * 4];
        let opaque = paint_numbers(&mut px, &b, area, 1.0);
        let at = |x: usize, y: usize| (y * 74 + x) * 4;
        assert_eq!(px[at(12, 9)..at(12, 9) + 4], [51, 98, 255, 255]);
        assert!(opaque[at(12, 9) / 4] && !opaque[0]);
        assert_eq!(px[at(40, 20) + 3], 0);
        assert!(px[at(0, 9)] > 200, "a white edge, seen on any page");
    }
}
