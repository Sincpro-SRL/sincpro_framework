//! The windows of the system in which a person chooses a folder or a file.
//!
//! Context: the plugin of Tauri for this changes `confirm()` in every page: it answers a promise, and
//! `if (confirm("Delete it?"))` is always a yes.

use std::path::PathBuf;
use std::pin::Pin;

use rfd::{AsyncFileDialog, FileHandle};
use tauri::{WebviewWindow, async_runtime};

type Asked = Pin<Box<dyn Future<Output = Option<FileHandle>> + Send>>;

/// What a person chooses in what `ask` opens over `window`; `None` when they close it.
async fn chosen(
    window: &WebviewWindow,
    ask: impl FnOnce(AsyncFileDialog) -> Asked + Send + 'static,
) -> Option<PathBuf> {
    // It is a window of the system: what drives the pages does not reach it, so a test says its answer.
    #[cfg(feature = "webdriver")]
    if let Some(path) = std::env::var_os("SINCPRO_DESKTOP_CHOSEN") {
        return Some(PathBuf::from(path));
    }
    let (answers, mut answered) = async_runtime::channel(1);
    let over = window.clone();
    window
        .run_on_main_thread(move || {
            let asked = ask(AsyncFileDialog::new().set_parent(&over));
            async_runtime::spawn(async move { answers.send(asked.await).await });
        })
        .ok()?;
    let file = answered.recv().await??;
    Some(file.path().to_owned())
}

/// A folder of any disk.
pub async fn choose_folder(window: &WebviewWindow) -> Option<PathBuf> {
    chosen(window, |dialog| Box::pin(dialog.pick_folder())).await
}

/// A file whose name ends in `extension`.
pub async fn choose_file(window: &WebviewWindow, extension: &'static str) -> Option<PathBuf> {
    chosen(window, move |dialog| {
        Box::pin(dialog.add_filter(extension, &[extension]).pick_file())
    })
    .await
}
