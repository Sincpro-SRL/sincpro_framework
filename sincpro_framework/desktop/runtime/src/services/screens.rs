//! What the window shows: the screens of the product, or the runtime's own page.

use std::sync::{Mutex, MutexGuard, PoisonError};

use tauri::{AppHandle, Manager, Url};

use crate::domain::addresses::{Place, is_the_own_page, place_of};
use crate::infrastructure::log::Log;

/// The label of the one window that may ask the runtime for something.
pub const WINDOW: &str = "main";

#[derive(Default)]
struct Shown {
    own_page: Option<Url>,
    port: Option<u16>,
    next: Option<Url>,
    are_open: bool,
}

/// Where the window is.
#[derive(Default)]
pub struct Screens(Mutex<Shown>);

impl Screens {
    fn lock(&self) -> MutexGuard<'_, Shown> {
        self.0.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

fn go_to(handle: &AppHandle, address: Url) {
    let Some(window) = handle.get_webview_window(WINDOW) else { return };
    if let Err(error) = window.navigate(address) {
        handle.state::<Log>().say(&format!("the window did not change its page: {error}"));
    }
}

/// Open what waits, once the own page is there.
///
/// A backend that is ready before that page has loaded would have its screens replaced by it.
fn open_what_waits(handle: &AppHandle) {
    let next = {
        let screens = handle.state::<Screens>();
        let mut shown = screens.lock();
        if shown.own_page.is_none() {
            return;
        }
        shown.next.take()
    };
    if let Some(address) = next {
        go_to(handle, address);
    }
}

/// A page of the window finished loading.
pub fn loaded(handle: &AppHandle, address: &Url) {
    let screens = handle.state::<Screens>();
    let is_own = is_the_own_page(address);
    let were_open = {
        let mut shown = screens.lock();
        if is_own {
            shown.own_page = Some(address.clone());
        }
        std::mem::replace(&mut shown.are_open, !is_own)
    };
    if is_own {
        open_what_waits(handle);
    } else if !were_open {
        handle.state::<Log>().say("the screens are open");
    }
}

/// The backend is ready on `port`: open the screens, unless they are already the ones of that port.
///
/// They stay where the person was when the backend ended by itself and was started again.
pub fn open(handle: &AppHandle, port: u16, key: &str) {
    let address = format!("http://127.0.0.1:{port}/start/{key}").parse().ok();
    {
        let screens = handle.state::<Screens>();
        let mut shown = screens.lock();
        if shown.port == Some(port) {
            return;
        }
        shown.port = Some(port);
        shown.next = address;
    }
    open_what_waits(handle);
}

/// Go to the runtime's own page: there are no screens to show.
pub fn show_own_page(handle: &AppHandle) {
    let own_page = {
        let screens = handle.state::<Screens>();
        let mut shown = screens.lock();
        shown.next = None;
        shown.port.take().and(shown.own_page.clone())
    };
    if let Some(address) = own_page {
        go_to(handle, address);
    }
}

/// Whether the window may go to `address`; an address of outside opens in the person's browser.
pub fn may_go_to(handle: &AppHandle, address: &Url) -> bool {
    let port = handle.state::<Screens>().lock().port;
    let place = place_of(address, port);
    if place == Place::Outside && open::that_detached(address.as_str()).is_err() {
        handle.state::<Log>().say("there is no program here to open an address of outside");
    }
    place == Place::Inside
}
