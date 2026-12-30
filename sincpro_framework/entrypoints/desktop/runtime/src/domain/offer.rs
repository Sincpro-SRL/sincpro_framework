//! A version above the one that runs, as a person sees it: which one, and how far it is.

use serde::Serialize;
use serde_json::Value;

use crate::domain::releases::Release;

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
    /// What was `published`, as far as `stage`.
    pub fn new(published: &Value, stage: Stage) -> Self {
        Self { release: Release::read(published), stage, received: 0, problem: None }
    }
}
