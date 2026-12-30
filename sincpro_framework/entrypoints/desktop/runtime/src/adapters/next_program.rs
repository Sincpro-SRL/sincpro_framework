//! The program that was installed in the place of this one.

use tauri::AppHandle;

/// Ask macOS for it as the Finder does, in front of every window; whether it opened.
///
/// Context: the next program has the variables of this one, and `open` breaks the letters with an accent
/// of their values: the folder of the data would be another one, with nothing in it. Those are told as
/// options, which it reads well.
#[cfg(target_os = "macos")]
fn open_in_front(handle: &AppHandle) -> bool {
    use std::env;
    use std::ffi::OsStr;
    use std::process::{Command, Stdio};

    use tauri::Manager;
    use tauri::process::current_binary;

    let Ok(executable) = current_binary(&handle.env()) else { return false };
    let Some(bundle) = executable
        .ancestors()
        .find(|folder| folder.extension().is_some_and(|ending| ending == "app"))
    else {
        return false;
    };
    let mut asked = Command::new("/usr/bin/open");
    for (name, value) in env::vars_os().filter(|(_, value)| !value.is_ascii()) {
        asked.env_remove(&name).arg("--env").arg([name, value].join(OsStr::new("=")));
    }
    tauri_plugin_single_instance::destroy(handle);
    let answered = asked.arg("-n").arg(bundle).stdin(Stdio::null()).output();
    answered.is_ok_and(|answer| answer.status.success())
}

/// End this program and open the one that took its place.
///
/// Context: Tauri opens it on macOS behind the windows of the other programs, for the ones that update
/// alone while a person does something else. Here the person asked for it on this window, and it
/// would go away from their sight.
pub fn open(handle: &AppHandle) {
    #[cfg(target_os = "macos")]
    if open_in_front(handle) {
        return handle.exit(0);
    }
    handle.restart()
}
