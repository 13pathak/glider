//! Find words the user asked to select among the lines a page shows. Pure:
//! `win::ax` reads the lines through UI Automation's TextPattern and turns
//! the answer into rectangles. The page's text never leaves this process.
//!
//! Chromium's own `FindText` is not used: it counts no line break between
//! paragraphs, so its range starts one character late for each one before it.

/// Words are compared by what is said: case, punctuation, hyphens and the
/// kind of quote or space do not count ("variable rate mortgages" is
/// "variable-rate mortgages").
fn in_word(c: char) -> bool {
    // Letters of every script, with their marks. General punctuation
    // (curly quotes, dashes, narrow spaces) and CJK stops are not letters.
    c.is_alphanumeric()
        || (!c.is_ascii() && !c.is_whitespace() && !matches!(c as u32, 0x80..=0xBF | 0x2000..=0x206F | 0x3000..=0x303F))
}

/// The words of `text`: each folded, with its first character and the one
/// after its last (counted in characters). An apostrophe inside a word
/// belongs to it.
fn words(text: &str) -> Vec<(String, usize, usize)> {
    let chars: Vec<char> = text.chars().collect();
    let mut out: Vec<(String, usize, usize)> = Vec::new();
    let mut i = 0;
    while i < chars.len() {
        if !in_word(chars[i]) {
            i += 1;
            continue;
        }
        let start = i;
        let mut word = String::new();
        while i < chars.len() {
            if in_word(chars[i]) {
                word.extend(chars[i].to_lowercase());
            } else if !(matches!(chars[i], '\'' | '\u{2019}') && i + 1 < chars.len() && in_word(chars[i + 1])) {
                break;
            }
            i += 1;
        }
        out.push((word, start, i));
    }
    out
}

/// Where the words start and end: a line, and a character in it (`end` is
/// the character after the last one).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Span {
    pub start: (usize, usize),
    pub end: (usize, usize),
}

/// A word without its plural "s", as the brain's matcher counts them.
fn stem(word: &str) -> &str {
    match word.strip_suffix('s') {
        Some(w) if w.chars().count() > 2 && !w.ends_with('s') => w,
        _ => word,
    }
}

/// The same words said in another order or number: "variable mortgage rates"
/// for "variable-rate mortgages". One or two words must be said as they are.
fn alike<'a>(a: impl Iterator<Item = &'a str>, b: impl Iterator<Item = &'a str>) -> bool {
    let sorted = |i: &mut dyn Iterator<Item = &'a str>| {
        let mut v: Vec<&str> = i.map(stem).collect();
        v.sort_unstable();
        v
    };
    let (a, b) = (sorted(&mut { a }), sorted(&mut { b }));
    a.len() > 2 && a == b
}

/// Every place `wanted` shows in `lines` (in reading order), at most `max`:
/// where it is said word for word, else where the same words are.
pub fn find(lines: &[String], wanted: &str, max: usize) -> Vec<Span> {
    let wanted: Vec<String> = words(wanted).into_iter().map(|w| w.0).collect();
    if wanted.is_empty() {
        return Vec::new();
    }
    let all: Vec<(String, usize, usize, usize)> = lines
        .iter()
        .enumerate()
        .flat_map(|(line, text)| words(text).into_iter().map(move |(w, s, e)| (w, line, s, e)))
        .collect();
    let exact = |here: &[(String, usize, usize, usize)]| here.iter().zip(&wanted).all(|(a, b)| a.0 == *b);
    let loose = |here: &[(String, usize, usize, usize)]| {
        alike(here.iter().map(|w| w.0.as_str()), wanted.iter().map(String::as_str))
    };
    let found = places(&all, wanted.len(), max, &exact);
    if found.is_empty() {
        places(&all, wanted.len(), max, &loose)
    } else {
        found
    }
}

