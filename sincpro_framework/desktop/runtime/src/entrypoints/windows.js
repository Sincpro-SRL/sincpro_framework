// What every window of the program has: the first one, and the ones its pages open.
//
// 1. It closes itself, and prints itself on macOS, through the program. There all of them speak as the
//    first one, so the program tells each its name: what a page asks before that waits for it.
// 2. What fails in its page is written in the log: nobody sees the console of a customer.
(() => {
  if (window.sincproWindowIs) return; // a page that is written by its opener begins twice
  const { invoke } = window.__TAURI_INTERNALS__;
  const name = new Promise((resolve) => {
    Object.defineProperty(window, "sincproWindowIs", { value: resolve });
  });
  const ask = (command) => () => {
    name.then((label) => invoke(command, { label }));
  };
  window.close = ask("plugin:window|close");
  if (navigator.userAgent.includes("Macintosh")) window.print = ask("plugin:webview|print");

  let left = 20; // of each page: one that fails all the time would write over what matters
  const tell = (...parts) => {
    if (left-- <= 0) return;
    const texts = parts.map((part) => (part?.stack ? `${part}\n${part.stack}` : String(part)));
    const failure = `${location.pathname}: ${texts.join(" ")}`;
    invoke("desktop_log_failure", { failure }).catch(() => {}); // nobody else would hear of it
  };
  addEventListener("unhandledrejection", (event) => tell(event.reason));
  addEventListener(
    "error",
    ({ target, error, message, filename, lineno }) => {
      if (target !== window) return tell("not loaded:", target.src || target.href || target.tagName);
      tell(error ?? `${message} (${filename}:${lineno})`);
    },
    true,
  );
  const { error } = console;
  console.error = (...parts) => {
    error(...parts);
    tell(...parts);
  };
})();
