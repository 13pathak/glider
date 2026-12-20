//! Glider was called Freefall until 21 December 2026. What a user set up
//! under the old name keeps working, as in the brain (src/glider/legacy.py):
//!
//! - [`adopt_env`]: every `FREEFALL_<NAME>` variable is also read as
//!   `GLIDER_<NAME>` when that is not set. Each program calls it first thing
//!   in `main`, before any thread starts, so the brain it starts inherits
//!   both names.
//! - [`resolve`]: `~/.freefall` becomes `~/.glider` the first time it is
//!   needed, by renaming the folder (the speech models in it are large); if
//!   the rename fails, the old folder is used as it is.

use std::path::{Path, PathBuf};

pub const OLD_ENV_PREFIX: &str = "FREEFALL_";
pub const NEW_ENV_PREFIX: &str = "GLIDER_";

/// The `GLIDER_*` names to set from `FREEFALL_*` ones in `vars`: those whose
/// new name is not set yet.
pub fn adopted<I>(vars: I) -> Vec<(String, std::ffi::OsString)>
where
    I: IntoIterator<Item = (std::ffi::OsString, std::ffi::OsString)>,
{
    let vars: Vec<_> = vars.into_iter().collect();
    let set: std::collections::HashSet<String> = vars
        .iter()
        .filter_map(|(k, _)| k.to_str().map(str::to_ascii_uppercase))
        .collect();
    let mut out = Vec::new();
    for (k, v) in vars {
        let Some(k) = k.to_str() else { continue };
        if k.len() > OLD_ENV_PREFIX.len() && k[..OLD_ENV_PREFIX.len()].eq_ignore_ascii_case(OLD_ENV_PREFIX) {
            let new = format!("{NEW_ENV_PREFIX}{}", &k[OLD_ENV_PREFIX.len()..]);
            if !set.contains(&new.to_ascii_uppercase()) && !out.iter().any(|(n, _): &(String, _)| n == &new) {
                out.push((new, v));
            }
        }
    }
    out
}

/// Copy each `FREEFALL_<NAME>` to `GLIDER_<NAME>` unless that is set. Call it
/// at the top of `main`, while the program has one thread.
pub fn adopt_env() {
    for (k, v) in adopted(std::env::vars_os()) {
        // SAFETY: called first thing in main, before any other thread exists
        // to read the environment at the same time.
        unsafe { std::env::set_var(k, v) };
    }
}

/// `new`, after moving `old` there when only `old` exists; `old` when that
/// move fails and `old` is still there. The tray and its brain may both
/// try at once: the one that loses finds `new` made by the other.
pub fn resolve(new: PathBuf, old: PathBuf) -> PathBuf {
    if new.exists() || !old.exists() {
        return new;
    }
    if let Some(parent) = new.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    match std::fs::rename(&old, &new) {
        Err(_) if old.exists() && !new.exists() => old,
        _ => new,
    }
}

/// The data folder under `home`: `.glider` (was `.freefall`).
pub fn data_home(home: &Path) -> PathBuf {
    resolve(home.join(".glider"), home.join(".freefall"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::ffi::OsString;

    fn vars(list: &[(&str, &str)]) -> Vec<(OsString, OsString)> {
        list.iter()
            .map(|(k, v)| (OsString::from(k), OsString::from(v)))
            .collect()
    }

    #[test]
    fn old_variables_are_read_under_the_new_name_unless_it_is_set() {
        let got = adopted(vars(&[
            ("FREEFALL_PYTHON", "C:\\py\\python.exe"),
            ("FREEFALL_OWNER_TOKEN", "old"),
            ("GLIDER_OWNER_TOKEN", "new"),
            ("PATH", "x"),
            ("FREEFALL_", "empty name"),
        ]));
        assert_eq!(
            got,
            vec![("GLIDER_PYTHON".to_string(), OsString::from("C:\\py\\python.exe"))]
        );
    }

    #[test]
    fn the_old_folder_moves_once_and_a_new_one_wins() {
        let base = std::env::temp_dir().join(format!("glider-legacy-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir_all(base.join(".freefall")).unwrap();
        std::fs::write(base.join(".freefall").join("client-consent.json"), "{}").unwrap();
        let d = data_home(&base);
        assert_eq!(d, base.join(".glider"));
        assert!(d.join("client-consent.json").exists());
        assert!(!base.join(".freefall").exists());
        // Both exist: the new one is used, the old one left alone.
        std::fs::create_dir_all(base.join(".freefall")).unwrap();
        assert_eq!(data_home(&base), base.join(".glider"));
        assert!(base.join(".freefall").exists());
        // Neither: the new name.
        let empty = base.join("empty");
        assert_eq!(data_home(&empty), empty.join(".glider"));
        let _ = std::fs::remove_dir_all(&base);
    }
}
