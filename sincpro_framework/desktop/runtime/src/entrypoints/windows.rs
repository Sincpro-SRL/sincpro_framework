//! The windows of the program: the one that opens with it, and the ones its pages open.
#![allow(clippy::needless_pass_by_value)] // Tauri gives each function a handle of its own

use std::path::Path;

use tauri::webview::{
    DownloadEvent, NewWindowFeatures, NewWindowResponse, PageLoadEvent, PermissionResponse,
};
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

use crate::domain::installation::Installation;
use crate::entrypoints::screens::SCREENS_API;
use crate::infrastructure::log::Log;
use crate::infrastructure::whole_files::free_path;
use crate::services::screens::{self, WINDOW};
use crate::services::windows;

/// What a page finds in every window of the program.
const WINDOW_API: &str = include_str!("windows.js");
/// The longest text of a failure that is written.
const LONGEST: usize = 4_000;

type Window<'a> = WebviewWindowBuilder<'a, tauri::Wry, AppHandle>;

/// What failed in a page, for the report.
#[tauri::command]
pub fn desktop_log_failure(handle: AppHandle, failure: String) {
    let failure: String = failure.chars().take(LONGEST).collect();
    handle.state::<Log>().say(&format!("a page failed: {failure}"));
}

/// What every window has, for its pages to work as they do in a browser.
///
/// 1. What is dragged is of the page: Tauri would take it, and no row nor file would ever be dropped.
/// 2. What a page asks for is allowed. They are the screens of the program and no others, and no
///    program asks to paste or to save two files. What the system guards, as the microphone, it asks
///    for itself.
fn as_in_a_browser(window: Window<'_>) -> Window<'_> {
    window.disable_drag_drop_handler().on_permission_request(|_, _| PermissionResponse::Allow)
}

/// Tell the page which window it is in: to close it, or to print it, it has to say so.
fn tell_its_name(window: &WebviewWindow) {
    let name = format!("window.sincproWindowIs?.('{}')", window.label());
    if let Err(error) = window.eval(name) {
        window.state::<Log>().say(&format!("a window will neither print nor close: {error}"));
    }
}

/// On Linux a page opens a window only when a person clicks, unless it is told otherwise. The one the
/// customer sees opens by itself each morning.
#[cfg(target_os = "linux")]
fn let_its_page_open_others(window: &WebviewWindow) -> tauri::Result<()> {
    use webkit2gtk::{SettingsExt, WebViewExt};

    window.with_webview(|webview| {
        if let Some(settings) = webview.inner().settings() {
            settings.set_javascript_can_open_windows_automatically(true);
        }
    })
}

/// Where the person left it the last time.
fn put_where_it_was(window: &WebviewWindow) {
    if let Err(error) = windows::put_where_it_was(window) {
        window.state::<Log>().say(&format!("a window is not where it was: {error}"));
    }
}

/// A page opens another window — a receipt, what the customer sees. Ours is a window of the program;
/// one of outside goes to the person's browser.
fn open_another(
    handle: &AppHandle,
    address: &Url,
    features: NewWindowFeatures,
) -> NewWindowResponse<tauri::Wry> {
    if !screens::may_go_to(handle, address) {
        return NewWindowResponse::Deny;
    }
    let guarded = handle.clone();
    let blank = WebviewUrl::External(Url::parse("about:blank").expect("it is an address"));
    let window = WebviewWindowBuilder::new(handle, windows::label_for(address), blank);
    // On the other systems it has the scripts of the one that opened it.
    #[cfg(windows)]
    let window = window.initialization_script(WINDOW_API).initialization_script(SCREENS_API);
    let window = as_in_a_browser(window)
        .title(&handle.package_info().name)
        .window_features(features)
        .on_navigation(move |address| screens::may_go_to(&guarded, address))
        .on_page_load(|window, page| {
            if page.event() == PageLoadEvent::Finished {
                tell_its_name(&window);
            }
        })
        .build();
    match window {
        Ok(window) => {
            tell_its_name(&window); // one that its opener writes never loads
            put_where_it_was(&window);
            NewWindowResponse::Create { window }
        }
        Err(error) => {
            let said = format!("the window of a page did not open: {error}");
            handle.state::<Log>().say(&said);
            NewWindowResponse::Deny
        }
    }
}

/// A file the screens give goes to the person's downloads, beside the ones there are.
fn download_to(folder: &Path, log: &Log, event: DownloadEvent<'_>) -> bool {
    match event {
        DownloadEvent::Requested { destination, .. } => {
            let name = destination.file_name().unwrap_or_default().to_string_lossy();
            *destination = free_path(folder, &name);
            log.say(&format!("downloads {}", destination.display()));
        }
        DownloadEvent::Finished { success: false, .. } => {
            log.say("a download did not finish");
        }
        _ => {}
    }
    true
}

/// Open the window of the program, with the runtime's own page.
///
/// # Errors
/// When the system has no web view.
pub fn open_the_first(handle: &AppHandle, installation: &Installation) -> tauri::Result<()> {
    let (guarded, opener) = (handle.clone(), handle.clone());
    let downloads = handle.path().download_dir().unwrap_or(installation.data_folder.clone());
    let own_page = WebviewUrl::App("index.html".into());
    let window = as_in_a_browser(WebviewWindowBuilder::new(handle, WINDOW, own_page))
        .title(&handle.package_info().name)
        .zoom_hotkeys_enabled(true)
        .inner_size(1280.0, 800.0)
        .min_inner_size(640.0, 480.0)
        .prevent_overflow()
        .maximized(true)
        .data_directory(installation.browser())
        .initialization_script(WINDOW_API)
        .initialization_script(SCREENS_API)
        .on_navigation(move |address| screens::may_go_to(&guarded, address))
        .on_new_window(move |address, features| open_another(&opener, &address, features))
        .on_download(move |webview, event| {
            download_to(&downloads, &webview.app_handle().state::<Log>(), event)
        })
        .on_page_load(|window, page| {
            if page.event() == PageLoadEvent::Finished {
                tell_its_name(&window);
                screens::loaded(window.app_handle(), page.url());
            }
        })
        .build()?;
    put_where_it_was(&window);
    #[cfg(target_os = "linux")]
    let_its_page_open_others(&window)?;
    Ok(())
}
