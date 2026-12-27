//! What the tray's Settings open with, kept in `~/.glider/tray-settings.json`:
//! the safety check, and whether numbers stay on screen.
//!
//! Everyone starts with Never ask, also after an update, until they pick
//! something else: that is kept. The Drive question says when Never ask is
//! on, before anything is done. Numbers that stay are off until the user
//! turns them on, there or by voice.

use std::io::ErrorKind;
use std::path::{Path, PathBuf};

use glider_client_core::consent;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};

use crate::tray::SAFETY_CHOICES;

/// The file the choice lives in, next to the consent file.
pub const FILE: &str = "tray-settings.json";
/// What the tray opens with until the user picks something.
pub const DEFAULT: &str = "never_ask";
/// What it opens with when it cannot tell what was picked.
pub const FALLBACK: &str = "smooth";

#[derive(Serialize, Deserialize)]
struct Stored {
    safety_check: String,
    /// The user chose it in Settings. A file without this is from a build of
    /// 24 Dec 2026, which wrote "smooth" by itself on an updated computer.
    #[serde(default)]
    picked: bool,
}

/// Whether numbers stay on every control while Live runs.
const NUMBERS: &str = "keep_numbers";

/// `~/.glider/tray-settings.json`. None: no home folder.
pub fn default_path() -> Option<PathBuf> {
    consent::default_path().map(|p| p.with_file_name(FILE))
}

/// Where `value` is in the Settings list.
fn index_of(value: &str) -> Option<usize> {
    SAFETY_CHOICES.iter().position(|c| c.1 == value)
}

/// The [`SAFETY_CHOICES`] entry to open with. The first start writes the file,
/// not yet picked. The error says why it could not.
pub fn at_start(path: Option<&Path>) -> (usize, Result<(), String>) {
    let fallback = index_of(FALLBACK).unwrap_or(0);
    let Some(path) = path else { return (fallback, Ok(())) };
    match std::fs::read_to_string(path) {
        Ok(text) => {
            let kept = serde_json::from_str::<Stored>(&text).ok().map(|s| {
                let by_itself = !s.picked && s.safety_check == FALLBACK;
                if by_itself { DEFAULT.to_string() } else { s.safety_check }
            });
            (kept.and_then(|s| index_of(&s)).unwrap_or(fallback), Ok(()))
        }
        Err(e) if e.kind() == ErrorKind::NotFound => {
            let index = index_of(DEFAULT).unwrap_or(fallback);
            (index, write(Some(path), index, false))
        }
        Err(_) => (fallback, Ok(())),
    }
}

/// Keep the picked [`SAFETY_CHOICES`] entry for the next start.
pub fn keep(path: Option<&Path>, index: usize) -> Result<(), String> {
    write(path, index, true)
}

fn write(path: Option<&Path>, index: usize, picked: bool) -> Result<(), String> {
    let (Some(path), Some(choice)) = (path, SAFETY_CHOICES.get(index)) else {
        return Err("Glider could not keep the safety check for the next start.".into());
    };
    let stored = Stored {
        safety_check: choice.1.into(),
        picked,
    };
    let stored = serde_json::to_value(stored).expect("a string serializes");
    change(path, stored).map_err(|e| {
        format!(
            "Glider could not keep the safety check for the next start in {}: {e}",
            path.display()
        )
    })
}

/// Put these settings in the file and leave the others as they are.
fn change(path: &Path, new: Value) -> std::io::Result<()> {
    let mut all = settings(path);
    if let Value::Object(new) = new {
        all.extend(new);
    }
    path.parent().map_or(Ok(()), std::fs::create_dir_all)?;
    std::fs::write(path, format!("{:#}", Value::Object(all)))
}

/// Everything in the file; nothing when it cannot be read.
fn settings(path: &Path) -> Map<String, Value> {
    let text = std::fs::read_to_string(path).unwrap_or_default();
    serde_json::from_str(&text).unwrap_or_default()
}

/// Whether numbers stay on screen while Live runs: only when the user said so.
pub fn numbers_stay(path: Option<&Path>) -> bool {
    path.is_some_and(|p| settings(p).get(NUMBERS) == Some(&Value::Bool(true)))
}

