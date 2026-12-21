//! Turn the checked-in ICO into the two resource types expected by the
//! Windows linker. No SDK tools on PATH or host-specific build dependencies.
use std::{env, fs, path::PathBuf};

fn main() {
    println!("cargo:rerun-if-changed=../../assets/glider.ico");
    if env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows") {
        return;
    }
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    let ico = fs::read("../../assets/glider.ico").unwrap();
    let res = out.join("glider.res");
    fs::write(&res, icon_resources(&ico)).unwrap();

    // GNU ld needs a COFF object instead of a .res file.
    let input = if env::var("CARGO_CFG_TARGET_ENV").as_deref() == Ok("gnu") {
        let obj = out.join("glider-icon.o");
        let windres = env::var_os("WINDRES").unwrap_or_else(|| "windres".into());
        let status = std::process::Command::new(windres)
            .arg(&res)
            .arg(&obj)
            .status()
            .expect("run windres to embed the Glider icon");
        assert!(status.success(), "windres failed");
        obj
    } else {
        res
    };
    for bin in ["glider-tray", "glider-windows"] {
        println!("cargo:rustc-link-arg-bin={bin}={}", input.display());
    }
}

fn icon_resources(ico: &[u8]) -> Vec<u8> {
    assert_eq!(&ico[..4], &[0, 0, 1, 0]);
    let count = u16::from_le_bytes([ico[4], ico[5]]);
    assert!(count > 0);
    let mut res = Vec::new();
    resource(&mut res, 0, 0, &[]); // Required null header
    let mut group = ico[..6].to_vec();
    for id in 1..=count {
        let start = 6 + usize::from(id - 1) * 16;
        let entry = &ico[start..start + 16];
        let size = u32::from_le_bytes(entry[8..12].try_into().unwrap()) as usize;
        let offset = u32::from_le_bytes(entry[12..16].try_into().unwrap()) as usize;
        resource(&mut res, 3, id, &ico[offset..offset + size]); // RT_ICON
        // A group entry replaces the ICO's file offset with a resource ID.
        group.extend_from_slice(&entry[..12]);
        group.extend_from_slice(&id.to_le_bytes());
    }
    resource(&mut res, 14, 101, &group); // RT_GROUP_ICON, used by tray.rs
    res
}

fn resource(res: &mut Vec<u8>, kind: u16, id: u16, data: &[u8]) {
    // Win32 RESOURCEHEADER with numeric type and name, language neutral.
    res.extend_from_slice(&(data.len() as u32).to_le_bytes());
    res.extend_from_slice(&32u32.to_le_bytes());
    for word in [0xffff, kind, 0xffff, id] {
        res.extend_from_slice(&word.to_le_bytes());
    }
    res.extend_from_slice(&[0; 16]); // version, flags, language and characteristics
    res.extend_from_slice(data);
    res.resize(res.len().next_multiple_of(4), 0);
}
