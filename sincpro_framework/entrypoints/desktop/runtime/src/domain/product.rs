//! What the runtime knows of the product it is the window of: `build` writes it.

use serde::Deserialize;

/// `product.json`.
#[derive(Clone, Debug, Deserialize)]
pub struct Product {
    /// The name of the backend's executable, without the `.exe` of Windows.
    pub backend: String,
    /// The folder of the published versions; none when every one is installed by hand.
    pub updates: Option<String>,
}

impl Product {
    /// The one this window was built for.
    ///
    /// # Panics
    /// When `product.json` is not the one `build` writes.
    pub fn of_this_window() -> Self {
        serde_json::from_str(include_str!("../../product.json"))
            .expect("product.json is not right")
    }
}
