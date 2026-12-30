//! What the installer of Windows says of its work: `being_installed`, beside the program.
//!
//! It copies the program file by file, and nothing stops a person from opening it meanwhile. So it
//! holds that file until it ends, and writes in it that the program is whole before it lets it go.
//! `installer/hooks.nsh` does it. The other systems replace the program in one step and have no such
//! file.

use std::fs::OpenOptions;
use std::io::Read;
use std::path::Path;

const WHOLE: &str = "whole";
/// The number of Windows for a file another program holds.
const HELD_BY_ANOTHER: i32 = 32;

/// How much of the program is there.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Copied {
    /// All of it.
    Whole,
    /// Some of it: the installer is at work.
    Going,
    /// Some of it, and nobody is at work: the power went, or somebody ended the installer.
    Half,
}

/// How much of the program is there, by the file its installer holds. One that cannot be read for
/// any other reason stops nobody.
pub fn copied(being_installed: &Path) -> Copied {
    let mut written = String::new();
    let read = OpenOptions::new()
        .read(true)
        .write(true)
        .open(being_installed)
        .and_then(|mut file| file.read_to_string(&mut written));
    match read {
        Ok(_) if written != WHOLE => Copied::Half,
        Err(error) if error.raw_os_error() == Some(HELD_BY_ANOTHER) => Copied::Going,
        _ => Copied::Whole,
    }
}

#[cfg(test)]
mod tests {
    use std::fs;

    use super::{Copied, copied};

    #[test]
    fn a_program_is_whole_when_its_installer_said_so_or_there_was_none() {
        let file = std::env::temp_dir().join(format!("installed{}", uuid::Uuid::new_v4()));
        assert_eq!(copied(&file), Copied::Whole);
        fs::write(&file, "").unwrap();
        assert_eq!(copied(&file), Copied::Half);
        fs::write(&file, "whole").unwrap();
        assert_eq!(copied(&file), Copied::Whole);
        fs::remove_file(file).unwrap();
    }

    #[cfg(windows)]
    #[test]
    fn the_installer_is_at_work_while_it_holds_the_file() {
        use std::os::windows::fs::OpenOptionsExt;

        let file = std::env::temp_dir().join(format!("installed{}", uuid::Uuid::new_v4()));
        let others_may_read = 1;
        let held = fs::OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(true)
            .share_mode(others_may_read)
            .open(&file)
            .unwrap();
        assert_eq!(copied(&file), Copied::Going);
        drop(held);
        assert_eq!(copied(&file), Copied::Half);
        fs::remove_file(file).unwrap();
    }
}
