//! The window of a product made with `sincpro_framework.entrypoints.desktop`.
//!
//! What has to work while Python is off, broken or being replaced is here: the window, one program
//! at a time, the start and the end of the backend, the updates, going back, and the page a person
//! sees when the screens cannot open. The data is the backend's: nothing here touches it.
//!
//! It is the same program for every product. `build` writes what changes: `product.json`, the icon
//! and the configuration of Tauri.

pub mod adapters;
pub mod domain;
pub mod entrypoints;
pub mod infrastructure;
pub mod services;
