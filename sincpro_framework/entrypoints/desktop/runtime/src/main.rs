//! The program a person opens.
#![windows_subsystem = "windows"]

fn main() {
    desktop_runtime::entrypoints::program::run(tauri::generate_context!());
}
