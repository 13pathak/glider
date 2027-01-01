//! Names that were heard a little wrong: "seddings" for "Settings". Pure.
//! The brain has the same rules for controls (`live/misheard.py`).
//!
//! Short words and numbers must be as they are, and so must the ends of a
//! word: "subscribe" is not "subscribed".

/// A word as it sounds: t and d, p and b, k and g, s and z, f and v are one.
fn sound(word: &str) -> String {
    let mut out = String::new();
    for c in word.replace("ph", "f").chars() {
        let c = match c {
            'b' => 'p',
            'd' => 't',
            'g' | 'c' | 'q' => 'k',
            'z' => 's',
            'v' => 'f',
            c => c,
        };
        if !out.ends_with(c) {
            out.push(c);
        }
    }
    out
}

/// At most one letter changed, added or left out.
fn one_off(a: &[char], b: &[char]) -> bool {
    let (a, b) = if a.len() <= b.len() { (a, b) } else { (b, a) };
    if b.len() - a.len() > 1 {
        return false;
    }
    let same = a.iter().zip(b).take_while(|(x, y)| x == y).count();
    let skip = usize::from(a.len() == b.len());
    a.len() == same || a[same + skip..] == b[same + 1..]
}

fn word(a: &str, b: &str) -> bool {
    if a == b {
        return true;
    }
    let (x, y): (Vec<char>, Vec<char>) = (a.chars().collect(), b.chars().collect());
    x.len() >= 5
        && y.len() >= 5
        && !(a.starts_with(b) || b.starts_with(a) || a.ends_with(b) || b.ends_with(a))
        && !a.chars().chain(b.chars()).any(|c| c.is_ascii_digit())
        && (one_off(&x, &y) || sound(a) == sound(b))
}

/// Whether two names, as lower-case words, can be one name heard wrong.
pub fn name(a: &[String], b: &[String]) -> bool {
    !a.is_empty() && (a.concat() == b.concat() || a.len() == b.len() && a.iter().zip(b).all(|(a, b)| word(a, b)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_name_heard_a_little_wrong() {
        let w = |s: &str| s.split(' ').map(str::to_string).collect::<Vec<_>>();
        for (said, is) in [
            ("seddings", "settings"),
            ("notpad", "notepad"),
            ("git hub", "github"),
            ("visual studio kode", "visual studio kode"),
            ("fotoshop", "photoshop"),
            ("obsitian", "obsidian"),
            ("download inboice", "download invoice"),
        ] {
            assert!(name(&w(said), &w(is)), "{said}");
        }
        for (said, is) in [
            ("subscribe", "subscribed"),
            ("comment", "comments"),
            ("mute", "unmute"),
            ("sign in", "sign on"),
            ("page1", "page2"),
            ("invoice 24", "invoice 25"),
            ("word", "ward"),
            ("import", "export"),
            ("", "settings"),
        ] {
            assert!(!name(&w(said), &w(is)), "{said}");
        }
    }
}
