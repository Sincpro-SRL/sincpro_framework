//! The program: one window, the backend behind it, and what happens when a person closes it.

use std::env;
use std::error::Error;
use std::fs;
#[cfg(feature = "webdriver")]
use std::net::{Ipv4Addr, TcpListener};
use std::panic;
use std::path::{Path, PathBuf};
use std::thread;

use tauri::webview::{DownloadEvent, NewWindowResponse, PageLoadEvent, PermissionResponse};
use tauri::{
    App, AppHandle, Context, Manager, RunEvent, Url, WebviewUrl, WebviewWindow,
    WebviewWindowBuilder,
};
use uuid::Uuid;

use crate::adapters::packages::Packages;
use crate::domain::contract::OpenedData;
use crate::domain::installation::Installation;
use crate::domain::product::Product;
#[cfg(target_os = "macos")]
use crate::entrypoints::menu;
use crate::entrypoints::{own_page, screens as screens_api};
use crate::infrastructure::log::Log;
use crate::infrastructure::whole_files::free_path;
use crate::services::backend::{self, Backend, Output};
use crate::services::screens::{self, Screens, WINDOW};
use crate::services::updates::{self, Updates};

/// The variable that says another folder for the data, the same one the backend reads.
const DATA_FOLDER: &str = "SINCPRO_DESKTOP_DATA_FOLDER";

fn program_folder(application: &App) -> tauri::Result<PathBuf> {
    // The window a test drives is beside the program that was packed, and not around it.
    #[cfg(feature = "webdriver")]
    if let Some(folder) = env::var_os("SINCPRO_DESKTOP_PROGRAM_FOLDER") {
        return Ok(PathBuf::from(folder));
    }
    application.path().resource_dir()
}

fn this_installation(application: &App) -> tauri::Result<Installation> {
    let data_folder = match env::var_os(DATA_FOLDER) {
        Some(folder) => PathBuf::from(folder),
        None => application.path().app_local_data_dir()?,
    };
    Ok(Installation { program_folder: program_folder(application)?, data_folder })
}

type Window<'a> = WebviewWindowBuilder<'a, tauri::Wry, AppHandle>;

