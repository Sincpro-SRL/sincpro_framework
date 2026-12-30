//! The next version and the previous one: found, downloaded, installed, and gone back to.
//!
//! An update is an offer. When nobody answers, the program goes on and says nothing.

use std::sync::{Mutex, MutexGuard, PoisonError};
use std::thread;
use std::time::Duration;

use semver::Version;
use serde::Serialize;
use serde_json::Value;
use tauri::async_runtime::{Mutex as OneAtATime, block_on};
use tauri::{AppHandle, Manager};
use tauri_plugin_updater::Update;

use crate::adapters::installer::{Copied, copied};
use crate::adapters::packages::Packages;
use crate::adapters::{next_program, published};
use crate::domain::contract::{BackendState, Channel, DownloadMode, OpenedData};
use crate::domain::error::RuntimeError;
use crate::domain::installation::Installation;
use crate::domain::product::Product;
use crate::domain::releases::{Release, next_of, previous_of};
use crate::infrastructure::log::Log;
use crate::services::{backend, screens};

const BETWEEN_LOOKS: Duration = Duration::from_hours(6);
const WITH_NO_ANSWER: Duration = Duration::from_mins(15);
const UNTIL_READY: Duration = Duration::from_secs(2);
const UNTIL_COPIED: Duration = Duration::from_millis(250);

/// How far an offered version is.
#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Stage {
    /// Somebody has to say whether to download it.
    Offered,
    /// On its way.
    Downloading,
    /// Verified and stored: installing it needs no network.
    Downloaded,
    /// It is installed when the person closes the program.
    WaitsForClose,
}

/// A version above the one that runs.
#[derive(Clone, Debug, Serialize)]
pub struct Offer {
    /// Which one, and what is new in it.
    #[serde(flatten)]
    pub release: Release,
    /// How far it is.
    pub stage: Stage,
    /// How much of it there is, in hundredths.
    pub received: u8,
    /// The code of what went wrong the last time it was downloaded or installed.
    pub problem: Option<&'static str>,
}

impl Offer {
    fn new(published: &Value, stage: Stage) -> Self {
        Self { release: Release::read(published), stage, received: 0, problem: None }
    }
}

#[derive(Default)]
struct InPlay {
    found: Option<Update>,
    offer: Option<Offer>,
    installing: Option<String>,
}

/// What is known of the other versions.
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
fn change_offer(handle: &AppHandle, version: &str, change: impl FnOnce(&mut Offer)) {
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

/// The version to go back to with no network, when there is one.
pub fn previous(handle: &AppHandle) -> Option<Version> {
    previous_of(&handle.package_info().version, &handle.state::<Packages>().versions())
}

/// Whether the version that runs can be installed again with no network.
pub fn can_install_again(handle: &AppHandle) -> bool {
    handle.state::<Packages>().versions().contains(&handle.package_info().version)
}

/// The version that is being installed.
pub fn installing(handle: &AppHandle) -> Option<String> {
    handle.state::<Updates>().lock().installing.clone()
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

/// Wait for the installer of this version, when a person opened the program before it ended.
pub fn wait_for_the_installer(handle: &AppHandle) {
    let being_installed = handle.state::<Installation>().being_installed();
    let is_at_work = || copied(&being_installed) == Copied::Going;
    if !is_at_work() {
        return;
    }
    let updates = handle.state::<Updates>();
    handle.state::<Log>().say("its installer is still at work: it is waited for");
    updates.lock().installing = Some(handle.package_info().version.to_string());
    while is_at_work() {
        thread::sleep(UNTIL_COPIED);
    }
    updates.lock().installing = None;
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
    if can_install_again(handle) {
        return Ok(());
    }
    let running = &handle.package_info().version;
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

fn downloaded(handle: &AppHandle) -> Result<Version, RuntimeError> {
    let offer = offer(handle)
        .filter(|offer| matches!(offer.stage, Stage::Downloaded | Stage::WaitsForClose));
    offer
        .and_then(|offer| Version::parse(&offer.release.version).ok())
        .ok_or(RuntimeError::NothingToInstall)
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
    let updates = handle.state::<Updates>();
    if updates.lock().installing.replace(version.to_string()).is_some() {
        return Ok(());
    }
    screens::show_own_page(handle);
    let Err(error) = install(handle, version, true) else {
        next_program::open(handle);
        return Ok(());
    };

    handle.state::<Log>().say(&format!("{version} was not installed: {error}"));
    updates.lock().installing = None;
    change_offer(handle, &version.to_string(), |offer| offer.problem = Some(error.code()));
    backend::start(handle, OpenedData::AsItIs);
    Err(error)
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
