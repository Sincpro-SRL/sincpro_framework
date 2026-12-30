//! The published versions: asked, downloaded, verified and installed with Tauri's updater.

use std::fs;
use std::path::Path;
use std::time::Duration;

use semver::Version;
use serde_json::Value;
use tauri::{AppHandle, Url};
use tauri_plugin_updater::{Error, Update, UpdaterExt};

use crate::adapters::download;
use crate::domain::contract::Channel;
use crate::domain::error::RuntimeError;
use crate::domain::releases::{MinimumSystem, is_enough};

const TIME_TO_ANSWER: Duration = Duration::from_secs(20);

impl From<Error> for RuntimeError {
    fn from(error: Error) -> Self {
        let message = error.to_string();
        match error {
            Error::Minisign(_) | Error::Base64(_) | Error::SignatureUtf8(_) => {
                Self::NotVerified(message)
            }
            Error::Reqwest(_) | Error::Network(_) | Error::ReleaseNotFound => {
                Self::NoAnswer(message)
            }
            _ => Self::Failed(message),
        }
    }
}

fn opens_here(published: &Value) -> bool {
    let minimum = serde_json::from_value(published["minimum_system"].clone());
    let minimum: MinimumSystem = minimum.unwrap_or_default();
    let needed = if cfg!(windows) { minimum.windows } else { minimum.macos };
    cfg!(target_os = "linux")
        || is_enough(&os_info::get().version().to_string(), needed.as_deref())
}

async fn asked(
    handle: &AppHandle,
    file: &str,
    is_wanted: impl Fn(&Version) -> bool + Send + Sync + 'static,
) -> Result<Option<Update>, RuntimeError> {
    let file: Url = file.parse().map_err(|error| RuntimeError::Failed(format!("{error}")))?;
    let updater = handle
        .updater_builder()
        .endpoints(vec![file])?
        .timeout(TIME_TO_ANSWER)
        .version_comparator(move |_, release| is_wanted(&release.version))
        .build()?;
    Ok(updater.check().await?.filter(|update| opens_here(&update.raw_json)))
}

/// The version `channel` offers this machine: above the one that runs, not one of `refused`, and
/// for a system as old as this one.
///
/// # Errors
/// When nobody answers.
pub async fn newer(
    handle: &AppHandle,
    address: &str,
    channel: Channel,
    refused: Vec<Version>,
) -> Result<Option<Update>, RuntimeError> {
    let name = match channel {
        Channel::Stable => "stable",
        Channel::Beta => "beta",
    };
    let running = handle.package_info().version.clone();
    let is_wanted = move |version: &Version| *version > running && !refused.contains(version);
    asked(handle, &format!("{address}/channels/{name}.json"), is_wanted).await
}

/// The package of the version that runs, for the day a person goes back to it.
///
/// # Errors
/// When nobody answers.
pub async fn of_this_version(
    handle: &AppHandle,
    address: &str,
) -> Result<Option<Update>, RuntimeError> {
    let running = handle.package_info().version.clone();
    let file = format!("{address}/{running}/release.json");
    asked(handle, &file, move |version| *version == running).await
}

async fn received_and_verified(
    update: &Update,
    part: &Path,
    received: impl Fn(u8) + Sync,
) -> Result<(), RuntimeError> {
    download::from_where_it_was(&update.download_url, part, received).await?;
    Ok(update.verify(&fs::read(part)?)?)
}

/// Its package in `part`, whole and with its signature verified; `received` hears how much there
/// is, in hundredths.
///
/// # Errors
/// When the network goes: what there is stays in `part`, for the next time. When the disk is full,
/// or the package is not the one that was signed, nothing stays.
pub async fn download(
    update: &Update,
    part: &Path,
    received: impl Fn(u8) + Sync,
) -> Result<(), RuntimeError> {
    let ended = received_and_verified(update, part, received).await;
    if !matches!(ended, Ok(()) | Err(RuntimeError::NoAnswer(_))) {
        let _ = fs::remove_file(part);
    }
    ended
}

/// Install a stored package, with its signature verified again and no network.
///
/// On Windows it does not return: the installer takes the place of this process, and opens the new
/// program when `opens_after`.
///
/// # Errors
/// When the package was altered, or the system does not let it. The program is the one there was.
pub fn install(
    handle: &AppHandle,
    address: &str,
    package: &[u8],
    published: Value,
    opens_after: bool,
) -> Result<(), RuntimeError> {
    // Nobody is asked, and yet the updater is not made without an address.
    let address: Url =
        address.parse().map_err(|error| RuntimeError::Failed(format!("{error}")))?;
    let updater = handle
        .updater_builder()
        .endpoints(vec![address])?
        .version_comparator(|_, _| true)
        .build()?;
    let update = updater.restore_update(published)?.ok_or(RuntimeError::NothingToInstall)?;
    update.restart_after_install(opens_after).install(package)?;
    Ok(())
}
