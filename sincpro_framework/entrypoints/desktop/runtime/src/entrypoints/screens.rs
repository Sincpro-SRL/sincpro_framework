//! What the screens of the product may ask: `window.sincproDesktop`.
#![allow(clippy::needless_pass_by_value)] // Tauri gives each function a handle of its own

use std::path::PathBuf;

use serde::Serialize;
use tauri::{AppHandle, Manager, WebviewWindow};

use crate::adapters::dialogs;
use crate::domain::contract::{BackendState, Channel};
use crate::domain::error::RuntimeError;
use crate::domain::installation::Installation;
use crate::domain::offer::Offer;
use crate::domain::releases::Release;
use crate::infrastructure::log::Log;
use crate::services::{backend, replacement, report, updates};

/// The object the pages of the backend find in their window.
pub const SCREENS_API: &str = include_str!("screens.js");

/// What the program is, for a screen that shows it.
#[derive(Serialize)]
pub struct State {
    version: String,
    channel: Channel,
    update: Option<Offer>,
}

/// The version of the program, its channel, and the version there is to install.
#[tauri::command]
pub fn desktop_state(handle: AppHandle) -> State {
    let channel = match backend::state(&handle) {
        BackendState::Ready { channel, .. } => channel,
        _ => Channel::default(),
    };
    State {
        version: handle.package_info().version.to_string(),
        channel,
        update: updates::offer(&handle),
    }
}

/// Look for a newer version; `null` when this one is the last.
///
/// # Errors
/// When nobody answers.
#[tauri::command]
pub async fn desktop_check(handle: AppHandle) -> Result<Option<Release>, RuntimeError> {
    updates::check(&handle).await
}

/// Download the version that was found; it answers once it is verified and stored.
///
/// # Errors
/// When nothing was found, the network goes, or the package is not the one that was signed.
#[tauri::command]
pub async fn desktop_download(handle: AppHandle) -> Result<(), RuntimeError> {
    updates::download(&handle).await
}

/// Install the downloaded version when the person closes the program.
///
/// # Errors
/// When none is downloaded.
#[tauri::command]
pub fn desktop_install_on_close(handle: AppHandle) -> Result<(), RuntimeError> {
    replacement::install_on_close(&handle)
}

/// Close, install the downloaded version, and open it.
///
/// # Errors
/// When none is downloaded, or it could not be installed.
#[tauri::command(async)]
pub fn desktop_install_now(handle: AppHandle) -> Result<(), RuntimeError> {
    replacement::install_now(&handle)
}

/// Save the logs, the version and the system in the person's downloads; answers where.
///
/// # Errors
/// When there is no room for it.
#[tauri::command(async)]
pub fn desktop_save_report(handle: AppHandle) -> Result<PathBuf, RuntimeError> {
    report::save(&handle)
}

/// The folder a person chooses in the window of the system: a page of the web only learns the name of
/// one. `null` when they close it.
#[tauri::command]
pub async fn desktop_choose_folder(window: WebviewWindow) -> Option<PathBuf> {
    dialogs::choose_folder(&window).await
}

/// Show the folder of the data, with `desktop.yml` in it, in the Finder or the Explorer.
///
/// # Errors
/// When the system has nothing that shows folders.
#[tauri::command(async)]
pub fn desktop_open_data_folder(handle: AppHandle) -> Result<(), RuntimeError> {
    let folder = &handle.state::<Installation>().data_folder;
    handle.state::<Log>().say(&format!("shows {}", folder.display()));
    Ok(open::that_detached(folder)?)
}

/// Close the backend and open the program again, from its first screen: what a person restored is its
/// data then.
#[tauri::command(async)]
pub fn desktop_restart(handle: AppHandle) {
    backend::restart(&handle);
}