/// What every window has, for its pages to work as they do in a browser.
///
/// 1. What is dragged is of the page: Tauri would take it, and no row nor file would ever be dropped.
/// 2. What a page asks for is allowed. They are the screens of the program and no others, and no
///    program asks to paste or to save two files. What the system guards, as the microphone, it asks
///    for itself.
fn as_in_a_browser(window: Window<'_>) -> Window<'_> {
    window.disable_drag_drop_handler().on_permission_request(|_, _| PermissionResponse::Allow)
}

/// On macOS a window that a page opened speaks to the runtime as the one that opened it, and
/// `window.print()` would print that one: it says which one it is.
fn print_itself(window: &WebviewWindow) {
    let label = window.label();
    let print = format!(
        "window.print = () =>
            window.__TAURI_INTERNALS__.invoke('plugin:webview|print', {{ label: '{label}' }});"
    );
    if let Err(error) = window.eval(print) {
        window.state::<Log>().say(&format!("a window of a page will not print: {error}"));
    }
}

/// A page opens another window — a receipt, a report. Ours is a window of the program; one of
/// outside goes to the person's browser.
fn open_another_window(
    handle: &AppHandle,
    address: &Url,
    features: tauri::webview::NewWindowFeatures,
) -> NewWindowResponse<tauri::Wry> {
    if !screens::may_go_to(handle, address) {
        return NewWindowResponse::Deny;
    }
    let guarded = handle.clone();
    let blank = WebviewUrl::External(Url::parse("about:blank").expect("it is an address"));
    let label = format!("page-{}", Uuid::new_v4());
    let window = as_in_a_browser(WebviewWindowBuilder::new(handle, label, blank))
        .title(&handle.package_info().name)
        .window_features(features)
        .on_navigation(move |address| screens::may_go_to(&guarded, address))
        .on_page_load(|window, page| {
            if cfg!(target_os = "macos") && page.event() == PageLoadEvent::Finished {
                print_itself(&window);
            }
        })
        .build();
    match window {
        Ok(window) => NewWindowResponse::Create { window },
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

fn open_window(handle: &AppHandle, installation: &Installation) -> tauri::Result<()> {
    let (guarded, opener) = (handle.clone(), handle.clone());
    let downloads = handle.path().download_dir().unwrap_or(installation.data_folder.clone());
    let own_page = WebviewUrl::App("index.html".into());
    as_in_a_browser(WebviewWindowBuilder::new(handle, WINDOW, own_page))
        .title(&handle.package_info().name)
        .zoom_hotkeys_enabled(true)
        .inner_size(1280.0, 800.0)
        .min_inner_size(640.0, 480.0)
        .prevent_overflow()
        .maximized(true)
        .data_directory(installation.browser())
        .initialization_script(screens_api::SCREENS_API)
        .on_navigation(move |address| screens::may_go_to(&guarded, address))
        .on_new_window(move |address, features| {
            open_another_window(&opener, &address, features)
        })
        .on_download(move |webview, event| {
            download_to(&downloads, &webview.app_handle().state::<Log>(), event)
        })
        .on_page_load(|window, page| {
            if page.event() == PageLoadEvent::Finished {
                screens::loaded(window.app_handle(), page.url());
            }
        })
        .build()?;
    Ok(())
}

/// What stops a part of the runtime is a mistake of ours: a report has to have it.
fn log_every_panic(handle: AppHandle) {
    let written_before = panic::take_hook();
    panic::set_hook(Box::new(move |panicked| {
        handle.state::<Log>().say(&panicked.to_string());
        written_before(panicked);
    }));
}

/// Let a test drive the window, on a port of its own, and say which one in the log: after an update the
/// new program opens before the one that installed it has ended, and has its port.
#[cfg(feature = "webdriver")]
fn let_a_test_drive(handle: &AppHandle) -> Result<(), Box<dyn Error>> {
    let port = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))?.local_addr()?.port();
    handle.plugin(tauri_plugin_wdio_webdriver::init_with_port(port))?;
    handle.state::<Log>().say(&format!("a test drives it on {port}"));
    Ok(())
}

fn open(application: &mut App) -> Result<(), Box<dyn Error>> {
    let handle = application.handle().clone();
    let installation = this_installation(application)?;
    fs::create_dir_all(&installation.data_folder)?;
    let log = Log::new(installation.logs().join("window.log"));
    log.say(&format!(
        "{} {} opens",
        handle.package_info().name,
        handle.package_info().version
    ));
    handle.manage(log);
    log_every_panic(handle.clone());
    handle.manage(Output(Log::new(installation.logs().join("output.log"))));
    handle.manage(Packages::new(installation.packages()));
    handle.manage(installation.clone());

    updates::remember(&handle);
    #[cfg(feature = "webdriver")]
    let_a_test_drive(&handle)?;
    open_window(&handle, &installation)?;
    thread::spawn(move || {
        updates::wait_for_the_installer(&handle);
        backend::start(&handle, OpenedData::AsItIs);
        updates::look_for_newer_ones(&handle);
    });
    Ok(())
}

/// The program was opened again: show the window there is.
fn show(handle: &AppHandle) {
    if let Some(window) = handle.get_webview_window(WINDOW) {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

/// Run the program until the person closes it.
///
/// # Panics
/// When the system has no web view, or its configuration is not the one `build` writes.
pub fn run(context: Context) {
    let builder = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|handle, _, _| show(handle)))
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(Product::of_this_window())
        .manage(Screens::default())
        .manage(Backend::default())
        .manage(Updates::default())
        .invoke_handler(tauri::generate_handler![
            screens_api::desktop_state,
            screens_api::desktop_check,
            screens_api::desktop_download,
            screens_api::desktop_install_on_close,
            screens_api::desktop_install_now,
            screens_api::desktop_save_report,
            screens_api::desktop_choose_folder,
            screens_api::desktop_open_data_folder,
            screens_api::desktop_restart,
            own_page::desktop_page_state,
            own_page::desktop_try_again,
            own_page::desktop_open_copy,
            own_page::desktop_open_backup,
            own_page::desktop_choose_backup,
            own_page::desktop_install_again,
            own_page::desktop_go_back,
        ])
        .setup(open)
        .on_window_event(|window, event| {
            if window.label() == WINDOW && matches!(event, tauri::WindowEvent::Destroyed) {
                window.app_handle().exit(0);
            }
        });

    #[cfg(target_os = "macos")]
    let builder = builder.menu(menu::of_the_program);

    let application = builder.build(context).expect("the window could not be opened");
    application.run(|handle, event| {
        if matches!(event, RunEvent::Exit) {
            updates::install_when_closing(handle);
            backend::stop(handle);
        }
    });
}
