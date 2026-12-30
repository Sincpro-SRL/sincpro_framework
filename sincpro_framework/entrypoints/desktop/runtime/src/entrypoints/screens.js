// What the screens may ask the program itself, as `window.sincproDesktop`. It is not there in a
// browser, so a screen that finds nothing shows nothing.
(() => {
  if (!location.origin.startsWith("http://127.0.0.1:")) return;
  const ask = (command) => () => window.__TAURI_INTERNALS__.invoke(command);
  const desktop = Object.freeze({
    state: ask("desktop_state"),
    updates: Object.freeze({
      check: ask("desktop_check"),
      download: ask("desktop_download"),
      installOnClose: ask("desktop_install_on_close"),
      installNow: ask("desktop_install_now"),
    }),
    saveReport: ask("desktop_save_report"),
    chooseFolder: ask("desktop_choose_folder"),
    openDataFolder: ask("desktop_open_data_folder"),
    restart: ask("desktop_restart"),
  });
  Object.defineProperty(window, "sincproDesktop", { value: desktop, enumerable: true });
})();
