//! The menu of macOS, in the language of the person: with none, Command+C copies nothing.

use tauri::menu::{
    AboutMetadata, HELP_SUBMENU_ID, Menu, PredefinedMenuItem, Submenu, WINDOW_SUBMENU_ID,
};
use tauri::{AppHandle, Wry};

/// What each menu of the system has, and nothing else: the program itself is in its screens.
pub fn of_the_program(handle: &AppHandle) -> tauri::Result<Menu<Wry>> {
    let is_spanish =
        sys_locale::get_locale().is_some_and(|language| language.starts_with("es"));
    let said = |english: &'static str, spanish: &'static str| {
        if is_spanish { spanish } else { english }
    };
    let package = handle.package_info();
    let name = &package.name;
    let about = AboutMetadata {
        name: Some(name.clone()),
        version: Some(package.version.to_string()),
        ..Default::default()
    };
    let of = |action: &str| Some(format!("{action} {name}"));
    let separator = || PredefinedMenuItem::separator(handle);

    let program = Submenu::with_items(
        handle,
        name,
        true,
        &[
            &PredefinedMenuItem::about(
                handle,
                of(said("About", "Acerca de")).as_deref(),
                Some(about),
            )?,
            &separator()?,
            &PredefinedMenuItem::services(handle, Some(said("Services", "Servicios")))?,
            &separator()?,
            &PredefinedMenuItem::hide(handle, of(said("Hide", "Ocultar")).as_deref())?,
            &PredefinedMenuItem::hide_others(
                handle,
                Some(said("Hide Others", "Ocultar otros")),
            )?,
            &PredefinedMenuItem::show_all(handle, Some(said("Show All", "Mostrar todo")))?,
            &separator()?,
            &PredefinedMenuItem::quit(handle, of(said("Quit", "Salir de")).as_deref())?,
        ],
    )?;
    let edit = Submenu::with_items(
        handle,
        said("Edit", "Edición"),
        true,
        &[
            &PredefinedMenuItem::undo(handle, Some(said("Undo", "Deshacer")))?,
            &PredefinedMenuItem::redo(handle, Some(said("Redo", "Rehacer")))?,
            &separator()?,
            &PredefinedMenuItem::cut(handle, Some(said("Cut", "Cortar")))?,
            &PredefinedMenuItem::copy(handle, Some(said("Copy", "Copiar")))?,
            &PredefinedMenuItem::paste(handle, Some(said("Paste", "Pegar")))?,
            &PredefinedMenuItem::select_all(
                handle,
                Some(said("Select All", "Seleccionar todo")),
            )?,
        ],
    )?;
    let window = Submenu::with_id_and_items(
        handle,
        WINDOW_SUBMENU_ID,
        said("Window", "Ventana"),
        true,
        &[
            &PredefinedMenuItem::minimize(handle, Some(said("Minimize", "Minimizar")))?,
            &PredefinedMenuItem::maximize(handle, Some("Zoom"))?,
            &PredefinedMenuItem::fullscreen(
                handle,
                Some(said("Enter Full Screen", "Usar pantalla completa")),
            )?,
            &separator()?,
            &PredefinedMenuItem::close_window(handle, Some(said("Close", "Cerrar")))?,
        ],
    )?;
    let help = Submenu::with_id_and_items(
        handle,
        HELP_SUBMENU_ID,
        said("Help", "Ayuda"),
        true,
        &[],
    )?;
    Menu::with_items(handle, &[&program, &edit, &window, &help])
}
