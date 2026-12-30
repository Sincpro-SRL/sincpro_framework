//! What a page needs of the web view of one system, and Tauri does not ask it for.

#[cfg(windows)]
use tauri::Manager;
use tauri::WebviewWindow;

#[cfg(windows)]
use crate::infrastructure::log::Log;

/// On Linux a page opens a window only when a person clicks, unless it is told otherwise. The one the
/// customer sees opens by itself each morning.
///
/// # Errors
/// When the window is gone.
#[cfg(target_os = "linux")]
pub fn let_its_page_open_others(window: &WebviewWindow) -> tauri::Result<()> {
    use webkit2gtk::{SettingsExt, WebViewExt};

    window.with_webview(|webview| {
        if let Some(settings) = webview.inner().settings() {
            settings.set_javascript_can_open_windows_automatically(true);
        }
    })
}

/// On Windows the system ends a page that closes itself, and leaves its window there with nothing in
/// it. A page closes its window through `windows.js`, but one that is written and closed in the same
/// breath has not received it yet.
///
/// # Errors
/// When the window is gone.
#[cfg(windows)]
#[expect(unsafe_code, reason = "everything that is asked of WebView2 is")]
pub fn close_with_its_page(window: &WebviewWindow) -> tauri::Result<()> {
    use webview2_com::WindowCloseRequestedEventHandler;

    let (shown, left_empty) = (window.clone(), window.clone());
    window.with_webview(move |webview| {
        let its_page_closed =
            WindowCloseRequestedEventHandler::create(Box::new(move |_, _| {
                let _ = left_empty.close(); // a page may ask twice, and it is closed once
                Ok(())
            }));
        let mut unused = 0; // the number to stop hearing it
        // SAFETY: Tauri gives the web view on the thread that made it, and it lives while it does.
        let heard = unsafe {
            webview.controller().CoreWebView2().and_then(|page| {
                page.add_WindowCloseRequested(&its_page_closed, &raw mut unused)
            })
        };
        if let Err(error) = heard {
            let said = format!("a window may stay empty, its page is not heard: {error}");
            shown.state::<Log>().say(&said);
        }
    })
}
