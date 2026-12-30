//! The next version: looked for, offered, downloaded and stored, to be installed with no network.
//!
//! An update is an offer. When nobody answers, the program goes on and says nothing.

use std::sync::{Mutex, MutexGuard, PoisonError};
use std::thread;
use std::time::Duration;

use semver::Version;
use tauri::async_runtime::{Mutex as OneAtATime, block_on};
use tauri::{AppHandle, Manager};
use tauri_plugin_updater::Update;

use crate::adapters::packages::Packages;
use crate::adapters::published;
use crate::domain::contract::{BackendState, Channel, DownloadMode};
use crate::domain::error::RuntimeError;
use crate::domain::offer::{Offer, Stage};
use crate::domain::product::Product;
use crate::domain::releases::{Release, next_of};
use crate::infrastructure::log::Log;
use crate::services::backend;

const BETWEEN_LOOKS: Duration = Duration::from_hours(6);
const WITH_NO_ANSWER: Duration = Duration::from_mins(15);
const UNTIL_READY: Duration = Duration::from_secs(2);

#[derive(Default)]
struct InPlay {
    found: Option<Update>,
    offer: Option<Offer>,
}

/// What is known of the next version.
#[derive(Default)]
pub struct Updates {
    in_play: Mutex<InPlay>,
    one_at_a_time: OneAtATime<()>,
}

