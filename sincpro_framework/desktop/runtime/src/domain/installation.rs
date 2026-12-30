//! Where everything of a product is on one machine.

use std::env::consts::EXE_SUFFIX;
use std::path::PathBuf;

/// The program, which every version replaces whole, and the data, which nobody deletes.
#[derive(Clone, Debug)]
pub struct Installation {
    /// With `backend/`, `web/` and `programs/` inside.
    pub program_folder: PathBuf,
    /// The same one the backend works in.
    pub data_folder: PathBuf,
}

impl Installation {
    /// The executable of the backend, called `name`.
    pub fn backend(&self, name: &str) -> PathBuf {
        self.program_folder.join("backend").join(format!("{name}{EXE_SUFFIX}"))
    }

    /// What the installer of Windows holds while it copies the program.
    pub fn being_installed(&self) -> PathBuf {
        self.program_folder.join("being_installed")
    }

    /// Where the runtime and the backend write what happens.
    pub fn logs(&self) -> PathBuf {
        self.data_folder.join("logs")
    }

    /// The next program and the previous one.
    pub fn packages(&self) -> PathBuf {
        self.data_folder.join("packages")
    }

    /// Where each window was the last time.
    pub fn windows(&self) -> PathBuf {
        self.data_folder.join("windows.json")
    }

    /// What the screens save in their browser, where the system lets it be chosen.
    pub fn browser(&self) -> PathBuf {
        self.data_folder.join("browser")
    }
}
