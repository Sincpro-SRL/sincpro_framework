//! The published versions, and which one a machine is offered, goes to or goes back to.

use semver::Version;
use serde::{Deserialize, Serialize};
use serde_json::Value;

/// The oldest system of each kind a version opens on.
#[derive(Clone, Debug, Default, Deserialize)]
pub struct MinimumSystem {
    /// As `ver` writes it: `10.0.17763`.
    pub windows: Option<String>,
    /// As the menu of the apple writes it: `13.0`.
    pub macos: Option<String>,
}

fn numbers(version: &str) -> Vec<u64> {
    version.split('.').map_while(|part| part.parse().ok()).collect()
}

/// Whether a system of version `running` is at least `minimum`. What cannot be read is not a
/// reason to leave a machine without its updates.
pub fn is_enough(running: &str, minimum: Option<&str>) -> bool {
    let (running, minimum) = (numbers(running), minimum.map(numbers).unwrap_or_default());
    running.is_empty() || running >= minimum
}

/// What a page is told of a version.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Release {
    /// `4.0.0`.
    pub version: String,
    /// What is new in it, as `release` wrote it.
    pub notes: Option<String>,
}

impl Release {
    /// The one a published file describes.
    pub fn read(published: &Value) -> Self {
        let text = |name: &str| published[name].as_str().map(str::to_owned);
        Self { version: text("version").unwrap_or_default(), notes: text("notes") }
    }
}

/// The version to install next: the latest of the downloaded ones that is above `running`.
pub fn next_of(running: &Version, downloaded: &[Version]) -> Option<Version> {
    downloaded.iter().filter(|version| *version > running).max().cloned()
}

/// The version to go back to: the latest of the downloaded ones that is below `running`.
pub fn previous_of(running: &Version, downloaded: &[Version]) -> Option<Version> {
    downloaded.iter().filter(|version| *version < running).max().cloned()
}

/// The packages nobody will ask for: older than the one to go back to.
pub fn no_longer_needed(running: &Version, downloaded: &[Version]) -> Vec<Version> {
    let previous = previous_of(running, downloaded);
    let is_old =
        |version: &&Version| previous.as_ref().is_some_and(|previous| *version < previous);
    downloaded.iter().filter(is_old).cloned().collect()
}

#[cfg(test)]
mod tests {
    use semver::Version;

    use super::{is_enough, next_of, no_longer_needed, previous_of};

    fn versions(written: &[&str]) -> Vec<Version> {
        written.iter().map(|version| Version::parse(version).unwrap()).collect()
    }

    #[test]
    fn the_role_of_a_package_is_told_by_the_version_that_runs() {
        let running = Version::new(3, 8, 0);
        let downloaded = versions(&["3.5.0", "3.6.0", "3.8.0", "4.0.0-rc.1", "4.0.0"]);
        assert_eq!(next_of(&running, &downloaded), Some(Version::new(4, 0, 0)));
        assert_eq!(previous_of(&running, &downloaded), Some(Version::new(3, 6, 0)));
        assert_eq!(no_longer_needed(&running, &downloaded), versions(&["3.5.0"]));
    }

    #[test]
    fn with_no_other_package_there_is_nowhere_to_go() {
        let running = Version::new(3, 5, 0);
        assert_eq!(next_of(&running, &versions(&["3.5.0"])), None);
        assert_eq!(previous_of(&running, &[]), None);
        let needed = versions(&["3.5.0", "4.0.0"]);
        assert_eq!(no_longer_needed(&running, &needed), [] as [Version; 0]);
    }

    #[test]
    fn a_system_is_compared_by_its_numbers() {
        assert!(is_enough("13.0", Some("13.0")));
        assert!(is_enough("15.7.1", Some("13.0")));
        assert!(!is_enough("12.7", Some("13.0")));
        assert!(!is_enough("10.0.9200", Some("10.0.17763")));
        assert!(is_enough("Unknown", Some("13.0")));
        assert!(is_enough("6.1", None));
    }
}
