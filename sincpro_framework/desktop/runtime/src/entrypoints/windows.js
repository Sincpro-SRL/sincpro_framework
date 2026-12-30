// What every window of the program has: the first one, and the ones its pages open.
//
// 1. It closes itself, and prints itself on macOS, through the program. There all of them speak as the
//    first one, so the program tells each its name: what a page asks before that waits for it.
// 2. What fails in its page is written in the log: nobody sees the console of a customer. Each failure
//    once an hour, and twenty of them at most.
(() => {
  // A page that its opener writes begins twice, and there Tauri gives it its own `print` again: the
  // one of the first window.
  if (window.sincproWindow) return window.sincproWindow.begins();
  const { invoke } = window.__TAURI_INTERNALS__;
  let is;
  const name = new Promise((resolve) => (is = resolve));
  const ask = (command) => () => {
    name.then((label) => invoke(command, { label }));
  };
  const begins = () => {
    window.close = ask("plugin:window|close");
    if (navigator.userAgent.includes("Macintosh")) window.print = ask("plugin:webview|print");
  };
  Object.defineProperty(window, "sincproWindow", { value: { is, begins } });
  begins();

  const told = new Set(); // in this hour: a till is one page all day, and may fail each minute
  setInterval(() => told.clear(), 60 * 60 * 1000);
  const textOf = (part) => {
    try {
      return part?.stack ? `${part}\n${part.stack}` : String(part);
    } catch {
      return typeof part; // one with no prototype has no text, and what a page logs never fails
    }
  };
  const tell = (...parts) => {
    const failure = `${location.pathname}: ${parts.map(textOf).join(" ")}`;
    if (told.has(failure) || told.size === 20) return;
    told.add(failure);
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
