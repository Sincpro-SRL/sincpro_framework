//! Where each address a page asks for is opened.

use tauri::Url;

/// What is done with an address.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Place {
    /// In the window: the screens, and the runtime's own page.
    Inside,
    /// In the person's browser, or in their mail.
    Outside,
    /// Nowhere: a file of the disk, or a program.
    Nowhere,
}

/// Whether `address` is the runtime's own page: `tauri://localhost`, or as Windows writes it.
pub fn is_the_own_page(address: &Url) -> bool {
    address.scheme() == "tauri" || address.host_str() == Some("tauri.localhost")
}

/// Where `address` is opened, when the screens are the ones served on `port`.
///
/// Every program of the machine can serve a page on another port: only that one is ours.
pub fn place_of(address: &Url, port: Option<u16>) -> Place {
    let screens = port.and_then(|port| Url::parse(&format!("http://127.0.0.1:{port}")).ok());
    let is_a_screen = screens.is_some_and(|screens| screens.origin() == address.origin());
    if is_a_screen || is_the_own_page(address) || address.scheme() == "about" {
        return Place::Inside;
    }
    match address.scheme() {
        "http" | "https" | "mailto" | "tel" => Place::Outside,
        _ => Place::Nowhere,
    }
}

#[cfg(test)]
mod tests {
    use super::{Place, place_of};

    #[test]
    fn only_the_screens_and_the_own_page_are_opened_inside() {
        let places = [
            ("http://127.0.0.1:57195/sales/7", Place::Inside),
            ("blob:http://127.0.0.1:57195/6b1f", Place::Inside),
            ("tauri://localhost/index.html", Place::Inside),
            ("http://tauri.localhost/", Place::Inside),
            ("about:blank", Place::Inside),
            ("http://127.0.0.1:57196/sales/7", Place::Outside),
            ("http://127.0.0.1.example.com:57195/", Place::Outside),
            ("http://127.0.0.1:57195@example.com/", Place::Outside),
            ("https://example.com/help", Place::Outside),
            ("mailto:help@example.com", Place::Outside),
            ("file:///etc/passwd", Place::Nowhere),
            ("ms-settings:network", Place::Nowhere),
        ];
        for (address, place) in places {
            assert_eq!(place_of(&address.parse().unwrap(), Some(57195)), place, "{address}");
        }
    }

    #[test]
    fn before_the_backend_is_ready_no_port_is_ours() {
        let address = "http://127.0.0.1:57195/".parse().unwrap();
        assert_eq!(place_of(&address, None), Place::Outside);
    }
}
