//! `windows.json`: where the person left each window.

use std::fs;
use std::io;
use std::path::Path;

use crate::domain::place::LeftWindow;
use crate::infrastructure::whole_files::write_whole;

/// What the file at `path` has; nothing the first day.
pub fn read(path: &Path) -> Vec<LeftWindow> {
    let written = fs::read(path).ok();
    written.and_then(|written| serde_json::from_slice(&written).ok()).unwrap_or_default()
}

/// Write it whole.
///
/// # Errors
/// When there is no room for it.
pub fn write(path: &Path, windows: &[LeftWindow]) -> io::Result<()> {
    write_whole(path, &serde_json::to_vec_pretty(windows)?)
}
