//! Windows Credential Manager: one generic credential per target, encrypted
//! by Windows for the signed-in account and kept on this PC (it does not
//! roam). What is stored, and when, is decided in [`crate::saved_key`].

use windows::Win32::Foundation::ERROR_NOT_FOUND;
use windows::Win32::Security::Credentials::{
    CRED_PERSIST_LOCAL_MACHINE, CRED_TYPE_GENERIC, CREDENTIALW, CredDeleteW, CredFree, CredReadW, CredWriteW,
};
use windows::core::{Error, PCWSTR, PWSTR};

use crate::saved_key::{from_blob, to_blob};

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

fn is_missing(e: &Error) -> bool {
    e.code() == ERROR_NOT_FOUND.to_hresult()
}

/// The key under `target`; None when there is none, or what is there is not
/// a key.
pub fn read(target: &str) -> Result<Option<String>, String> {
    let target = wide(target);
    let mut found: *mut CREDENTIALW = std::ptr::null_mut();
    // SAFETY: a NUL-terminated name and a valid out pointer.
    match unsafe { CredReadW(PCWSTR(target.as_ptr()), CRED_TYPE_GENERIC, None, &mut found) } {
        Err(e) if is_missing(&e) => Ok(None),
        Ok(()) if found.is_null() => Ok(None),
        Err(e) => Err(format!(
            "Could not read the saved key from Windows Credential Manager: {e}"
        )),
        Ok(()) => {
            // SAFETY: CredReadW succeeded, so `found` is one credential whose
            // blob is CredentialBlobSize bytes, valid until CredFree.
            unsafe {
                let c = &*found;
                let key = if c.CredentialBlob.is_null() {
                    None
                } else {
                    from_blob(std::slice::from_raw_parts(
                        c.CredentialBlob,
                        c.CredentialBlobSize as usize,
                    ))
                };
                CredFree(found.cast());
                Ok(key)
            }
        }
    }
}

/// Save `key` under `target`, replacing the one there.
pub fn write(target: &str, key: &str) -> Result<(), String> {
    let mut name = wide(target);
    let mut user = wide("Glider");
    let mut blob = to_blob(key);
    let credential = CREDENTIALW {
        Type: CRED_TYPE_GENERIC,
        TargetName: PWSTR(name.as_mut_ptr()),
        UserName: PWSTR(user.as_mut_ptr()),
        CredentialBlobSize: blob.len() as u32,
        CredentialBlob: blob.as_mut_ptr(),
        Persist: CRED_PERSIST_LOCAL_MACHINE,
        ..Default::default()
    };
    // SAFETY: every pointer is to a buffer that outlives the call; Windows
    // copies them.
    unsafe { CredWriteW(&credential, 0) }
        .map_err(|e| format!("Could not save the key in Windows Credential Manager: {e}"))
}

/// Delete the key under `target`; none there is fine.
pub fn delete(target: &str) -> Result<(), String> {
    let target = wide(target);
    // SAFETY: a NUL-terminated name.
    match unsafe { CredDeleteW(PCWSTR(target.as_ptr()), CRED_TYPE_GENERIC, None) } {
        Err(e) if !is_missing(&e) => Err(format!("Could not remove the key from Windows Credential Manager: {e}")),
        _ => Ok(()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_key_is_saved_replaced_read_and_removed() {
        let target = format!("Glider/test-{}", std::process::id());
        assert_eq!(read(&target).unwrap(), None);
        write(&target, "example-one").unwrap();
        write(&target, "example-two").unwrap();
        assert_eq!(read(&target).unwrap().as_deref(), Some("example-two"));
        delete(&target).unwrap();
        assert_eq!(read(&target).unwrap(), None);
        delete(&target).unwrap();
    }
}