/// The headings to go to for `wanted`, best first: those that are the words,
/// then those with the words in them, each from the top of the page down.
pub fn headings(names: &[String], wanted: &str) -> Vec<usize> {
    let whole = |n: &String| same(n, wanted);
    let holds = |n: &String| !same(n, wanted) && !find(std::slice::from_ref(n), wanted, 1).is_empty();
    let which =
        |fits: &dyn Fn(&String) -> bool| -> Vec<usize> { (0..names.len()).filter(|i| fits(&names[*i])).collect() };
    let mut out = which(&whole);
    out.extend(which(&holds));
    out
}

/// The only heading `wanted` can be if it was heard a little wrong.
pub fn near_heading(names: &[String], wanted: &str) -> Option<usize> {
    let plain = |t: &str| words(t).into_iter().map(|w| w.0).collect::<Vec<_>>();
    let wanted = plain(wanted);
    let mut fits = (0..names.len()).filter(|i| crate::near::name(&plain(&names[*i]), &wanted));
    fits.next().filter(|_| fits.next().is_none())
}

type Word = (String, usize, usize, usize);

fn places(all: &[Word], len: usize, max: usize, fits: &dyn Fn(&[Word]) -> bool) -> Vec<Span> {
    let mut out = Vec::new();
    let mut i = 0;
    while i + len <= all.len() && out.len() < max {
        let here = &all[i..i + len];
        if fits(here) {
            let last = &here[here.len() - 1];
            out.push(Span {
                start: (here[0].1, here[0].2),
                end: (last.1, last.3),
            });
            i += len;
        } else {
            i += 1;
        }
    }
    out
}

/// Whether two pieces of text are the same words.
pub fn same(a: &str, b: &str) -> bool {
    let (a, b) = (words(a), words(b));
    let exact = a.len() == b.len() && a.iter().zip(&b).all(|(a, b)| a.0 == b.0);
    !a.is_empty() && (exact || alike(a.iter().map(|w| w.0.as_str()), b.iter().map(|w| w.0.as_str())))
}

