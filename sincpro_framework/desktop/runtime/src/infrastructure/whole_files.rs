//! Files that are whole or are not there, wherever the power goes.

use std::fs::{self, File};
use std::io::{self, Write};
use std::path::{Path, PathBuf};

/// Write `content` apart, on the disk for real, and give it its name in one step.
///
/// # Errors
/// When the disk is full, or the folder is not of this person.
pub fn write_whole(path: &Path, content: &[u8]) -> io::Result<()> {
    let part = path.with_added_extension("part");
    let mut writing = File::create(&part)?;
    writing.write_all(content)?;
    writing.sync_all()?;
    fs::rename(part, path)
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
}
