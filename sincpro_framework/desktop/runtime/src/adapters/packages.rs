//! The programs this machine can install with no network: `packages/` of the data folder.
//!
//! ```text
//! 3.5.0.package    the signed package, as it was downloaded
//! 3.5.0.json       what was published of it, with its signature
//! went_back.json   the versions a person went back from
//! ```
//!
//! A package is called by its version, and what it is for is told by the version that runs. An
//! installation that did not happen, or that somebody did by hand, leaves nothing to correct.

use std::fs;
use std::io;
use std::path::PathBuf;

use semver::Version;
use serde_json::Value;

use crate::domain::error::RuntimeError;
use crate::domain::releases::no_longer_needed;
use crate::infrastructure::whole_files::write_whole;

/// The folder of the packages.
pub struct Packages(PathBuf);

impl Packages {
    /// The one of an installation.
    pub fn new(folder: PathBuf) -> Self {
        Self(folder)
    }

    fn file(&self, version: &Version, ending: &str) -> PathBuf {
        self.0.join(format!("{version}.{ending}"))
    }

    /// The versions there are, whole.
    pub fn versions(&self) -> Vec<Version> {
        let files = fs::read_dir(&self.0).into_iter().flatten().flatten();
        let names = files.filter_map(|file| file.file_name().into_string().ok());
        names
            .filter_map(|name| Version::parse(name.strip_suffix(".package")?).ok())
            .filter(|version| self.file(version, "json").exists())
            .collect()
    }

    /// Store a package that was verified. What was published goes last: with it, it is whole.
    ///
    /// # Errors
    /// When there is no room for it.
    pub fn store(
        &self,
        version: &Version,
        package: &[u8],
        published: &Value,
    ) -> io::Result<()> {
        fs::create_dir_all(&self.0)?;
        write_whole(&self.file(version, "package"), package)?;
        write_whole(&self.file(version, "json"), published.to_string().as_bytes())
    }

    /// A package, and what was published of it.
    ///
    /// # Errors
    /// When it is not there.
    pub fn read(&self, version: &Version) -> Result<(Vec<u8>, Value), RuntimeError> {
        let published = fs::read(self.file(version, "json"))?;
        let package = fs::read(self.file(version, "package"))?;
        Ok((package, serde_json::from_slice(&published)?))
    }

    fn remove(&self, versions: &[Version]) {
        for version in versions {
            let _ = fs::remove_file(self.file(version, "json"));
            let _ = fs::remove_file(self.file(version, "package"));
        }
    }

    /// Delete the packages older than the one to go back to.
    pub fn remove_old(&self, running: &Version) {
        self.remove(&no_longer_needed(running, &self.versions()));
    }

    /// Delete the packages above `running` that are not `offered`: they are no longer published.
    pub fn withdraw(&self, running: &Version, offered: Option<&Version>) {
        let mut versions = self.versions();
        versions.retain(|version| version > running && Some(version) != offered);
        self.remove(&versions);
    }

    /// The versions a person went back from: they are not offered again.
    pub fn went_back_from(&self) -> Vec<Version> {
        let written = fs::read(self.0.join("went_back.json")).unwrap_or_default();
        serde_json::from_slice(&written).unwrap_or_default()
    }

    /// Remember that a person went back from `version`.
    ///
    /// # Errors
    /// When there is no room for it.
    pub fn go_back_from(&self, version: &Version) -> Result<(), RuntimeError> {
        let mut versions = self.went_back_from();
        versions.push(version.clone());
        fs::create_dir_all(&self.0)?;
        write_whole(&self.0.join("went_back.json"), &serde_json::to_vec(&versions)?)?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use std::fs;

    use semver::Version;
    use serde_json::json;

    use super::Packages;

    #[test]
    fn a_package_is_there_when_it_is_whole_and_old_ones_are_deleted() {
        let folder = std::env::temp_dir().join(format!("packages{}", uuid::Uuid::new_v4()));
        let packages = Packages::new(folder.clone());
        assert_eq!(packages.versions(), [] as [Version; 0]);

        for minor in [5, 6, 8] {
            let version = Version::new(3, minor, 0);
            packages.store(&version, b"signed", &json!({ "version": "x" })).unwrap();
        }
        fs::write(folder.join("4.0.0.package"), "half of it").unwrap();
        fs::write(folder.join("4.0.1.package.part"), "half of it").unwrap();
        packages.remove_old(&Version::new(3, 8, 0));

        let mut versions = packages.versions();
        versions.sort();
        assert_eq!(versions, [Version::new(3, 6, 0), Version::new(3, 8, 0)]);
        assert_eq!(packages.read(&versions[0]).unwrap().0, b"signed");
        assert!(packages.read(&Version::new(3, 5, 0)).is_err());
        fs::remove_dir_all(folder).unwrap();
    }

    #[test]
    fn a_version_that_is_no_longer_published_is_withdrawn() {
        let folder = std::env::temp_dir().join(format!("packages{}", uuid::Uuid::new_v4()));
        let packages = Packages::new(folder.clone());
        let [previous, running, bad, good] =
            [5, 6, 7, 8].map(|minor| Version::new(3, minor, 0));
        for version in [&previous, &running, &bad, &good] {
            packages.store(version, b"signed", &json!({})).unwrap();
        }
        packages.withdraw(&running, Some(&good));
        let mut versions = packages.versions();
        versions.sort();
        assert_eq!(versions, [previous.clone(), running.clone(), good]);
        packages.withdraw(&running, None);
        let mut versions = packages.versions();
        versions.sort();
        assert_eq!(versions, [previous, running]);
        fs::remove_dir_all(folder).unwrap();
    }

    #[test]
    fn a_version_a_person_went_back_from_is_remembered() {
        let folder = std::env::temp_dir().join(format!("packages{}", uuid::Uuid::new_v4()));
        let packages = Packages::new(folder.clone());
        assert_eq!(packages.went_back_from(), [] as [Version; 0]);
        packages.go_back_from(&Version::new(4, 0, 0)).unwrap();
        packages.go_back_from(&Version::new(4, 1, 0)).unwrap();
        assert_eq!(packages.went_back_from(), [Version::new(4, 0, 0), Version::new(4, 1, 0)]);
        fs::remove_dir_all(folder).unwrap();
    }
}
