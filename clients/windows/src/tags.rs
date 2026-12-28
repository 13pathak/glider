//! How the numbers that stay on screen all the time look (a setting). They
//! are part of a page the user is reading, so each goes where the page is
//! empty, right before what it stands for, in a tint of the page's own colour.
//! In Glider's colour while the user speaks. Pure; `win::numbers` reads the
//! screen and draws.

use glider_client_core::session::NumberMark;

use crate::numbers::{Badge, FILL, apart, over, paint_on};

/// The part of the screen the numbers go on, as it is without them.
pub struct Picture {
    /// Left, top, width, height.
    pub area: [i32; 4],
    /// BGRA, top-down.
    pub px: Vec<u8>,
}

fn light([b, g, r]: [f64; 3]) -> f64 {
    0.114 * b + 0.587 * g + 0.299 * r
}

/// Where a picture has something on it: how many of its pixels differ from
/// the one before or above, summed, so that any box is four lookups.
struct Ink<'a> {
    pic: &'a Picture,
    sums: Vec<u32>,
}

/// Two neighbours this far apart (0 to 255) are an edge. A page's lightest
/// icons and grey text are, a soft shadow is not.
const EDGE: i32 = 14;

impl<'a> Ink<'a> {
    fn of(pic: &'a Picture) -> Ink<'a> {
        let (w, h) = (pic.area[2] as usize, pic.area[3] as usize);
        let mut sums = vec![0u32; (w + 1) * (h + 1)];
        let mut above: Vec<i32> = Vec::new();
        for (y, row) in pic.px.chunks_exact(w * 4).enumerate() {
            let line: Vec<i32> = row
                .chunks_exact(4)
                .map(|p| (29 * p[0] as i32 + 150 * p[1] as i32 + 77 * p[2] as i32) >> 8)
                .collect();
            let mut run = 0;
            for x in 0..w {
                let beside = x > 0 && (line[x] - line[x - 1]).abs() > EDGE;
                let below = y > 0 && (line[x] - above[x]).abs() > EDGE;
                run += u32::from(beside || below);
                sums[(y + 1) * (w + 1) + x + 1] = sums[y * (w + 1) + x + 1] + run;
            }
            above = line;
        }
        Ink { pic, sums }
    }

    /// The box inside the picture, as its left, top, right and bottom there.
    fn within(&self, [x, y, w, h]: [i32; 4]) -> [usize; 4] {
        let [l, t, pw, ph] = self.pic.area;
        [(x - l, pw), (y - t, ph), (x - l + w, pw), (y - t + h, ph)].map(|(v, most)| v.clamp(0, most) as usize)
    }

    fn count(&self, rect: [i32; 4]) -> u32 {
        let ([l, t, r, b], w) = (self.within(rect), self.pic.area[2] as usize + 1);
        self.sums[b * w + r] + self.sums[t * w + l] - self.sums[t * w + r] - self.sums[b * w + l]
    }

    /// How full of things a box is, 0 to 1.
    fn share(&self, rect: [i32; 4]) -> f64 {
        self.count(rect) as f64 / (rect[2] * rect[3]).max(1) as f64
    }

    /// What shows in a control: a button, field or picture with an edge all
    /// around whole, and else only the words or the icon in it.
    fn content(&self, rect: [i32; 4], edge: i32) -> [i32; 4] {
        let [x, y, w, h] = self.trim(rect);
        let (cx, cy) = (x + w / 2, y + h / 2);
        let sides = [
            [x, cy, edge, 1],
            [x + w - edge, cy, edge, 1],
            [cx, y, 1, edge],
            [cx, y + h - edge, 1, edge],
        ];
        let inner = [x + edge, y + edge, w - 2 * edge, h - 2 * edge];
        if sides.iter().all(|&s| self.count(s) > 0) || inner[2] < 1 || inner[3] < 1 || self.count(inner) == 0 {
            return [x, y, w, h];
        }
        // Not a line at its side, which is the page's.
        let [rx, ry, rw, rh] = rect;
        self.trim([rx + edge, ry + edge, (rw - 2 * edge).max(1), (rh - 2 * edge).max(1)])
    }

    /// Without its empty margins.
    fn trim(&self, [mut x, mut y, mut w, mut h]: [i32; 4]) -> [i32; 4] {
        if self.count([x, y, w, h]) == 0 {
            return [x, y, w, h];
        }
        while self.count([x, y, 1, h]) == 0 {
            (x, w) = (x + 1, w - 1);
        }
        while self.count([x + w - 1, y, 1, h]) == 0 {
            w -= 1;
        }
        while self.count([x, y, w, 1]) == 0 {
            (y, h) = (y + 1, h - 1);
        }
        while self.count([x, y + h - 1, w, 1]) == 0 {
            h -= 1;
        }
        [x, y, w, h]
    }

    /// How high the first line of a content box is.
    fn line(&self, [x, y, w, h]: [i32; 4], gap: i32) -> i32 {
        (1..h - gap).find(|&i| self.count([x, y + i, w, gap]) == 0).unwrap_or(h)
    }

    /// The last line of a content box, if it has more than one of text. What
    /// is under `least` high is an underline.
    fn last_line(&self, [x, y, w, h]: [i32; 4], gap: i32, least: i32) -> [i32; 4] {
        match (1..h - gap - least)
            .rev()
            .find(|&i| self.count([x, y + i, w, gap]) == 0)
        {
            Some(i) => self.trim([x, y + i + gap, w, h - i - gap]),
            None => [x, y, w, h],
        }
    }

    /// The colour most of a box has.
    fn paper(&self, rect: [i32; 4]) -> [f64; 3] {
        let [l, t, r, b] = self.within(rect);
        let mut bins = [([0.0f64; 3], 0.0f64); 32];
        for y in t..b {
            for x in l..r {
                let i = (y * self.pic.area[2] as usize + x) * 4;
                let c = [0, 1, 2].map(|k| self.pic.px[i + k] as f64);
                let bin = &mut bins[(light(c) / 8.0) as usize % 32];
                (0..3).for_each(|k| bin.0[k] += c[k]);
                bin.1 += 1.0;
            }
        }
        let (sum, n) = bins
            .into_iter()
            .max_by(|a, b| a.1.total_cmp(&b.1))
            .filter(|b| b.1 > 0.0)
            .unwrap_or(([255.0; 3], 1.0));
        sum.map(|v| v / n)
    }
}

/// One number, ready to draw. Colours are BGR.
#[derive(Debug, Clone, PartialEq)]
pub struct Tag {
    pub badge: Badge,
    pub chip: [f64; 3],
    pub ink: [f64; 3],
    /// Which of the places around its control it has, and the control's box.
    spot: usize,
    of: [i32; 4],
}

/// What a place costs besides what it would cover: before the control is where
/// every number goes if it can, so that they line up and none is taken for the
/// next control's. The thin edge of a card is no reason to go elsewhere.
const SPOTS: [f64; 6] = [0.0, 5.0, 6.0, 7.0, 9.0, 9.0];
const COVERS: f64 = 45.0; // a box full of text is about a third edges
const ON_ANOTHER: f64 = 8.0;
const ON_A_NUMBER: f64 = 100.0;
/// A place already taken is kept unless another is this much better: beside a
/// video the page changes all the time.
const KEEPS: f64 = 6.0;

/// Give each number its place and colours. `size`: its box, its text measured.
/// `wraps`: those whose first line may be text before them. `was`: the tags
/// drawn before.
pub fn settle(
    marks: &[NumberMark],
    wraps: &[u32],
    size: &dyn Fn(u32) -> (i32, i32),
    pic: &Picture,
    scale: f64,
    was: &[Tag],
) -> Vec<Tag> {
    let ink = Ink::of(pic);
    let px = |v: f64| (v * scale).round() as i32;
    let on = |m: &NumberMark| [m.x, m.y, m.w, m.h].map(|v| v.round() as i32);
    let shows: Vec<[i32; 4]> = marks
        .iter()
        .map(|m| match ink.content(on(m), px(3.0)) {
            own if wraps.contains(&m.n) => ink.last_line(own, px(2.0).max(1), px(6.0)),
            own => own,
        })
        .collect();
    let holds = |out: [i32; 4], i: [i32; 4]| {
        out[0] <= i[0] && out[1] <= i[1] && out[0] + out[2] >= i[0] + i[2] && out[1] + out[3] >= i[1] + i[3]
    };
    let mut out: Vec<Tag> = Vec::with_capacity(marks.len());
    for (m, &own) in marks.iter().zip(&shows) {
        let (w, h) = size(m.n);
        let [x, y, cw, ch] = own;
        let line = ink.line(own, px(2.0).max(1));
        // Beside the first line; at the top of a picture.
        let level = if line <= 4 * h { y + (line - h) / 2 } else { y + px(2.0) };
        let gap = px(3.0);
        let spots = [
            (x - w - gap, level),
            (x, y - h - px(1.0)),
            (x - w - gap, y - h / 2),
            (x + px(4.0), level),
            (x + cw + gap, level),
            (x, y + ch + px(1.0)),
        ];
        let [l, t, pw, ph] = pic.area;
        let before = was.iter().find(|t| t.badge.n == m.n);
        let (spot, rect) = spots
            .iter()
            .enumerate()
            .map(|(i, &(sx, sy))| {
                let mut rect = [sx.clamp(l, (l + pw - w).max(l)), sy.clamp(t, (t + ph - h).max(t)), w, h];
                let same = before.filter(|b| b.spot == i);
                // What moves inside a control does not move its number.
                if let Some(b) = same.filter(|b| b.of == on(m) && b.badge.rect[2..] == rect[2..]) {
                    let [bx, by, ..] = b.badge.rect;
                    if (bx - rect[0]).abs().max((by - rect[1]).abs()) <= px(8.0) {
                        rect = b.badge.rect;
                    }
                }
                let numbers = out.iter().any(|b| !apart(rect, b.badge.rect));
                let others = shows.iter().any(|&o| o != own && !holds(o, own) && !apart(rect, o));
                let cost = SPOTS[i]
                    + COVERS * ink.share(rect)
                    + if numbers { ON_A_NUMBER } else { 0.0 }
                    + if others { ON_ANOTHER } else { 0.0 }
                    - if same.is_some() { KEEPS } else { 0.0 };
                (cost, i, rect)
            })
            .min_by(|a, b| a.0.total_cmp(&b.0))
            .map(|(_, i, rect)| (i, rect))
            .expect("there are places");
        let [chip, ink] = colours(ink.paper(rect));
        out.push(Tag {
            badge: Badge { n: m.n, rect },
            chip,
            ink,
            spot,
            of: on(m),
        });
    }
    out
}

/// A tint of the paper, and digits on it: easy to read, and no more.
fn colours(paper: [f64; 3]) -> [[f64; 3]; 2] {
    let [b, g, r] = paper.map(|v| (v / 255.0).powf(2.2));
    // Black and white stand out as well from this one.
    let to = if 0.0722 * b + 0.7152 * g + 0.2126 * r > 0.18 {
        0.0
    } else {
        255.0
    };
    let mix = |share: f64| paper.map(|v| v + (to - v) * share);
    // On a middling colour the digits need all there is.
    let middling = (1.0 - (light(paper) / 128.0 - 1.0).abs()).powi(2);
    let ink = |share: f64| mix(share + (1.0 - share) * middling);
    // A dark page needs more light to show the same step.
    if to == 0.0 {
        [mix(0.08), ink(0.64)]
    } else {
        [mix(0.15), ink(0.70)]
    }
}

/// The digits while the user speaks, on Glider's colour.
pub const CLEAR_INK: [f64; 3] = [10.0, 12.0, 16.0];

/// Paint the chips (no text) over premultiplied BGRA, top-down. Returns which
/// pixels are fully opaque.
pub fn paint(px: &mut [u8], tags: &[Tag], area: [i32; 4], scale: f64, clear: bool) -> Vec<bool> {
    let mut opaque = vec![false; px.len() / 4];
    for t in tags {
        let chip = if clear { FILL } else { t.chip };
        paint_on(px, std::slice::from_ref(&t.badge), area, scale, [chip; 2], &mut opaque);
    }
    opaque
}

/// How many times larger than on screen a [`Stencil`] is.
pub const FINE: i32 = 4;

/// A number's digits, white on black, and nothing around them.
pub struct Stencil {
    w: i32,
    h: i32,
    cover: Vec<u8>,
}

impl Stencil {
    /// From a picture of this width; None without anything in it.
    pub fn new(width: i32, cover: Vec<u8>) -> Option<Stencil> {
        let shown = |i: &usize| cover[*i] > 8;
        let w = width as usize;
        let (first, last) = ((0..cover.len()).find(shown)?, (0..cover.len()).rfind(shown)?);
        let (top, bottom) = (first / w, last / w + 1);
        let column = |x: &usize| (top..bottom).any(|y| shown(&(y * w + x)));
        let (left, right) = ((0..w).find(column)?, (0..w).rfind(column)? + 1);
        Some(Stencil {
            w: (right - left) as i32,
            h: (bottom - top) as i32,
            cover: (top..bottom)
                .flat_map(|y| cover[y * w + left..y * w + right].iter().copied())
                .collect(),
        })
    }

