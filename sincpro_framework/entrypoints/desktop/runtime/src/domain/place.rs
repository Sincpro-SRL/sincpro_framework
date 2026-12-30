//! Where a window is on the screens of a machine.

use serde::{Deserialize, Serialize};
use tauri::{PhysicalPosition, PhysicalSize};

/// How far below its corner a person takes a window by its bar.
const BAR: i64 = 24;
/// How many windows are remembered. A page with the number of a sale in its path is another one each
/// time, and nobody opens it again.
const REMEMBERED: usize = 30;

/// A window, in the pixels of its screen.
#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
pub struct Place {
    /// Where its corner is.
    pub x: i32,
    /// Where its corner is.
    pub y: i32,
    /// What its page has.
    pub width: u32,
    /// What its page has.
    pub height: u32,
    /// Whether it has the whole screen, with its bar.
    pub is_maximized: bool,
    /// Whether it has the whole screen and nothing else is seen.
    pub is_fullscreen: bool,
}

impl Place {
    /// Whether the screen that begins at `corner` shows the middle of its bar. The screen of
    /// yesterday may not be connected, and nobody can move a window from where it is not seen.
    pub fn is_on(&self, corner: PhysicalPosition<i32>, size: PhysicalSize<u32>) -> bool {
        let shows = |at: i64, from: i32, length: u32| {
            (i64::from(from)..i64::from(from) + i64::from(length)).contains(&at)
        };
        shows(i64::from(self.x) + i64::from(self.width) / 2, corner.x, size.width)
            && shows(i64::from(self.y) + BAR, corner.y, size.height)
    }
}

/// The place where the person left the last window of a kind.
#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
pub struct LeftWindow {
    /// What it shows: `main`, `page:/customer`.
    pub kind: String,
    /// Where it was.
    #[serde(flatten)]
    pub place: Place,
}

/// What is known once the `open` windows were seen: they are first, and the oldest ones are forgotten.
pub fn seen(open: Vec<LeftWindow>, known: Vec<LeftWindow>) -> Vec<LeftWindow> {
    let mut left: Vec<LeftWindow> = Vec::new();
    for window in open.into_iter().chain(known) {
        if left.len() < REMEMBERED && left.iter().all(|other| other.kind != window.kind) {
            left.push(window);
        }
    }
    left
}

#[cfg(test)]
mod tests {
    use tauri::{PhysicalPosition, PhysicalSize};

    use super::{LeftWindow, Place, REMEMBERED, seen};

    fn window(x: i32, y: i32) -> Place {
        Place { x, y, width: 800, height: 600, is_maximized: false, is_fullscreen: false }
    }

    fn left(kind: &str, x: i32) -> LeftWindow {
        LeftWindow { kind: kind.to_owned(), place: window(x, 0) }
    }

    #[test]
    fn the_windows_of_every_day_are_known_after_a_thousand_receipts() {
        let mut known = Vec::new();
        for sale in 0..1000 {
            let receipt = format!("page:/receipt/{sale}");
            known = seen(
                vec![left("main", 1), left("page:/customer", 2), left(&receipt, 3)],
                known,
            );
        }

        assert_eq!(known.len(), REMEMBERED);
        assert_eq!(known[..2], [left("main", 1), left("page:/customer", 2)]);

        let moved = seen(vec![left("page:/customer", 9)], known);
        assert_eq!(moved[..2], [left("page:/customer", 9), left("main", 1)]);
    }

    #[test]
    fn a_window_is_on_the_screen_that_shows_its_bar() {
        let size = PhysicalSize::new(1920, 1080);
        let [first, second] = [0, 1920].map(|x| PhysicalPosition::new(x, 0));

        let maximized_by_windows = window(1912, -8);
        assert!(maximized_by_windows.is_on(second, size));
        assert!(!maximized_by_windows.is_on(first, size));

        assert!(window(-300, 40).is_on(first, size));
        assert!(!window(-900, 40).is_on(first, size));
        assert!(!window(100, 1070).is_on(first, size));
    }
}
