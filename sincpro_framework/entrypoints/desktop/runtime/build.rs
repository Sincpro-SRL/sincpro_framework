//! Tells Tauri which functions the pages may ask for: `capabilities/` gives each page its own.

const COMMANDS: &[&str] = &[
    "desktop_state",
    "desktop_check",
    "desktop_download",
    "desktop_install_on_close",
    "desktop_install_now",
    "desktop_save_report",
    "desktop_choose_folder",
    "desktop_open_data_folder",
    "desktop_restart",
    "desktop_log_failure",
    "desktop_page_state",
    "desktop_try_again",
    "desktop_install_again",
    "desktop_go_back",
    "desktop_open_copy",
    "desktop_open_backup",
    "desktop_choose_backup",
];

fn main() {
    let commands = tauri_build::AppManifest::new().commands(COMMANDS);
    let attributes = tauri_build::Attributes::new().app_manifest(commands);
    tauri_build::try_build(attributes).expect("the configuration of the window is not right");
}
