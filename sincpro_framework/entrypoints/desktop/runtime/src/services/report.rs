//! The report a person sends when something goes wrong.

use std::path::PathBuf;

use serde_json::json;
use tauri::{AppHandle, Manager};
use time::OffsetDateTime;
use time::macros::format_description;

use crate::adapters::report;
use crate::domain::error::RuntimeError;
use crate::domain::installation::Installation;
use crate::infrastructure::log::Log;
use crate::services::backend;

/// Save the logs, the version and the system in the person's downloads. Where it is.
///
/// # Errors
/// When there is no room for it.
pub fn save(handle: &AppHandle) -> Result<PathBuf, RuntimeError> {
    let installation = handle.state::<Installation>();
    let package = handle.package_info();
    let system = os_info::get();
    let facts = json!({
        "product": package.name,
        "version": package.version.to_string(),
        "system": format!("{system}"),
        "architecture": std::env::consts::ARCH,
        "backend": backend::state(handle),
    });
    let moment = OffsetDateTime::now_utc()
        .format(format_description!("[year]-[month]-[day] [hour][minute][second]"))
        .unwrap_or_default();
    let name = format!("{} {} report {moment}", package.name, package.version);
    let folder = handle.path().download_dir().unwrap_or(installation.data_folder.clone());
    let saved = report::save(&folder, &name, &installation.logs(), &facts)?;
    handle.state::<Log>().say(&format!("a report was saved in {}", saved.display()));
    Ok(saved)
}
