//! Each window opens where the person left it: the one the customer sees, on its screen every morning.

use tauri::{
    AppHandle, Manager, Monitor, PhysicalPosition, PhysicalSize, Url, WebviewWindow,
};
use uuid::Uuid;

use crate::adapters::places;
use crate::domain::installation::Installation;
use crate::domain::place::{LeftWindow, Place, seen};
use crate::infrastructure::log::Log;

/// The label of a window that a page opens on `address`: what it shows, and a number of its own.
///
/// A receipt has another number each time, and it is the same kind of window: `/receipt?sale=7`.
pub fn label_for(address: &Url) -> String {
    let shown = match address.scheme() {
        "http" => format!("{}{}", address.path(), address.fragment().unwrap_or_default()),
        made_by_a_page => made_by_a_page.to_owned(),
    };
    let allowed = |letter: char| letter.is_ascii_alphanumeric() || "/-".contains(letter);
    let shown = shown.replace(|letter| !allowed(letter), "_");
    format!("page:{shown}:{}", Uuid::new_v4())
}

fn kind_of(label: &str) -> &str {
    label.rsplit_once(':').map_or(label, |(kind, _)| kind)
}

fn place_of(window: &WebviewWindow) -> tauri::Result<Place> {
    let (corner, size) = (window.outer_position()?, window.inner_size()?);
    Ok(Place {
        x: corner.x,
        y: corner.y,
        width: size.width,
        height: size.height,
        is_maximized: window.is_maximized()?,
        is_fullscreen: window.is_fullscreen()?,
    })
}

/// Remember where every open window is. One that is minimized is nowhere: it stays as it was known.
pub fn remember(handle: &AppHandle) {
    let path = handle.state::<Installation>().windows();
    let mut open = Vec::new();
    for (label, window) in handle.webview_windows() {
        if window.is_minimized().unwrap_or(true) {
            continue;
        }
        if let Ok(place) = place_of(&window) {
            open.push(LeftWindow { kind: kind_of(&label).to_owned(), place });
        }
    }
    open.sort_by(|one, other| one.kind.cmp(&other.kind));
    let known = places::read(&path);
    let now = seen(open, known.clone());
    if now == known {
        return;
    }
    if let Err(error) = places::write(&path, &now) {
        handle.state::<Log>().say(&format!("where the windows are was not saved: {error}"));
    }
}

/// Put `window` where the last one of its kind was, when that screen is connected today.
///
/// # Errors
/// When the system does not answer about its screens.
pub fn put_where_it_was(window: &WebviewWindow) -> tauri::Result<()> {
    let known = places::read(&window.state::<Installation>().windows());
    let last = known.into_iter().find(|left| left.kind == kind_of(window.label()));
    let Some(LeftWindow { place, .. }) = last else { return Ok(()) };
    let shows_it = |screen: &Monitor| place.is_on(*screen.position(), *screen.size());
    if !window.available_monitors()?.iter().any(shows_it) {
        return Ok(());
    }
    let is_there = window.current_monitor()?.as_ref().is_some_and(shows_it);
    if is_there && place.is_maximized && window.is_maximized()? {
        return Ok(());
    }

    window.unmaximize()?;
    window.set_position(PhysicalPosition::new(place.x, place.y))?;
    if place.is_fullscreen {
        window.set_fullscreen(true)
    } else if place.is_maximized {
        window.maximize()
    } else {
        window.set_size(PhysicalSize::new(place.width, place.height))
    }
}

#[cfg(test)]
mod tests {
    use super::{kind_of, label_for};

    #[test]
    fn the_windows_of_a_page_are_of_the_same_kind_whatever_they_show() {
        let kind = |address: &str| kind_of(&label_for(&address.parse().unwrap())).to_owned();

        assert_eq!(kind("http://127.0.0.1:57195/customer"), "page:/customer");
        assert_eq!(kind("http://127.0.0.1:57196/receipt?sale=7"), "page:/receipt");
        assert_eq!(kind("http://127.0.0.1:57195/#/customer view"), "page://customer_20view");
        assert_eq!(kind("blob:http://127.0.0.1:57195/6b1f"), "page:blob");
        assert_eq!(kind("about:blank"), "page:about");
        assert_eq!(kind_of("main"), "main");
    }
}