    fn at(&self, x: i32, y: i32) -> u32 {
        let on = (0..self.w).contains(&x) && (0..self.h).contains(&y);
        if on {
            self.cover[(y * self.w + x) as usize] as u32
        } else {
            0
        }
    }
}

/// Write a number in the middle of its chip.
pub fn write(px: &mut [u8], area: [i32; 4], [l, t, w, h]: [i32; 4], digits: &Stencil, ink: [f64; 3]) {
    let left = (w * FINE - digits.w).div_euclid(2);
    // On whole pixels, for a sharp top.
    let top = ((h * FINE - digits.h) as f64 / (2 * FINE) as f64).round() as i32 * FINE;
    for y in 0..h {
        for x in 0..w {
            let (on_x, on_y) = (l + x - area[0], t + y - area[1]);
            if !(0..area[2]).contains(&on_x) || !(0..area[3]).contains(&on_y) {
                continue;
            }
            let cover: u32 = (0..FINE * FINE)
                .map(|i| digits.at(x * FINE + i % FINE - left, y * FINE + i / FINE - top))
                .sum();
            if cover > 0 {
                let i = (on_y * area[2] + on_x) as usize * 4;
                over(&mut px[i..i + 4], ink, cover as f64 / (255 * FINE * FINE) as f64);
            }
        }
    }
}

/// Whether the numbers that stay show now, and how clearly. Times in seconds.
///
/// A scroll takes them away at once: they would hang over the wrong controls
/// until the brain has read the page again. The next ones bring them back, or
/// [`Quiet::BACK_S`] when nothing moved and none come.
#[derive(Debug, Default)]
pub struct Quiet {
    scrolled: Option<f64>,
    speaks: Option<f64>,
}

impl Quiet {
    /// Numbers that come this soon after a scroll were read during it.
    pub const STILL_S: f64 = 0.2;
    pub const BACK_S: f64 = 1.5;
    /// "The user stopped speaking" can fail to come.
    pub const SPEAKS_S: f64 = 10.0;

