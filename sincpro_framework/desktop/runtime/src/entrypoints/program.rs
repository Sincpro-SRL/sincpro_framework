//! The program: one window, the backend behind it, and what happens when a person closes it.

use std::env;
use std::error::Error;
use std::fs;
#[cfg(feature = "webdriver")]
use std::net::{Ipv4Addr, TcpListener};
use std::panic;
use std::path::PathBuf;
use std::thread;

use tauri::{App, AppHandle, Context, Manager, RunEvent, WindowEvent};

use crate::adapters::packages::Packages;
use crate::domain::contract::OpenedData;
use crate::domain::installation::Installation;
use crate::domain::product::Product;
#[cfg(target_os = "macos")]
use crate::entrypoints::menu;
use crate::entrypoints::{own_page, screens, windows};
use crate::infrastructure::log::Log;
use crate::services::backend::{self, Backend, Output};
use crate::services::replacement::{self, Replacement};
use crate::services::screens::{Screens, WINDOW};
use crate::services::updates::{self, Updates};
use crate::services::windows::remember;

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
    windows::open_the_first(&handle, &installation)?;
    thread::spawn(move || {
        replacement::wait_for_the_installer(&handle);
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
        .manage(Replacement::default())
        .invoke_handler(tauri::generate_handler![
            screens::desktop_state,
            screens::desktop_check,
            screens::desktop_download,
            screens::desktop_install_on_close,
            screens::desktop_install_now,
            screens::desktop_save_report,
            screens::desktop_choose_folder,
            screens::desktop_open_data_folder,
            screens::desktop_restart,
            windows::desktop_log_failure,
            own_page::desktop_page_state,
            own_page::desktop_try_again,
            own_page::desktop_open_copy,
            own_page::desktop_open_backup,
            own_page::desktop_choose_backup,
            own_page::desktop_install_again,
            own_page::desktop_go_back,
        ])
        .setup(open)
        .on_window_event(|window, event| match event {
            WindowEvent::CloseRequested { .. } => remember(window.app_handle()),
            WindowEvent::Destroyed if window.label() == WINDOW => window.app_handle().exit(0),
            _ => {}
        });

    #[cfg(target_os = "macos")]
    let builder = builder.menu(menu::of_the_program);

    let application = builder.build(context).expect("the window could not be opened");
    application.run(|handle, event| {
        if matches!(event, RunEvent::Exit) {
            remember(handle);
            replacement::install_when_closing(handle);
            backend::stop(handle);
        }
    });
}
