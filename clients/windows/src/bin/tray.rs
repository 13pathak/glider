//! `glider-tray`: Glider in the Windows notification area. The talk
//! shortcut (Ctrl+Shift+Space) or the tray icon opens the Ask window; each
//! request runs one session with the real backends. See `tray.rs`.
// A GUI app: no console window on Windows.
#![cfg_attr(windows, windows_subsystem = "windows")]

#[cfg(windows)]
fn main() {
    glider_client_core::legacy::adopt_env();
    std::process::exit(glider_windows::win::tray::run());
}

#[cfg(not(windows))]
fn main() {
    eprintln!("glider-tray runs on Windows only; try glider-windows --fake here");
    std::process::exit(2);
}