    pub fn scroll(&mut self, now: f64) {
        self.scrolled = Some(now);
    }

    /// New numbers came.
    pub fn fresh(&mut self, now: f64) {
        self.scrolled = self.scrolled.filter(|t| now - t < Self::STILL_S);
    }

    pub fn speaks(&mut self, on: bool, now: f64) {
        self.speaks = on.then_some(now);
    }

    pub fn away(&self, now: f64) -> bool {
        self.scrolled.is_some_and(|t| now - t < Self::BACK_S)
    }

    /// Easy to read, for a user who is saying one.
    pub fn clear(&self, now: f64) -> bool {
        self.speaks.is_some_and(|t| now - t < Self::SPEAKS_S)
    }

    /// Time alone may still change what shows.
    pub fn waits(&self, now: f64) -> bool {
        self.away(now) || self.clear(now)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const WHITE: [u8; 3] = [255; 3];
    const INK: [u8; 3] = [20; 3];

    /// A page of one colour with boxes of others on it.
    fn page(paper: [u8; 3], boxes: &[([i32; 4], [u8; 3])]) -> Picture {
        let (w, h) = (400, 200);
        let mut px: Vec<u8> = (0..w * h).flat_map(|_| [paper[0], paper[1], paper[2], 255]).collect();
        for ([x, y, bw, bh], c) in boxes {
            for (i, j) in (*y..y + bh).flat_map(|j| (*x..x + bw).map(move |i| (i, j))) {
                let at = ((j * w + i) * 4) as usize;
                px[at..at + 3].copy_from_slice(c);
            }
        }
        Picture { area: [0, 0, w, h], px }
    }

    /// A word: strokes three pixels apart.
    fn word(x: i32, y: i32, w: i32) -> Vec<([i32; 4], [u8; 3])> {
        (0..w / 4 + 1).map(|i| ([x + i * 4, y, 1, 10], INK)).collect()
    }

    fn mark(n: u32, [x, y, w, h]: [i32; 4]) -> NumberMark {
        let [x, y, w, h] = [x, y, w, h].map(f64::from);
        NumberMark { n, x, y, w, h }
    }

    fn place(marks: &[NumberMark], pic: &Picture, was: &[Tag]) -> Vec<Tag> {
        settle(marks, &[], &|_| (16, 14), pic, 1.0, was)
    }

    #[test]
    fn a_number_goes_right_before_the_words_level_with_the_first_line() {
        // The box is far wider and higher than the words in it.
        let pic = page(WHITE, &word(100, 50, 60));
        let tags = place(&[mark(1, [60, 40, 200, 30])], &pic, &[]);
        assert_eq!(tags[0].badge.rect[0], 100 - 16 - 3);
        assert!((48..=49).contains(&tags[0].badge.rect[1]));
        let pic = page(WHITE, &[word(100, 50, 60), word(100, 70, 60)].concat());
        let tags = place(&[mark(1, [60, 40, 200, 50])], &pic, &[]);
        assert!((48..=49).contains(&tags[0].badge.rect[1]));
    }

    #[test]
    fn a_number_is_never_on_text_when_there_is_room() {
        // Text right before it, and nothing above.
        let pic = page(WHITE, &[word(20, 50, 78), word(104, 50, 60)].concat());
        let tags = place(&[mark(1, [102, 45, 66, 20])], &pic, &[]);
        assert_eq!(Ink::of(&pic).count(tags[0].badge.rect), 0, "{tags:?}");
        assert!(tags[0].badge.rect[1] < 50);
    }

    #[test]
    fn the_line_beside_a_tab_is_not_part_of_it_and_a_buttons_own_edge_is() {
        let mut boxes = word(130, 50, 60);
        boxes.push(([60, 40, 1, 30], [120; 3])); // between two tabs
        let pic = page(WHITE, &boxes);
        assert_eq!(Ink::of(&pic).content([60, 40, 200, 30], 3)[0], 130);
        let mut boxes = vec![([60, 40, 200, 30], INK), ([61, 41, 198, 28], WHITE)];
        boxes.extend(word(130, 50, 60));
        let pic = page(WHITE, &boxes);
        assert!((60..=61).contains(&Ink::of(&pic).content([60, 40, 200, 30], 3)[0]));
    }

    #[test]
    fn numbers_stay_apart_and_on_the_screen() {
        // A narrow control at the left edge, and rows closer than a tag is high.
        let marks: Vec<NumberMark> = (0..6).map(|i| mark(i + 1, [0, i as i32 * 12, 90, 10])).collect();
        let pic = page(WHITE, &(0..6).flat_map(|i| word(0, i * 12, 80)).collect::<Vec<_>>());
        let tags = place(&marks, &pic, &[]);
        for (i, t) in tags.iter().enumerate() {
            let [x, y, w, h] = t.badge.rect;
            assert!(x >= 0 && y >= 0 && x + w <= 400 && y + h <= 200);
            for other in &tags[..i] {
                assert!(apart(t.badge.rect, other.badge.rect), "{tags:?}");
            }
        }
    }

    #[test]
    fn a_number_keeps_its_place_though_the_page_changes_a_little() {
        let own = word(104, 50, 60);
        let marks = [mark(1, [102, 45, 66, 20])];
        let busy = page(WHITE, &[word(20, 50, 78), own.clone()].concat());
        let was = place(&marks, &busy, &[]);
        let free = page(WHITE, &own);
        assert_eq!(place(&marks, &free, &was)[0].spot, was[0].spot);
        assert_ne!(place(&marks, &free, &[])[0].spot, was[0].spot);
    }

    #[test]
    fn a_number_does_not_follow_what_moves_inside_its_control() {
        let marks = [mark(1, [100, 40, 60, 40])];
        let small = page(WHITE, &[([110, 55, 10, 10], INK)]);
        let large = page(WHITE, &[([106, 51, 18, 18], INK)]);
        let was = place(&marks, &small, &[]);
        assert_ne!(place(&marks, &large, &[])[0].badge, was[0].badge);
        assert_eq!(place(&marks, &large, &was)[0].badge, was[0].badge);
        // The control itself moved, and its number with it.
        let marks = [mark(1, [100, 41, 60, 40])];
        assert_ne!(place(&marks, &large, &was)[0].badge, was[0].badge);
    }

    #[test]
    fn a_link_that_wraps_has_its_number_at_its_last_line_and_one_that_does_not_at_its_own() {
        let pic = page(WHITE, &[word(100, 50, 200), word(100, 75, 60)].concat());
        let two = [mark(1, [100, 45, 210, 45])];
        let at =
            |wraps: &[u32], marks: &[NumberMark]| settle(marks, wraps, &|_| (16, 14), &pic, 1.0, &[])[0].badge.rect[1];
        assert!((48..=49).contains(&at(&[], &two)) && (73..=74).contains(&at(&[1], &two)));
        let one = [mark(1, [100, 40, 210, 30])];
        assert_eq!(at(&[1], &one), at(&[], &one));
    }

    #[test]
    fn digits_are_in_the_middle_and_as_dark_as_the_ink() {
        // A block of 5 by 7 pixels, off centre in its picture.
        let (w, h) = (60, 60);
        let cover = (0..w * h).map(|i| {
            if (3..23).contains(&(i % w)) && (30..58).contains(&(i / w)) {
                255
            } else {
                0
            }
        });
        let stencil = Stencil::new(w, cover.collect()).unwrap();
        let mut px = [200u8, 200, 200, 255].repeat(40 * 30);
        write(&mut px, [0, 0, 40, 30], [10, 8, 15, 13], &stencil, [0.0; 3]);
        let dark: Vec<(i32, i32)> = (0..40 * 30)
            .filter(|i| px[i * 4] == 0)
            .map(|i| (i as i32 % 40, i as i32 / 40))
            .collect();
        assert_eq!((dark[0], *dark.last().unwrap(), dark.len()), ((15, 11), (19, 17), 35));
        assert!(Stencil::new(4, vec![0; 16]).is_none());
        // Off the picture's edge.
        write(&mut px, [0, 0, 40, 30], [-5, 25, 15, 13], &stencil, [0.0; 3]);
    }

    #[test]
    fn it_has_the_pages_colour_and_can_be_read_on_any() {
        let luminance = |c: [f64; 3]| {
            let f = |v: f64| {
                let v = v / 255.0;
                if v <= 0.04045 {
                    v / 12.92
                } else {
                    ((v + 0.055) / 1.055).powf(2.4)
                }
            };
            0.0722 * f(c[0]) + 0.7152 * f(c[1]) + 0.2126 * f(c[2])
        };
        let contrast = |a: [f64; 3], b: [f64; 3]| {
            let (a, b) = (luminance(a) + 0.05, luminance(b) + 0.05);
            a.max(b) / a.min(b)
        };
        for paper in [
            WHITE,
            [0; 3],
            [32, 24, 21],
            [250, 244, 230],
            [60, 60, 60],
            [200, 120, 30],
        ] {
            let tag = place(&[mark(1, [100, 50, 60, 20])], &page(paper, &[]), &[]).remove(0);
            let paper = paper.map(f64::from);
            assert!(
                contrast(tag.ink, tag.chip) >= 3.4,
                "{paper:?} {}",
                contrast(tag.ink, tag.chip)
            );
            assert!(
                contrast(tag.chip, paper) < 1.6,
                "{paper:?} {}",
                contrast(tag.chip, paper)
            );
        }
        assert!(contrast(CLEAR_INK, FILL) >= 4.5);
    }

    #[test]
    fn the_chip_is_painted_where_the_tag_is_and_nowhere_else() {
        let tags = place(&[mark(1, [100, 50, 60, 20])], &page(WHITE, &[]), &[]);
        let [x, y, w, h] = tags[0].badge.rect;
        for clear in [false, true] {
            let mut px = vec![0u8; 400 * 200 * 4];
            let opaque = paint(&mut px, &tags, [0, 0, 400, 200], 1.0, clear);
            let middle = ((y + h / 2) * 400 + x + w / 2) as usize;
            let chip = if clear { FILL } else { tags[0].chip };
            assert!(opaque[middle] && (px[middle * 4] as f64 - chip[0]).abs() < 2.0);
            assert!(!opaque[((y + h / 2) * 400 + x + w + 6) as usize]);
        }
    }

    #[test]
    fn a_control_partly_or_wholly_off_the_picture_is_no_trouble() {
        let marks = [
            mark(1, [-50, -20, 90, 40]),
            mark(2, [380, 190, 90, 40]),
            mark(3, [900, 900, 9, 9]),
        ];
        assert_eq!(place(&marks, &page(WHITE, &word(0, 0, 380)), &[]).len(), 3);
    }

    #[test]
    fn numbers_that_stay_go_away_while_the_page_moves() {
        let mut q = Quiet::default();
        assert!(!q.away(0.0) && !q.waits(0.0));
        q.scroll(1.0);
        q.fresh(1.1); // read while it moved
        assert!(q.away(1.1) && q.waits(1.1));
        q.scroll(1.2);
        q.fresh(1.6);
        assert!(!q.away(1.6), "the page is still and they are new");
        // Nothing moved, at the end of a page: none come, and they are back.
        q.scroll(5.0);
        assert!(q.away(6.4) && !q.away(6.6));
    }

    #[test]
    fn numbers_that_stay_are_clear_while_the_user_speaks() {
        let mut q = Quiet::default();
        q.speaks(true, 1.0);
        assert!(q.clear(1.0) && q.clear(8.0) && !q.clear(12.0));
        q.speaks(false, 2.0);
        assert!(!q.clear(2.0));
    }
}
