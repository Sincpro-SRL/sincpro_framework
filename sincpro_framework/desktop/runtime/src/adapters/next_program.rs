//! The program that was installed in the place of this one.

use tauri::AppHandle;

/// Ask macOS for it as the Finder does, in front of every window; whether it opened.
#[cfg(target_os = "macos")]
fn open_in_front(handle: &AppHandle) -> bool {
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
    tauri_plugin_single_instance::destroy(handle);
    let asked =
        Command::new("/usr/bin/open").arg("-n").arg(bundle).stdin(Stdio::null()).output();
    asked.is_ok_and(|answer| answer.status.success())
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
