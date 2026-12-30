//! What a page is told when something it asked for was not done.

use serde::{Serialize, Serializer, ser::SerializeStruct};

/// Each with a code the screens translate, and a message for the log.
#[derive(Debug, thiserror::Error)]
pub enum RuntimeError {
    /// There is no internet, or the server of the updates is not there: a normal day.
    #[error("the server of the updates did not answer: {0}")]
    NoAnswer(String),
    /// It was asked to download or install a version nobody found.
    #[error("there is no such version here")]
    NothingToInstall,
    /// The package is not the one that was signed.
    #[error("the package was refused: {0}")]
    NotVerified(String),
    /// The system did not let it.
    #[error("{0}")]
    Failed(String),
}

impl RuntimeError {
    /// What a page compares.
    pub fn code(&self) -> &'static str {
        match self {
            Self::NoAnswer(_) => "no_answer",
            Self::NothingToInstall => "nothing_to_install",
            Self::NotVerified(_) => "not_verified",
            Self::Failed(_) => "failed",
        }
    }
}

impl From<std::io::Error> for RuntimeError {
    fn from(error: std::io::Error) -> Self {
        Self::Failed(error.to_string())
    }
}

impl From<serde_json::Error> for RuntimeError {
    fn from(error: serde_json::Error) -> Self {
        Self::Failed(error.to_string())
    }
}

impl From<tauri::Error> for RuntimeError {
    fn from(error: tauri::Error) -> Self {
        Self::Failed(error.to_string())
    }
}

impl Serialize for RuntimeError {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut answer = serializer.serialize_struct("RuntimeError", 2)?;
        answer.serialize_field("code", self.code())?;
        answer.serialize_field("message", &self.to_string())?;
        answer.end()
    }
}
