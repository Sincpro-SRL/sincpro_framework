//! What the runtime writes: a file that never passes a size, with the one before it beside.

use std::fs::{self, File, OpenOptions};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde_json::json;
use time::OffsetDateTime;
use time::format_description::well_known::Rfc3339;

const LARGEST: u64 = 1_000_000;

struct Written {
    file: File,
    size: u64,
}

/// One file of the folder of the logs.
pub struct Log {
    path: PathBuf,
    written: Mutex<Option<Written>>,
}

impl Log {
    /// The file at `path`, made with the first line.
    pub fn new(path: PathBuf) -> Self {
        Self { path, written: Mutex::new(None) }
    }

    fn open(path: &Path) -> io::Result<Written> {
        if let Some(folder) = path.parent() {
            fs::create_dir_all(folder)?;
        }
        let file = OpenOptions::new().create(true).append(true).open(path)?;
        let size = file.metadata()?.len();
        Ok(Written { file, size })
    }

    fn append(&self, line: &[u8]) -> io::Result<()> {
        let mut written =
            self.written.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
        if written.as_ref().is_some_and(|written| written.size > LARGEST) {
            *written = None;
            fs::rename(&self.path, self.path.with_added_extension("1"))?;
        }
        let open = match written.take() {
            Some(open) => written.insert(open),
            None => written.insert(Self::open(&self.path)?),
        };
        open.file.write_all(line)?;
        open.size += line.len() as u64;
        Ok(())
    }

    /// One line as it comes. A log that cannot be written stops nothing.
    pub fn write_line(&self, line: &[u8]) {
        let _ = self.append(&[line, b"\n"].concat());
    }

    /// One event of the runtime, as the lines of the backend are.
    pub fn say(&self, event: &str) {
        let now = OffsetDateTime::now_utc().format(&Rfc3339).unwrap_or_default();
        let line = json!({ "app_name": "window", "event": event, "timestamp": now });
        self.write_line(line.to_string().as_bytes());
    }
}

#[cfg(test)]
mod tests {
    use std::fs;

    use super::{LARGEST, Log};

    #[test]
    fn a_log_never_passes_its_size_and_the_one_before_stays() {
        let folder = std::env::temp_dir().join(format!("log{}", uuid::Uuid::new_v4()));
        let log = Log::new(folder.join("window.log"));
        let line = vec![b'a'; 300_000];
        for _ in 0..9 {
            log.write_line(&line);
        }
        let size = |name: &str| fs::metadata(folder.join(name)).unwrap().len();
        assert!(size("window.log") <= LARGEST + 300_001);
        assert!(size("window.log.1") > LARGEST);
        assert_eq!(fs::read_dir(&folder).unwrap().count(), 2);
        fs::remove_dir_all(folder).unwrap();
    }
}
