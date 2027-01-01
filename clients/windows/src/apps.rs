//! `open "name"`: which installed app, folder or web address is meant. Pure
//! rules, tested on any OS; `win::open` lists the apps and starts one.
//!
//! An app starts only when one clearly has the name. Two that could be meant,
//! or none, start nothing: the brain then finds another way or asks.

use crate::near;

pub const NOT_FOUND: &str = "open_not_found";

/// What people call an app, and what its entry in the Start menu is called.
const ALSO: &[(&str, &str)] = &[
    ("calc", "calculator"),
    ("command prompt", "command prompt"),
    ("explorer", "file explorer"),
    ("files", "file explorer"),
    ("my computer", "file explorer"),
    ("this pc", "file explorer"),
    ("vs code", "visual studio code"),
    ("vscode", "visual studio code"),
    ("code", "visual studio code"),
    ("windows settings", "settings"),
    ("windows terminal", "terminal"),
    ("ms paint", "paint"),
];

/// Entries beside an app that are not the app.
const NOT_AN_APP: &[&str] = &[
    "uninstall",
    "uninstaller",
    "remove",
    "repair",
    "readme",
    "help",
    "manual",
    "documentation",
    "website",
    "license",
];

const FOLDERS: &[(&str, &str)] = &[
    ("downloads", "shell:Downloads"),
    ("documents", "shell:Personal"),
    ("my documents", "shell:Personal"),
    ("desktop folder", "shell:Desktop"),
    ("pictures", "shell:My Pictures"),
    ("music", "shell:My Music"),
    ("videos", "shell:My Video"),
    ("recycle bin", "shell:RecycleBinFolder"),
];

fn words(name: &str) -> Vec<String> {
    let name = name.trim().to_lowercase();
    name.trim_end_matches(".exe")
        .split(|c: char| !c.is_alphanumeric() && c != '+' && c != '#')
        .filter(|w| !w.is_empty())
        .map(str::to_string)
        .collect()
}

/// The shell's own name for one of the user's folders.
pub fn folder(name: &str) -> Option<&'static str> {
    let said = words(name).join(" ");
    let said = said.strip_suffix(" folder").unwrap_or(&said);
    FOLDERS.iter().find(|(n, _)| *n == said).map(|(_, to)| *to)
}

/// A web address, checked again here: nothing else that Windows would start
/// (a file, a program, another scheme) may come in this way. None: not one.
pub fn link(name: &str) -> Option<Result<&str, String>> {
    let name = name.trim();
    let (scheme, rest) = name.split_once(':')?;
    if scheme.len() < 2 || !scheme.chars().all(|c| c.is_ascii_alphanumeric() || "+.-".contains(c)) {
        return None;
    }
    let bad = |c: char| c.is_whitespace() || c.is_control() || "\\\"<>^`{|}".contains(c);
    let ok = match scheme.to_ascii_lowercase().as_str() {
        "http" | "https" => rest.len() > 2 && rest.starts_with("//") && !rest[2..].starts_with('/'),
        "mailto" => !rest.is_empty() && !rest.starts_with('/'),
        _ => return Some(Err("open_scheme_refused".into())),
    };
    Some(if ok && !name.contains(bad) {
        Ok(name)
    } else {
        Err("open_invalid_url".into())
    })
}

/// Which of `names` (the Start menu's) `wanted` is: the one called so, else
/// the only one with those words in its name ("chrome", "Google Chrome"), else
/// the only one it can be if it was heard a little wrong ("notpad").
pub fn pick(wanted: &str, names: &[String]) -> Option<usize> {
    let said = words(wanted);
    if said.is_empty() {
        return None;
    }
    let joined = said.join(" ");
    let also = ALSO.iter().find(|(n, _)| *n == joined).map(|(_, to)| words(to));
    let listed: Vec<Vec<String>> = names.iter().map(|n| words(n)).collect();
    for want in also.iter().chain([&said]) {
        // "WhatsApp" is heard as "whats app", "OneNote" as "one note".
        let whole = want.concat();
        if let Some(i) = listed.iter().position(|n| n.concat() == whole) {
            return Some(i);
        }
    }
    // One short word is in too many names to mean one of them.
    if said.concat().chars().count() < 4 {
        return None;
    }
    let fits = |same: &dyn Fn(&[String]) -> bool| -> Vec<usize> {
        let app = |n: &[String]| !n.iter().any(|w| NOT_AN_APP.contains(&w.as_str()));
        (0..listed.len())
            .filter(|i| listed[*i].windows(said.len()).any(same) && app(&listed[*i]))
            .collect()
    };
    let mut found = fits(&|w| w == said);
    if found.is_empty() {
        found = fits(&|w| near::name(w, &said));
    }
    let first = *found.first()?;
    // Listed twice under one name is still one app.
    found.iter().all(|i| listed[*i] == listed[first]).then_some(first)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn menu() -> Vec<String> {
        [
            "Google Chrome",
            "Uninstall Discord",
            "Discord",
            "File Explorer",
            "Settings",
            "Word",
            "WordPad",
            "WhatsApp",
            "Visual Studio Code",
            "Visual Studio 2026",
            "Adobe Photoshop 2026",
            "Notepad",
            "Notepad++",
            "Obsidian Help",
            "Steam Support",
            "Steam",
            "Zoom Workplace",
            "Uninstall Zoom Workplace",
        ]
        .map(String::from)
        .to_vec()
    }

    #[test]
    fn an_app_is_found_by_what_people_call_it() {
        let names = menu();
        for (said, app) in [
            ("Notepad", "Notepad"),
            ("notepad.exe", "Notepad"),
            ("notepad++", "Notepad++"),
            ("chrome", "Google Chrome"),
            ("word", "Word"),
            ("whats app", "WhatsApp"),
            ("VS Code", "Visual Studio Code"),
            ("photoshop", "Adobe Photoshop 2026"),
            ("files", "File Explorer"),
            ("discord", "Discord"),
            ("zoom", "Zoom Workplace"),
            ("steam", "Steam"),
            ("notpad", "Notepad"),
            ("seddings", "Settings"),
            ("fotoshop", "Adobe Photoshop 2026"),
        ] {
            assert_eq!(pick(said, &names).map(|i| names[i].as_str()), Some(app), "{said}");
        }
    }

    #[test]
    fn nothing_starts_when_it_is_not_clear_which() {
        let names = menu();
        // Two fit, none fits, a help page, a part of a word, too short.
        for said in ["visual studio", "youtube", "obsidian", "disc", "pho", "", "..."] {
            assert_eq!(pick(said, &names), None, "{said}");
        }
    }

    #[test]
    fn only_web_addresses_and_mail_are_links() {
        assert_eq!(link("https://youtube.com"), Some(Ok("https://youtube.com")));
        assert_eq!(link("mailto:a@example.com"), Some(Ok("mailto:a@example.com")));
        for name in ["Notepad", "C:\\Windows\\notepad.exe", "file explorer"] {
            assert_eq!(link(name), None, "{name}");
        }
        for name in [
            "file:///C:/a.exe",
            "ms-settings:about",
            "shell:Startup",
            "javascript:alert(1)",
            "https:",
            "https:///x",
            "https://a b",
            "https://a\" /x",
        ] {
            assert!(link(name).unwrap().is_err(), "{name}");
        }
    }

    #[test]
    fn the_users_own_folders_have_names() {
        assert_eq!(folder("Downloads"), Some("shell:Downloads"));
        assert_eq!(folder("downloads folder"), Some("shell:Downloads"));
        assert_eq!(folder("startup"), None);
    }
}
