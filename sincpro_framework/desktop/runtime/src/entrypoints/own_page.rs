//! What the runtime's own page may ask, for the day the screens do not open.
#![allow(clippy::needless_pass_by_value)] // Tauri gives each function a handle of its own

use semver::Version;
use serde::Serialize;
use tauri::{AppHandle, Manager, WebviewWindow};

use crate::adapters::dialogs;
use crate::domain::contract::{BackendState, Failure, OpenedData};
use crate::domain::error::RuntimeError;
use crate::domain::offer::Offer;
use crate::domain::product::Product;
use crate::services::{backend, replacement, updates};

/// Everything the page shows.
#[derive(Serialize)]
pub struct PageState {
    product: String,
    version: String,
    backend: BackendState,
    installing: Option<String>,
    can_install_again: bool,
    previous: Option<Version>,
    update: Option<Offer>,
    looks_for_updates: bool,
}

/// How the start goes, and what a person can do about it.
#[tauri::command]
pub fn desktop_page_state(handle: AppHandle) -> PageState {
    let package = handle.package_info();
    PageState {
        product: package.name.clone(),
        version: package.version.to_string(),
        backend: backend::state(&handle),
        installing: replacement::installing(&handle),
        can_install_again: replacement::can_install_again(&handle),
        previous: replacement::previous(&handle),
        update: updates::offer(&handle),
        looks_for_updates: handle.state::<Product>().updates.is_some(),
    }
}

/// Start the backend again.
#[tauri::command(async)]
pub fn desktop_try_again(handle: AppHandle) {
    backend::start(&handle, OpenedData::AsItIs);
}

/// Start the backend on the data as it was before a later version changed it.
#[tauri::command(async)]
pub fn desktop_open_copy(handle: AppHandle) {
    backend::start(&handle, OpenedData::Copy);
}

/// Start the backend on the last backup, when it said where there is one.
#[tauri::command(async)]
pub fn desktop_open_backup(handle: AppHandle) {
    if let BackendState::Failed(Failure { backup: Some(backup), .. }) =
        backend::state(&handle)
    {
        backend::start(&handle, OpenedData::Backup(backup.file));
    }
}

/// Start the backend on the backup a person chooses; nothing when they choose none.
#[tauri::command]
pub async fn desktop_choose_backup(window: WebviewWindow) {
    if let Some(file) = dialogs::choose_file(&window, "zip").await {
        backend::start(window.app_handle(), OpenedData::Backup(file));
    }
}

/// Install this version once more, and open it.
///
/// # Errors
/// When its package is not here, or it could not be installed.
#[tauri::command(async)]
pub fn desktop_install_again(handle: AppHandle) -> Result<(), RuntimeError> {
    replacement::install_again(&handle)
}

/// Install the previous version, and open it.
///
/// # Errors
/// When there is none, or it could not be installed.
#[tauri::command(async)]
pub fn desktop_go_back(handle: AppHandle) -> Result<(), RuntimeError> {
    replacement::go_back(&handle)
}