/// Of the page's controls (name, out of view), those out of view that are
/// called exactly `wanted`. None while one in view is: that one is meant.
/// Every word counts and in its order: this is for a click.
pub fn out_of_view(controls: &[(String, bool)], wanted: &str) -> Vec<usize> {
    let plain = |t: &str| words(t).into_iter().map(|w| w.0).collect::<Vec<_>>();
    let wanted = plain(wanted);
    let called: Vec<usize> = (0..controls.len())
        .filter(|i| !wanted.is_empty() && plain(&controls[*i].0) == wanted)
        .collect();
    if called.iter().all(|i| controls[*i].1) {
        called
    } else {
        Vec::new()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_control_out_of_view_with_exactly_that_name_is_gone_to() {
        let page = |l: &[(&str, bool)]| l.iter().map(|(n, out)| (n.to_string(), *out)).collect::<Vec<_>>();
        let p = page(&[
            ("Sign in", false),
            ("Subscribe", true),
            ("Subscribe to Pro", true),
            ("", true),
        ]);
        assert_eq!(out_of_view(&p, "subscribe"), [1]);
        assert_eq!(out_of_view(&p, "Subscribe to pro!"), [2]);
        for said in ["sign in", "pro", "subscribed", "pro to subscribe", "", "..."] {
            assert!(out_of_view(&p, said).is_empty(), "{said}");
        }
        // One in view is the one that is meant; two out of view are both told.
        assert!(out_of_view(&page(&[("Reply", true), ("Reply", false)]), "reply").is_empty());
        assert_eq!(out_of_view(&page(&[("Reply", true), ("Reply", true)]), "reply"), [0, 1]);
    }

    fn lines(l: &[&str]) -> Vec<String> {
        l.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn a_heading_that_is_the_words_comes_before_one_with_them_in_it() {
        let names = lines(&[
            "Our refund policy",
            "Shipping",
            "Refund Policy",
            "Policy",
            "Refund policy",
        ]);
        assert_eq!(headings(&names, "refund policy"), [2, 4, 0]);
        assert_eq!(near_heading(&names, "shiping"), Some(1));
        assert_eq!(near_heading(&names, "refunt policy"), None, "two can be meant");
        assert!(headings(&names, "returns").is_empty() && headings(&names, " ").is_empty());
    }

    fn cut(l: &[String], s: Span) -> String {
        let part = |i: usize, a: usize, b: usize| l[i].chars().skip(a).take(b - a).collect::<String>();
        if s.start.0 == s.end.0 {
            return part(s.start.0, s.start.1, s.end.1);
        }
        let mut out = part(s.start.0, s.start.1, l[s.start.0].chars().count());
        for line in &l[s.start.0 + 1..s.end.0] {
            out.push_str(line);
        }
        out + &part(s.end.0, 0, s.end.1)
    }

    #[test]
    fn words_are_found_as_they_are_said() {
        let page = lines(&[
            "Rates news",
            "Surging inflation has pushed the Reserve Bank of Australia (RBA) to lift interest ",
            "rates to an 18-year high of 4.85pc, in a country dominated by owner-occupiers on ",
            "variable-rate mortgages.",
            "It\u{2019}s \u{201c}unusual\u{201d} they said. The word lenders appears twice: lenders.",
        ]);
        for (said, shown) in [
            ("variable-rate mortgages", "variable-rate mortgages"),
            ("Variable rate mortgages.", "variable-rate mortgages"),
            ("owner-occupiers on variable-rate", "owner-occupiers on variable-rate"),
            (
                "Reserve Bank of Australia (RBA) to lift interest rates",
                "Reserve Bank of Australia (RBA) to lift interest rates",
            ),
            ("4.85pc", "4.85pc"),
            ("it's \"unusual\"", "It\u{2019}s \u{201c}unusual"),
        ] {
            let found = find(&page, said, 8);
            assert_eq!(found.len(), 1, "{said}");
            assert_eq!(cut(&page, found[0]), shown);
        }
        assert_eq!(find(&page, "lenders", 8).len(), 2);
        assert_eq!(find(&page, "lenders", 1).len(), 1);
        // Never part of a word, never nothing.
        for said in ["mortgage", "variable mortgages", "lend", "", "...", "not here"] {
            assert!(find(&page, said, 8).is_empty(), "{said}");
        }
    }

    #[test]
    fn words_said_in_another_order_are_found_when_nothing_else_fits() {
        let page = lines(&[
            "owner-occupiers on ",
            "variable-rate mortgages.",
            "A rate for mortgages, variable.",
        ]);
        assert_eq!(find(&page, "variable mortgage rates", 8).len(), 1);
        assert_eq!(
            cut(&page, find(&page, "variable mortgage rates", 8)[0]),
            "variable-rate mortgages"
        );
        assert!(same("variable-rate mortgages", "variable mortgage rates"));
        // Two words are too few to be sure of, and no word may be missing.
        assert!(find(&page, "mortgages rate", 8).is_empty());
        assert!(find(&page, "variable interest rates", 8).is_empty());
    }

    #[test]
    fn other_scripts_and_marks_stay_whole() {
        let page = lines(&["\u{939}\u{93f}\u{928}\u{94d}\u{926}\u{940} \u{92e}\u{947}\u{902} caf\u{e9}\u{3002}"]);
        let found = find(&page, "\u{939}\u{93f}\u{928}\u{94d}\u{926}\u{940}", 8);
        assert_eq!((found.len(), found[0].end), (1, (0, 6)));
        assert_eq!(find(&page, "CAF\u{c9}", 8)[0].end, (0, 15));
    }

    #[test]
    fn the_selection_is_compared_by_its_words() {
        assert!(same("Variable-rate\u{a0}mortgages.", "variable rate mortgages"));
        assert!(!same("variable-rate mortgages in", "variable-rate mortgages"));
        assert!(!same("", ""));
    }
}
