//! What a person sends when something goes wrong: one file, made with the backend working or not.

use std::fs::{self, File};
use std::io::{self, Write};
use std::path::{Path, PathBuf};

use serde_json::Value;
use zip::write::SimpleFileOptions;
use zip::{CompressionMethod, ZipWriter};

/// Write the logs and `facts` to a file of `folder`, called `name`. Neither the data nor the
/// settings go: they are the customer's.
///
/// # Errors
/// When there is no room for it.
pub fn save(folder: &Path, name: &str, logs: &Path, facts: &Value) -> io::Result<PathBuf> {
    fs::create_dir_all(folder)?;
    let path = folder.join(format!("{name}.zip"));
    let mut report = ZipWriter::new(File::create(&path)?);
    let options =
        SimpleFileOptions::default().compression_method(CompressionMethod::Deflated);
    report.start_file("report.json", options)?;
    report.write_all(facts.to_string().as_bytes())?;
    for log in fs::read_dir(logs).into_iter().flatten().flatten() {
        if log.file_type()?.is_file() {
            report.start_file(log.file_name().to_string_lossy(), options)?;
            io::copy(&mut File::open(log.path())?, &mut report)?;
        }
    }
    report.finish()?;
    Ok(path)
}

#[cfg(test)]
mod tests {
    use std::fs::{self, File};

    use serde_json::json;

    use super::save;

    #[test]
    fn the_report_has_the_logs_and_never_the_data() {
        let folder = std::env::temp_dir().join(format!("report{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(folder.join("logs")).unwrap();
        fs::write(folder.join("logs/program.log"), "a line\n").unwrap();
        fs::write(folder.join("main.sqlite3"), "the sales").unwrap();
        fs::write(folder.join("desktop.yml"), "a key").unwrap();

        let facts = json!({ "version": "4.0.0" });
        let path = save(&folder, "Example report", &folder.join("logs"), &facts).unwrap();

        let mut report = zip::ZipArchive::new(File::open(path).unwrap()).unwrap();
        let names: Vec<String> = report.file_names().map(str::to_owned).collect();
        assert_eq!(names, ["report.json", "program.log"]);
        assert!(report.by_name("program.log").is_ok());
        fs::remove_dir_all(folder).unwrap();
    }
}
