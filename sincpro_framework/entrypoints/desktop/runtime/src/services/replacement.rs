//! The program replaced: by the next version, by the previous one, or by itself once more when something
//! of it is missing. Its package is on the machine, so it needs no network.

use std::sync::{Mutex, MutexGuard, PoisonError};
use std::thread;
use std::time::Duration;

use semver::Version;
use tauri::{AppHandle, Manager};

use crate::adapters::installer::{Copied, copied};
use crate::adapters::packages::Packages;
use crate::adapters::{next_program, published};
use crate::domain::contract::OpenedData;
use crate::domain::error::RuntimeError;
use crate::domain::installation::Installation;
use crate::domain::offer::Stage;
use crate::domain::product::Product;
use crate::domain::releases::previous_of;
use crate::infrastructure::log::Log;
use crate::services::updates::{change_offer, downloaded, offer};
use crate::services::{backend, screens};

const UNTIL_COPIED: Duration = Duration::from_millis(250);

/// The version that is being installed, when there is one.
#[derive(Default)]
pub struct Replacement(Mutex<Option<String>>);

impl Replacement {
    fn lock(&self) -> MutexGuard<'_, Option<String>> {
        self.0.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

/// The version that is being installed.
pub fn installing(handle: &AppHandle) -> Option<String> {
    handle.state::<Replacement>().lock().clone()
}

/// The version to go back to with no network, when there is one.
pub fn previous(handle: &AppHandle) -> Option<Version> {
    previous_of(&handle.package_info().version, &handle.state::<Packages>().versions())
}

/// Whether the version that runs can be installed again with no network.
pub fn can_install_again(handle: &AppHandle) -> bool {
    handle.state::<Packages>().has(&handle.package_info().version)
}

/// Wait for the installer of this version, when a person opened the program before it ended.
pub fn wait_for_the_installer(handle: &AppHandle) {
    let being_installed = handle.state::<Installation>().being_installed();
    let is_at_work = || copied(&being_installed) == Copied::Going;
    if !is_at_work() {
        return;
    }
    let replacement = handle.state::<Replacement>();
    handle.state::<Log>().say("its installer is still at work: it is waited for");
    *replacement.lock() = Some(handle.package_info().version.to_string());
    while is_at_work() {
        thread::sleep(UNTIL_COPIED);
    }
    *replacement.lock() = None;
}

/// Replace the program by a stored one, with nothing of it running. A package that is not the one
/// that was signed will never be installed: it is deleted, and can be downloaded again.
fn install(
    handle: &AppHandle,
    version: &Version,
    opens_after: bool,
) -> Result<(), RuntimeError> {
    let address = handle.state::<Product>().updates.clone().unwrap_or_default();
    let packages = handle.state::<Packages>();
    let (package, published) = packages.read(version)?;
    backend::stop(handle);
    handle.state::<Log>().say(&format!("{version} is installed"));
    let ended = published::install(handle, &address, &package, published, opens_after);
    if matches!(ended, Err(RuntimeError::NotVerified(_))) {
        packages.remove(version);
        change_offer(handle, &version.to_string(), |offer| offer.stage = Stage::Offered);
    }
    ended
}

/// Close, replace the program by `version`, and open it again; on any problem, open the one there
/// was.
///
/// Asked twice it is done once. A person clicks twice, and Tauri asks again by another way for what
/// a page asked when that page is left before it was answered: here the page is always left.
fn replace(handle: &AppHandle, version: &Version) -> Result<(), RuntimeError> {
    let replacement = handle.state::<Replacement>();
    if replacement.lock().replace(version.to_string()).is_some() {
        return Ok(());
    }
    screens::show_own_page(handle);
    let Err(error) = install(handle, version, true) else {
        next_program::open(handle);
        return Ok(());
    };

    handle.state::<Log>().say(&format!("{version} was not installed: {error}"));
    *replacement.lock() = None;
    change_offer(handle, &version.to_string(), |offer| offer.problem = Some(error.code()));
    backend::start(handle, OpenedData::AsItIs);
    Err(error)
}

/// Install the downloaded version when the person closes the program.
///
/// # Errors
/// When none is downloaded.
pub fn install_on_close(handle: &AppHandle) -> Result<(), RuntimeError> {
    let version = downloaded(handle)?.to_string();
    change_offer(handle, &version, |offer| offer.stage = Stage::WaitsForClose);
    Ok(())
}

/// Install the downloaded version now, and open it.
///
/// # Errors
/// When none is downloaded, or it could not be installed: the program is the one there was.
pub fn install_now(handle: &AppHandle) -> Result<(), RuntimeError> {
    replace(handle, &downloaded(handle)?)
}

/// Install the version that waited for the person to close the program.
pub fn install_when_closing(handle: &AppHandle) {
    let waits = offer(handle).is_some_and(|offer| offer.stage == Stage::WaitsForClose);
    if !waits || installing(handle).is_some() {
        return;
    }
    if let Err(error) = downloaded(handle).and_then(|next| install(handle, &next, false)) {
        handle.state::<Log>().say(&format!("the update was not installed: {error}"));
    }
}

/// Install once more the version that runs, and open it: something of it is missing.
///
/// # Errors
/// When its package is not here, or it could not be installed.
pub fn install_again(handle: &AppHandle) -> Result<(), RuntimeError> {
    replace(handle, &handle.package_info().version)
}

/// Install the previous version, and open it. The one that runs is not offered again.
///
/// # Errors
/// When there is none, or it could not be installed.
pub fn go_back(handle: &AppHandle) -> Result<(), RuntimeError> {
    let version = previous(handle).ok_or(RuntimeError::NothingToInstall)?;
    handle.state::<Packages>().go_back_from(&handle.package_info().version)?;
    replace(handle, &version)
}
