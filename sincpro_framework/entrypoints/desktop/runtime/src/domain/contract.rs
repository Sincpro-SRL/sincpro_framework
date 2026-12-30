//! What the runtime and the backend say to each other: one JSON per line, on the standard streams
//! of the backend.
//!
//! Both travel in one package, so they always have the same version and nothing is negotiated.
//! `tests/contract.json` holds an example of every line, which the tests of Python read too.

use std::path::PathBuf;

use serde::{Deserialize, Serialize};

/// The number of this contract, in the first line of the backend.
pub const CONTRACT: u32 = 1;

/// The one line the backend is started with.
#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
pub struct Launch {
    /// `CONTRACT`.
    pub contract: u32,
    /// What the API of this start asks for.
    pub key: String,
    /// Where the program is installed.
    pub program_folder: PathBuf,
    /// Where the data of the customer is.
    pub data_folder: PathBuf,
    /// Open the data as it was before a later version changed it.
    pub use_copy: bool,
    /// The backup to open instead of the data.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub restore: Option<PathBuf>,
}

/// Which data a start opens.
#[derive(Clone, Debug, Default, PartialEq)]
pub enum OpenedData {
    /// The one there is.
    #[default]
    AsItIs,
    /// As it was before a later version changed it.
    Copy,
    /// The one of this backup.
    Backup(PathBuf),
}

/// Which published versions an installation is offered: the file it reads.
#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Channel {
    /// What was released.
    #[default]
    Stable,
    /// What is about to be.
    Beta,
}

/// What is done with a new version when one is found.
#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum DownloadMode {
    /// Nothing, until the person says so.
    #[default]
    Ask,
    /// Downloaded at once.
    Automatic,
}

/// Why the backend did not start.
#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
#[allow(missing_docs)] // each is explained in `sincpro_framework.entrypoints.desktop.core.domain.contract`
pub enum FailureCode {
    ConfigurationInvalid,
    MigrationFailed,
    DataIsNewer,
    DataIsDamaged,
    DiskIsFull,
    BackupRefused,
    InstallationUnfinished,
    CouldNotStart,
}

/// The last backup of this installation, when its disk is connected.
#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
pub struct BackupAtHand {
    /// Where it is.
    pub file: PathBuf,
    /// How the data was then: the page writes it as the person does.
    pub moment: String,
}

/// What the backend says of a start that failed.
#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
pub struct Failure {
    /// Why.
    pub code: FailureCode,
    /// What happened, for whoever helps the person.
    pub message: String,
    /// The number of the error in the log.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub trace_id: Option<String>,
    /// The copy of the data that was put back.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub restored: Option<String>,
    /// The version that opens this data.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub needs: Option<String>,
    /// The version whose data is in a copy this one can open.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub copy_of: Option<String>,
    /// The one to open when the data cannot be read.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub backup: Option<BackupAtHand>,
}

/// Any line the backend writes.
#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
#[serde(tag = "state", rename_all = "snake_case")]
pub enum BackendState {
    /// It is on its way; while it says so nobody ends it for taking long.
    Preparing {
        /// The migration in play.
        #[serde(default, skip_serializing_if = "Option::is_none")]
        step: Option<String>,
        /// Which one it is.
        #[serde(default, skip_serializing_if = "Option::is_none")]
        number: Option<u32>,
        /// Of how many.
        #[serde(default, skip_serializing_if = "Option::is_none")]
        of: Option<u32>,
    },
    /// It answers on `port` of this machine.
    Ready {
        /// Where.
        port: u16,
        /// The version of the program.
        version: String,
        /// What the person set in `desktop.yml`.
        channel: Channel,
        /// What the person set in `desktop.yml`.
        download: DownloadMode,
    },
    /// It did not start, and it ends.
    Failed(Failure),
}

impl BackendState {
    /// Before the first line.
    pub fn starting() -> Self {
        Self::Preparing { step: None, number: None, of: None }
    }
}

#[cfg(test)]
mod tests {
    use serde_json::Value;

    use super::{BackendState, CONTRACT, Launch};

    fn examples() -> Value {
        serde_json::from_str(include_str!("../../tests/contract.json")).unwrap()
    }

    #[test]
    fn every_line_of_the_contract_is_read_and_written_as_python_does() {
        for example in examples()["states"].as_array().unwrap() {
            let state: BackendState = serde_json::from_value(example.clone()).unwrap();
            assert_eq!(&serde_json::to_value(state).unwrap(), example);
        }
    }

    #[test]
    fn the_first_line_is_the_one_python_reads() {
        let example = &examples()["launch"];
        let launch: Launch = serde_json::from_value(example.clone()).unwrap();
        assert_eq!(launch.contract, CONTRACT);
        assert_eq!(&serde_json::to_value(launch).unwrap(), example);
    }
}
