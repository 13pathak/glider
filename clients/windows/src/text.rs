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

/// Every place `wanted` shows in `lines` (in reading order), at most `max`.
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
    let mut out = Vec::new();
    let mut i = 0;
    while i + wanted.len() <= all.len() && out.len() < max {
        let here = &all[i..i + wanted.len()];
        if here.iter().zip(&wanted).all(|(a, b)| a.0 == *b) {
            let last = &here[here.len() - 1];
            out.push(Span {
                start: (here[0].1, here[0].2),
                end: (last.1, last.3),
            });
            i += wanted.len();
        } else {
            i += 1;
        }
    }
    out
}

/// Whether two pieces of text are the same words.
pub fn same(a: &str, b: &str) -> bool {
    let (a, b) = (words(a), words(b));
    !a.is_empty() && a.len() == b.len() && a.iter().zip(&b).all(|(a, b)| a.0 == b.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn lines(l: &[&str]) -> Vec<String> {
        l.iter().map(|s| s.to_string()).collect()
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