/// Keep that for the next start.
pub fn keep_numbers(path: Option<&Path>, on: bool) -> Result<(), String> {
    path.ok_or_else(|| "there is no home folder".to_string())
        .and_then(|p| change(p, json!({ NUMBERS: on })).map_err(|e| format!("{}: {e}", p.display())))
        .map_err(|e| format!("Glider could not keep the setting for numbers for the next start: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A `.glider` folder that does not exist yet, in a temporary home.
    fn home(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("glider-safety-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        d.join(".glider")
    }

    fn started(path: &Path) -> &'static str {
        let (index, kept) = at_start(Some(path));
        kept.unwrap();
        SAFETY_CHOICES[index].1
    }

    #[test]
    fn a_new_user_starts_with_never_ask_and_stays_there() {
        let d = home("new");
        let path = d.join(FILE);
        assert_eq!(started(&path), "never_ask");
        std::fs::write(d.join(consent::FILE), "{}").unwrap();
        assert_eq!(started(&path), "never_ask");
        std::fs::remove_dir_all(d.parent().unwrap()).unwrap();
    }

    #[test]
    fn an_update_starts_with_never_ask_unless_something_was_picked() {
        let d = home("upgrade");
        let path = d.join(FILE);
        std::fs::create_dir_all(&d).unwrap();
        std::fs::write(d.join(consent::FILE), "{}").unwrap();
        assert_eq!(started(&path), "never_ask");
        // The user's PC, 25 Dec 2026: an earlier build had written this alone.
        std::fs::write(&path, r#"{"safety_check": "smooth"}"#).unwrap();
        assert_eq!(started(&path), "never_ask");
        std::fs::write(&path, r#"{"safety_check": "careful"}"#).unwrap();
        assert_eq!(started(&path), "careful", "only a user picks that");
        keep(Some(&path), index_of("smooth").unwrap()).unwrap();
        assert_eq!(started(&path), "smooth");
        std::fs::remove_dir_all(d.parent().unwrap()).unwrap();
    }

    #[test]
    fn every_choice_is_kept_for_the_next_start() {
        let d = home("kept");
        let path = d.join(FILE);
        for (index, choice) in SAFETY_CHOICES.iter().enumerate() {
            keep(Some(&path), index).unwrap();
            assert_eq!(started(&path), choice.1);
        }
        std::fs::remove_dir_all(d.parent().unwrap()).unwrap();
    }

    #[test]
    fn numbers_stay_only_when_the_user_says_so_and_nothing_else_changes() {
        let d = home("numbers");
        let path = d.join(FILE);
        assert!(!numbers_stay(Some(&path)) && !numbers_stay(None));
        assert_eq!(started(&path), "never_ask");
        assert!(!numbers_stay(Some(&path)));
        keep_numbers(Some(&path), true).unwrap();
        assert!(numbers_stay(Some(&path)));
        assert_eq!(started(&path), "never_ask");
        keep(Some(&path), index_of("careful").unwrap()).unwrap();
        assert!(numbers_stay(Some(&path)), "another setting was changed");
        keep_numbers(Some(&path), false).unwrap();
        assert!(!numbers_stay(Some(&path)));
        assert_eq!(started(&path), "careful");
        assert!(keep_numbers(None, true).is_err());
        std::fs::remove_dir_all(d.parent().unwrap()).unwrap();
    }

    #[test]
    fn a_choice_that_cannot_be_read_asks() {
        let d = home("unreadable");
        let path = d.join(FILE);
        std::fs::create_dir_all(&d).unwrap();
        for text in ["", "{not json", "{}", r#"{"safety_check": "no_such_check"}"#] {
            std::fs::write(&path, text).unwrap();
            assert_eq!(started(&path), "smooth", "{text:?}");
        }
        assert_eq!(SAFETY_CHOICES[at_start(None).0].1, "smooth", "no home folder");
        std::fs::remove_dir_all(d.parent().unwrap()).unwrap();
    }
}
