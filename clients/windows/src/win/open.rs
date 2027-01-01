//! Starts an app, a folder or a web address by its name ([`crate::apps`]
//! decides which). Apps come from the shell's own list, the one the Start
//! menu shows: desktop and Store apps alike, with no search of the disk.

use std::sync::mpsc;
use std::time::Duration;

use glider_client_core::backend::Opened;
use windows::Win32::System::Com::{COINIT_APARTMENTTHREADED, CoInitializeEx, CoTaskMemFree, CoUninitialize};
use windows::Win32::UI::Input::KeyboardAndMouse::{INPUT, INPUT_0, INPUT_MOUSE, MOUSEINPUT, SendInput};
use windows::Win32::UI::Shell::{
    BHID_EnumItems, FOLDERID_AppsFolder, IEnumShellItems, IShellItem, KF_FLAG_DEFAULT, SEE_MASK_FLAG_NO_UI,
    SEE_MASK_NOASYNC, SHELLEXECUTEINFOW, SHGetKnownFolderItem, SIGDN_NORMALDISPLAY, SIGDN_PARENTRELATIVEPARSING,
    ShellExecuteExW,
};
use windows::Win32::UI::WindowsAndMessaging::{ASFW_ANY, AllowSetForegroundWindow, SW_SHOWNORMAL};
use windows::core::{PCWSTR, w};

use crate::apps;
use crate::keys::EXTRA_INFO;

/// A start that takes longer is reported, so the session never hangs on it.
const LONGEST: Duration = Duration::from_secs(6);

/// On a thread of its own: the shell wants a single-threaded apartment, and
/// the session's thread is not one.
pub fn open(name: &str) -> Result<Opened, String> {
    let (done, wait) = mpsc::channel();
    let name = name.to_string();
    std::thread::spawn(move || {
        // SAFETY: a plain call, undone below on the same thread.
        let com = unsafe { CoInitializeEx(None, COINIT_APARTMENTTHREADED) };
        let _ = done.send(run(&name));
        if com.is_ok() {
            // SAFETY: pairs with the successful call above.
            unsafe { CoUninitialize() };
        }
    });
    wait.recv_timeout(LONGEST)
        .unwrap_or_else(|_| Err("open: Windows did not answer in time".into()))
}

fn run(name: &str) -> Result<Opened, String> {
    if let Some(link) = apps::link(name) {
        start(link?)?;
        return Ok(Opened::Link);
    }
    if let Some(folder) = apps::folder(name) {
        start(folder)?;
        return Ok(Opened::Folder);
    }
    let listed = installed().map_err(|e| format!("open: the list of apps: {e}"))?;
    let names: Vec<String> = listed.iter().map(|(n, _)| n.clone()).collect();
    let (shown, id) = &listed[apps::pick(name, &names).ok_or(apps::NOT_FOUND)?];
    start(&format!("shell:AppsFolder\\{id}"))?;
    Ok(Opened::App(shown.clone()))
}

/// Every app in the Start menu: its name and the shell's id for it.
fn installed() -> windows::core::Result<Vec<(String, String)>> {
    let mut out = Vec::new();
    // SAFETY: COM is initialized on this thread (open); every pointer
    // the calls write is checked by the bindings, and each string is freed
    // right after it is copied.
    unsafe {
        let folder: IShellItem = SHGetKnownFolderItem(&FOLDERID_AppsFolder, KF_FLAG_DEFAULT, None)?;
        let items: IEnumShellItems = folder.BindToHandler(None, &BHID_EnumItems)?;
        loop {
            let mut next = [None];
            let mut got = 0;
            if items.Next(&mut next, Some(&mut got)).is_err() || got == 0 {
                return Ok(out);
            }
            let Some(item) = next[0].take() else { return Ok(out) };
            let text = |kind| {
                let p = item.GetDisplayName(kind).ok()?;
                let s = p.to_string().ok();
                CoTaskMemFree(Some(p.0 as *const _));
                s
            };
            if let (Some(name), Some(id)) = (text(SIGDN_NORMALDISPLAY), text(SIGDN_PARENTRELATIVEPARSING)) {
                out.push((name, id));
            }
        }
    }
}

fn start(what: &str) -> Result<(), String> {
    let wide: Vec<u16> = what.encode_utf16().chain([0]).collect();
    let mut info = SHELLEXECUTEINFOW {
        cbSize: size_of::<SHELLEXECUTEINFOW>() as u32,
        fMask: SEE_MASK_NOASYNC | SEE_MASK_FLAG_NO_UI,
        lpVerb: w!("open"),
        lpFile: PCWSTR(wide.as_ptr()),
        nShow: SW_SHOWNORMAL.0,
        ..Default::default()
    };
    // Windows lets only the process that had the last input give the front to
    // another: a mouse event that moves nothing makes that Glider.
    let nothing = INPUT {
        r#type: INPUT_MOUSE,
        Anonymous: INPUT_0 {
            mi: MOUSEINPUT {
                dwExtraInfo: EXTRA_INFO,
                ..Default::default()
            },
        },
    };
    // SAFETY: the strings end in a zero and outlive the call; the input
    // record moves nothing and carries Glider's own tag.
    unsafe {
        SendInput(&[nothing], size_of::<INPUT>() as i32);
        let _ = AllowSetForegroundWindow(ASFW_ANY);
        ShellExecuteExW(&mut info).map_err(|e| format!("open: Windows could not start it: {e}"))
    }
}