impl Updates {
    fn lock(&self) -> MutexGuard<'_, InPlay> {
        self.in_play.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

/// Change what is known of `version`, unless another one is offered since.
pub fn change_offer(handle: &AppHandle, version: &str, change: impl FnOnce(&mut Offer)) {
    let updates = handle.state::<Updates>();
    let mut in_play = updates.lock();
    if let Some(offer) =
        in_play.offer.as_mut().filter(|offer| offer.release.version == version)
    {
        change(offer);
    }
}

fn channel(handle: &AppHandle) -> Channel {
    match backend::state(handle) {
        BackendState::Ready { channel, .. } => channel,
        _ => Channel::default(),
    }
}

/// The version there is to offer, however far it is.
pub fn offer(handle: &AppHandle) -> Option<Offer> {
    handle.state::<Updates>().lock().offer.clone()
}

/// Offer again what was downloaded before the program was closed, and delete what is too old to go
/// back to.
pub fn remember(handle: &AppHandle) {
    let packages = handle.state::<Packages>();
    let running = &handle.package_info().version;
    packages.remove_old(running);
    let refused = packages.went_back_from();
    let mut versions = packages.versions();
    versions.retain(|version| !refused.contains(version));
    let next = next_of(running, &versions).and_then(|version| packages.read(&version).ok());
    if let Some((_, published)) = next {
        let updates = handle.state::<Updates>();
        updates.lock().offer = Some(Offer::new(&published, Stage::Downloaded));
    }
}

/// Ask for a newer version.
///
/// What the server answers is what is offered: a version that is no longer published is withdrawn,
/// with its package when it was downloaded.
///
/// # Errors
/// When nobody answers. What was offered stays.
pub async fn check(handle: &AppHandle) -> Result<Option<Release>, RuntimeError> {
    let Some(address) = handle.state::<Product>().updates.clone() else { return Ok(None) };
    let refused = handle.state::<Packages>().went_back_from();
    let found = published::newer(handle, &address, channel(handle), refused).await?;

    let packages = handle.state::<Packages>();
    let wanted = found.as_ref().and_then(|update| Version::parse(&update.version).ok());
    packages.withdraw(&handle.package_info().version, wanted.as_ref());
    let updates = handle.state::<Updates>();
    let mut in_play = updates.lock();
    let Some(update) = found else {
        (in_play.found, in_play.offer) = (None, None);
        return Ok(None);
    };
    let release = Release::read(&update.raw_json);
    let is_the_same = |offer: &Offer| offer.release.version == release.version;
    if !in_play.offer.as_ref().is_some_and(is_the_same) {
        in_play.offer = Some(Offer::new(&update.raw_json, Stage::Offered));
    }
    in_play.found = Some(update);
    Ok(Some(release))
}

async fn store(
    handle: &AppHandle,
    update: &Update,
    received: impl Fn(u8) + Sync,
) -> Result<(), RuntimeError> {
    let version = Version::parse(&update.version)
        .map_err(|error| RuntimeError::Failed(error.to_string()))?;
    let packages = handle.state::<Packages>();
    published::download(update, &packages.part(&version)?, received).await?;
    Ok(packages.store(&version, &update.raw_json)?)
}

/// Store the package of the version that runs, so a person can go back to it with no network. One
/// that was installed by hand has none here.
async fn store_this_version(handle: &AppHandle) -> Result<(), RuntimeError> {
    let running = &handle.package_info().version;
    if handle.state::<Packages>().has(running) {
        return Ok(());
    }
    let address = handle.state::<Product>().updates.clone().unwrap_or_default();
    match published::of_this_version(handle, &address).await? {
        Some(own) => store(handle, &own, |_| {}).await,
        None => Err(RuntimeError::NoAnswer(format!("{running} is not published"))),
    }
}

/// Download the version that was found, verify it and store it, with the one that runs beside it.
/// What was cut goes on from where it was. Asked twice, the second one waits for the first.
///
/// # Errors
/// When nothing was found, the network goes, or the package is not the one that was signed.
pub async fn download(handle: &AppHandle) -> Result<(), RuntimeError> {
    let updates = handle.state::<Updates>();
    let _one = updates.one_at_a_time.lock().await;
    let update = {
        let mut in_play = updates.lock();
        let found = in_play.found.clone();
        let offer = in_play.offer.as_mut().ok_or(RuntimeError::NothingToInstall)?;
        if matches!(offer.stage, Stage::Downloaded | Stage::WaitsForClose) {
            return Ok(());
        }
        let update = found.ok_or(RuntimeError::NothingToInstall)?;
        (offer.stage, offer.problem) = (Stage::Downloading, None);
        update
    };

    let log = handle.state::<Log>();
    let version = &update.version;
    let received =
        |hundredths| change_offer(handle, version, |offer| offer.received = hundredths);
    let stored = store(handle, &update, received).await;
    match &stored {
        Ok(()) => {
            if let Err(error) = store_this_version(handle).await {
                log.say(&format!("there will be no version to go back to: {error}"));
            }
            change_offer(handle, version, |offer| offer.stage = Stage::Downloaded);
            log.say(&format!("{version} was downloaded and verified"));
        }
        Err(error) => {
            log.say(&format!("{version} was not downloaded: {error}"));
            change_offer(handle, version, |offer| {
                (offer.stage, offer.problem) = (Stage::Offered, Some(error.code()));
            });
        }
    }
    stored
}

/// The version that can be installed now, with no network.
///
/// # Errors
/// When none is downloaded.
pub fn downloaded(handle: &AppHandle) -> Result<Version, RuntimeError> {
    let offer = offer(handle)
        .filter(|offer| matches!(offer.stage, Stage::Downloaded | Stage::WaitsForClose));
    offer
        .and_then(|offer| Version::parse(&offer.release.version).ok())
        .ok_or(RuntimeError::NothingToInstall)
}

/// Ask for a newer version, and download it when nobody has to be asked, or a person already said
/// yes and it was cut.
async fn look(handle: &AppHandle, mode: DownloadMode) -> Result<(), RuntimeError> {
    let found = check(handle).await.inspect_err(|error| {
        handle.state::<Log>().say(&format!("no news of other versions: {error}"));
    })?;
    let was_asked_for = found
        .and_then(|release| Version::parse(&release.version).ok())
        .is_some_and(|version| handle.state::<Packages>().begun().contains(&version));
    if was_asked_for || (mode == DownloadMode::Automatic && offer(handle).is_some()) {
        download(handle).await?;
    }
    Ok(())
}

/// Look for a newer version once the program is open, and some hours later: a till is not closed
/// for days. With no answer it looks again soon: a shop turns on its router with everything else, and
/// it takes longer. It ends with the program.
pub fn look_for_newer_ones(handle: &AppHandle) {
    loop {
        thread::sleep(UNTIL_READY);
        let BackendState::Ready { download: mode, .. } = backend::state(handle) else {
            continue;
        };
        let is_waiting =
            offer(handle).is_some_and(|offer| offer.stage == Stage::WaitsForClose);
        let looked = if is_waiting { Ok(()) } else { block_on(look(handle, mode)) };
        let was_cut = matches!(looked, Err(RuntimeError::NoAnswer(_)));
        thread::sleep(if was_cut { WITH_NO_ANSWER } else { BETWEEN_LOOKS });
    }
}
