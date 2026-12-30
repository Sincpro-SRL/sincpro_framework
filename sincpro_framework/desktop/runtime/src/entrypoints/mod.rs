//! The doors of the runtime: the program itself, and what each page may ask it.

#[cfg(target_os = "macos")]
mod menu;
pub mod own_page;
pub mod program;
pub mod screens;
pub mod windows;
