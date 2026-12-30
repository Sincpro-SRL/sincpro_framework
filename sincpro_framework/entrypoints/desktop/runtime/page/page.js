// The runtime's own page: how the start goes and, when the screens cannot open, what a person can
// do about it. It asks for the state again and again, so it is never showing an older one.

import { language, texts } from "./texts.js";

const BETWEEN_LOOKS = 250;
const UNTIL_SLOW = 60_000;

const ask = (command) => window.__TAURI_INTERNALS__.invoke(command);
const element = (id) => document.getElementById(id);
const opened = Date.now();
let isBusy = false;
let shownActions = "";

function write(id, text) {
  const target = element(id);
  target.hidden = !text;
  if (target.textContent !== text) target.textContent = text;
}

async function doing(action) {
  isBusy = true;
  write("notice", "");
  try {
    write("notice", (await action()) ?? "");
  } catch (problem) {
    write("notice", texts.problems[problem?.code] ?? texts.problems.failed);
  } finally {
    isBusy = false;
  }
}

async function installOffered() {
  await ask("desktop_download");
  await ask("desktop_install_now");
}

async function lookForUpdates() {
  if (!(await ask("desktop_check"))) return texts.noNews;
}

const saveReport = async () => texts.saved(await ask("desktop_save_report"));

// What can be done, the best thing first: `[what it is, its text, what it does]`.
function actionsFor(state) {
  const { backend, previous, update } = state;
  const actions = [];
  if (backend.backup) {
    const text = texts.openBackup(new Date(backend.backup.moment));
    actions.push(["backup", text, () => ask("desktop_open_backup")]);
  }
  if (["data_is_damaged", "backup_refused"].includes(backend.code)) {
    actions.push(["choose_backup", texts.chooseBackup, () => ask("desktop_choose_backup")]);
  }
  if (backend.code === "configuration_invalid") {
    actions.push(["folder", texts.openFolder, () => ask("desktop_open_data_folder")]);
  }
  if (update) {
    const text =
      update.stage === "downloading"
        ? texts.downloading(update.received)
        : texts.update(update.version);
    actions.push(["update", text, installOffered]);
  }
  const isMissingSomething = ["installation_unfinished", "could_not_start"].includes(backend.code);
  if (state.can_install_again && isMissingSomething) {
    const text = texts.installAgain(state.version);
    actions.push(["install_again", text, () => ask("desktop_install_again")]);
  }
  const isOfTheProgram = ["migration_failed", "could_not_start", "installation_unfinished"];
  const canGoBack = previous && isOfTheProgram.includes(backend.code);
  if (canGoBack) {
    actions.push(["go_back", texts.goBack(previous), () => ask("desktop_go_back")]);
  }
  if (backend.copy_of) {
    actions.push(["copy", texts.openCopy(backend.copy_of), () => ask("desktop_open_copy")]);
  }
  actions.push(["again", texts.tryAgain, () => ask("desktop_try_again")]);
  if (state.looks_for_updates && !update) actions.push(["look", texts.look, lookForUpdates]);
  actions.push(["report", texts.saveReport, saveReport]);
  return actions;
}

function showActions(actions) {
  const buttons = element("actions");
  const wanted = JSON.stringify(actions);
  if (wanted !== shownActions) {
    shownActions = wanted;
    buttons.replaceChildren(
      ...actions.map(([name, text, action]) => {
        const button = document.createElement("button");
        button.dataset.action = name;
        button.textContent = text;
        button.addEventListener("click", () => doing(action));
        return button;
      }),
    );
  }
  for (const button of buttons.children) button.disabled = isBusy;
}

function showProgress({ backend, installing }) {
  const isPreparing = Boolean(backend.step);
  const progress = element("progress");
  progress.hidden = false;
  if (isPreparing && !installing) {
    progress.max = backend.of;
    progress.value = backend.number;
  } else {
    progress.removeAttribute("value");
  }
  const preparing = isPreparing
    ? texts.step(backend.step, backend.number, backend.of)
    : texts.preparing;
  write("title", installing ? texts.installing(installing) : preparing);
  write("explanation", Date.now() - opened > UNTIL_SLOW ? texts.slow : "");
  element("details").hidden = true;
  showActions(Date.now() - opened > UNTIL_SLOW ? [["report", texts.saveReport, saveReport]] : []);
}

function showFailure(state) {
  const { backend } = state;
  const [title, explanation] = texts.failures[backend.code](backend);
  element("progress").hidden = true;
  write("title", title);
  write("explanation", explanation);
  showActions(actionsFor(state));
  element("details").hidden = false;
  write("details-title", texts.details);
  const lines = [backend.trace_id && texts.number(backend.trace_id), backend.message];
  write("message", lines.filter(Boolean).join("\n\n"));
}

async function look() {
  const state = await ask("desktop_page_state");
  document.title = state.product;
  write("product", `${state.product} ${state.version}`);
  if (state.backend.state === "failed" && !state.installing) showFailure(state);
  else showProgress(state);
}

// Inside of a function: WebKit never ends a module that waits outside of any when its page is left, and
// it takes a whole processor for as long as the program is open.
async function follow() {
  for (;;) {
    await look().catch(() => {});
    await new Promise((resolve) => setTimeout(resolve, BETWEEN_LOOKS));
  }
}

document.documentElement.lang = language;
follow();
