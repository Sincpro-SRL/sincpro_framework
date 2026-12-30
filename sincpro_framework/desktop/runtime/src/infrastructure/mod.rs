//! What the runtime needs of the operating system: a process, a log, whole files, its web view.

pub mod backend_process;
pub mod log;
#[cfg(any(windows, target_os = "linux"))]
pub mod web_view;
pub mod whole_files;
