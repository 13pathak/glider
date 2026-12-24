//! The AI key saved in the tray's Settings, OS-neutral and tested on any OS.
//!
//! One Google Gemini key covers typed tasks, push to talk and Live. Windows
//! Credential Manager keeps it, encrypted for the Windows account
//! (`win::credential`); Glider writes it to no file and no log, and never
//! shows it again. The brain gets it as an environment variable of its own
//! process, as it gets the keys of the user's environment, together with
//! [`SAVED_ENV`]: saving the key is the user's choice of Google, so the brain
//! uses Gemini for the jobs the user's own settings do not name
//! (`safety/egress.use_saved_key`). A key that is only in the environment
//! still picks nothing by itself.

use std::path::Path;
use std::process::Command;

/// The variable the brain reads the key from.
pub const KEY_ENV: &str = "GEMINI_API_KEY";
/// Tells the brain which company's key came from Settings (never the key).
pub const SAVED_ENV: &str = "GLIDER_SAVED_KEY";
const VENDOR: &str = "gemini";
/// The entry's name in Credential Manager (Windows Credentials > Generic).
pub const TARGET: &str = "Glider/GEMINI_API_KEY";
/// Google's own page for making a key, opened by "Get a key".
pub const KEY_PAGE_URL: &str = "https://aistudio.google.com/apikey";

/// Longer than any key; Credential Manager holds 2560 bytes.
const MAX_CHARS: usize = 512;

pub const NEEDED: &str = "Glider needs an AI key first. Click Settings, paste a Google Gemini key and click Save. \
    \"Get a key\" there opens Google's page for making one.";
pub const SAVED: &str = "Key saved in Windows Credential Manager, encrypted for your Windows account. \
    Typed requests, push to talk and Live now use Google Gemini, unless your own configuration names another \
    service. Glider asks before it first shares your screen with it. \
    With a free key, Google may use what you send to improve its products.";
pub const REMOVED: &str =
    "Key removed from this PC. To make it stop working everywhere, delete it on Google's page too.";

/// The pasted text as a key, or what is wrong with it (never quoting it).
pub fn clean(pasted: &str) -> Result<String, String> {
    let key = pasted.trim();
    if key.is_empty() {
        return Err("Paste a Google Gemini key first.".into());
    }
    if key.starts_with("sk-") {
        return Err("This looks like a key from another company. Glider's Settings take a Google Gemini key.".into());
    }
    if key.len() > MAX_CHARS || !key.bytes().all(|b| b.is_ascii_graphic()) {
        return Err("This is not a key: it has spaces or other characters no key has. Copy only the key.".into());
    }
    Ok(key.to_string())
}

/// Give the brain about to start the saved key. It wins over one in the
/// environment: it is the one the user sees and removes in Settings.
pub fn give(brain: &mut Command, key: Option<&str>) {
    match key {
        Some(key) => brain.env(KEY_ENV, key).env(SAVED_ENV, VENDOR),
        None => brain.env_remove(SAVED_ENV),
    };
}

/// True when a brain started now would have no model to ask: no saved key,
/// no key for the default planner, no planner named in the environment and
/// no config file that could name one.
pub fn needed(saved: bool, set: &dyn Fn(&str) -> bool, config: bool) -> bool {
    !saved && !config && !["OPENROUTER_API_KEY", "GLIDER_PROVIDER"].into_iter().any(set)
}

/// The brain's config file is there, under its name today or before the
/// rename (the brain's legacy.py moves that one).
pub fn has_config(home: &Path) -> bool {
    ["glider", "freefall"]
        .iter()
        .any(|name| home.join(".config").join(name).join("config.toml").is_file())
}

/// Credential Manager's bytes: UTF-16, as `cmdkey` and Windows' own editor
/// write a password.
pub fn to_blob(key: &str) -> Vec<u8> {
    key.encode_utf16().flat_map(u16::to_le_bytes).collect()
}

/// What Credential Manager holds, if it is a key: the user can edit the
/// entry there, so it is checked again.
pub fn from_blob(blob: &[u8]) -> Option<String> {
    let units: Vec<u16> = blob.chunks_exact(2).map(|b| u16::from_le_bytes([b[0], b[1]])).collect();
    clean(&String::from_utf16(&units).ok()?).ok()
}

/// The saved key. None: nothing saved, or not Windows.
pub fn stored() -> Result<Option<String>, String> {
    #[cfg(windows)]
    return crate::win::credential::read(TARGET);
    #[cfg(not(windows))]
    Ok(None)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn env_of(cmd: &Command, name: &str) -> Option<Option<String>> {
        cmd.get_envs()
            .find(|(k, _)| *k == name)
            .map(|(_, v)| v.map(|v| v.to_string_lossy().into_owned()))
    }

    #[test]
    fn a_pasted_key_is_trimmed_and_checked() {
        assert_eq!(clean("  AIzaSy-example_key\r\n").unwrap(), "AIzaSy-example_key");
        assert!(clean(" \r\n").unwrap_err().contains("Paste"));
        assert!(clean("sk-or-v1-example").unwrap_err().contains("another company"));
        for bad in ["my key", "kéy", "a\u{0}b", &"a".repeat(MAX_CHARS + 1)] {
            let why = clean(bad).unwrap_err();
            assert!(why.contains("not a key") && !why.contains(bad), "{why}");
        }
    }

    #[test]
    fn the_brain_gets_the_saved_key_and_which_company_it_is_for() {
        let mut cmd = Command::new("python.exe");
        give(&mut cmd, Some("example"));
        assert_eq!(env_of(&cmd, KEY_ENV), Some(Some("example".into())));
        assert_eq!(env_of(&cmd, SAVED_ENV), Some(Some("gemini".into())));
        assert_eq!(
            cmd.get_args().count(),
            0,
            "never on the command line, which other programs can read"
        );
    }

    #[test]
    fn without_a_saved_key_the_environment_stays_and_picks_nothing() {
        let mut cmd = Command::new("python.exe");
        give(&mut cmd, None);
        assert_eq!(env_of(&cmd, KEY_ENV), None);
        assert_eq!(env_of(&cmd, SAVED_ENV), Some(None), "an inherited one is dropped");
    }

    #[test]
    fn a_key_is_needed_only_when_nothing_else_is_set_up() {
        let none = |_: &str| false;
        assert!(needed(false, &none, false));
        assert!(!needed(true, &none, false));
        assert!(!needed(false, &none, true), "a config file may name a model");
        assert!(!needed(false, &|n| n == "OPENROUTER_API_KEY", false));
        assert!(!needed(false, &|n| n == "GLIDER_PROVIDER", false));
        assert!(needed(false, &|n| n == KEY_ENV, false), "a key alone picks no company");
    }

    #[test]
    fn the_config_file_is_found_under_both_names() {
        let home = std::env::temp_dir().join(format!("glider-saved-key-{}", std::process::id()));
        for name in ["glider", "freefall"] {
            assert!(!has_config(&home));
            let dir = home.join(".config").join(name);
            std::fs::create_dir_all(&dir).unwrap();
            std::fs::write(dir.join("config.toml"), "").unwrap();
            assert!(has_config(&home));
            std::fs::remove_dir_all(&home).unwrap();
        }
    }

    #[test]
    fn the_stored_bytes_read_back_and_anything_else_is_no_key() {
        assert_eq!(from_blob(&to_blob("example")).as_deref(), Some("example"));
        assert_eq!(to_blob("ab"), [b'a', 0, b'b', 0]);
        assert_eq!(from_blob(b""), None);
        assert_eq!(from_blob(&to_blob("two words")), None);
    }
}
