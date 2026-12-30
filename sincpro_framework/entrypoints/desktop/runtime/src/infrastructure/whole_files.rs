//! Files that are whole or are not there, wherever the power goes.

use std::fs::{self, OpenOptions};
use std::io;
use std::path::{Path, PathBuf};
use std::thread;
use std::time::{Duration, Instant};

const TIME_TO_LET_GO: Duration = Duration::from_secs(5);

fn put_in_place(part: &Path, path: &Path) -> io::Result<()> {
    OpenOptions::new().append(true).open(part)?.sync_all()?;
    fs::rename(part, path)
}

/// Give `part`, which is complete, the name of `path` in one step, once it is on the disk for real.
///
/// Windows refuses it while somebody else has one of them open, and an antivirus reads each file as
/// soon as it is written: it is waited for.
///
/// # Errors
/// When there is no such `part`, or the folder is not of this person.
pub fn take_the_name(part: &Path, path: &Path) -> io::Result<()> {
    let began = Instant::now();
    loop {
        match put_in_place(part, path) {
            Err(_) if cfg!(windows) && began.elapsed() < TIME_TO_LET_GO => {
                thread::sleep(Duration::from_millis(50));
            }
            ended => return ended,
        }
    }
}

/// Write `content` apart, and give it its name once it is whole.
///
/// # Errors
/// When the disk is full, or the folder is not of this person.
pub fn write_whole(path: &Path, content: &[u8]) -> io::Result<()> {
    let part = path.with_added_extension("part");
    fs::write(&part, content)?;
    take_the_name(&part, path)
}

/// Where a file called `name` can be written in `folder` over nothing: `sales (1).xlsx`, when there
/// is a `sales.xlsx`, as every browser does.
pub fn free_path(folder: &Path, name: &str) -> PathBuf {
    let wanted = Path::new(name);
    let stem = wanted.file_stem().unwrap_or_default().to_string_lossy();
    let ending = wanted.extension().map(|ending| format!(".{}", ending.to_string_lossy()));
    let ending = ending.unwrap_or_default();
    let numbered = (1..).map(|number| folder.join(format!("{stem} ({number}){ending}")));
    let mut candidates = std::iter::once(folder.join(name)).chain(numbered);
    candidates.find(|path| !path.exists()).unwrap_or_else(|| folder.join(name))
}

#[cfg(test)]
mod tests {
    use std::fs;

    use super::{free_path, write_whole};

    #[test]
    fn a_file_is_replaced_whole_and_a_downloaded_one_replaces_nothing() {
        let folder = std::env::temp_dir().join(format!("files{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(&folder).unwrap();
        for content in ["first", "second"] {
            write_whole(&folder.join("sales.xlsx"), content.as_bytes()).unwrap();
        }
        assert_eq!(fs::read_to_string(folder.join("sales.xlsx")).unwrap(), "second");
        assert_eq!(fs::read_dir(&folder).unwrap().count(), 1);

        assert_eq!(free_path(&folder, "sales.xlsx"), folder.join("sales (1).xlsx"));
        write_whole(&folder.join("sales (1).xlsx"), b"third").unwrap();
        assert_eq!(free_path(&folder, "sales.xlsx"), folder.join("sales (2).xlsx"));
        assert_eq!(free_path(&folder, "receipt"), folder.join("receipt"));
        fs::remove_dir_all(folder).unwrap();
    }

    #[cfg(windows)]
    #[test]
    fn a_file_that_an_antivirus_reads_is_replaced_once_it_ends() {
        use std::os::windows::fs::OpenOptionsExt;
        use std::thread;
        use std::time::Duration;

        const ONLY_TO_READ: u32 = 1;
        let file = std::env::temp_dir().join(format!("read{}", uuid::Uuid::new_v4()));
        write_whole(&file, b"first").unwrap();
        let mut options = fs::OpenOptions::new();
        let read = options.read(true).share_mode(ONLY_TO_READ).open(&file).unwrap();
        let reading = thread::spawn(move || {
            thread::sleep(Duration::from_millis(300));
            drop(read);
        });

        write_whole(&file, b"second").unwrap();

        reading.join().unwrap();
        assert_eq!(fs::read(&file).unwrap(), b"second");
        fs::remove_file(file).unwrap();
    }
}
