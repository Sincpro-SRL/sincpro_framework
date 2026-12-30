// The screens of the shop: they sell over the API, and ask the runtime about the program itself.
const element = (id) => document.getElementById(id);

async function shop(method, path, body) {
  const answer = await fetch(`/api/shop/${path}`, {
    method,
    headers: { "content-type": "application/json" },
    body: body && JSON.stringify(body),
  });
  const said = await answer.json();
  if (!answer.ok) throw { code: said.reason };
  return said;
}

async function readSales() {
  const { sales } = await shop("GET", "sales?limit=1000");
  element("count").textContent = String(sales.length);
}

element("sell").addEventListener("click", async () => {
  await shop("POST", "sales", { number: Number(element("count").textContent) + 1, total: 1500 });
  await readSales();
});

element("weigh").addEventListener("click", async () => {
  element("grams").textContent = `${(await shop("POST", "weights", {})).grams} g`;
});

element("notes").value = localStorage.getItem("notes") ?? "";
element("notes").addEventListener("input", ({ target }) => {
  localStorage.setItem("notes", target.value);
});

element("export").addEventListener("click", () => {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([`sales,${element("count").textContent}\n`]));
  link.download = "example-sales.csv";
  link.click();
});

// Undefined in a browser: there, nothing about the program is shown.
const desktop = window.sincproDesktop;

async function showProgram() {
  const { version, update } = await desktop.state();
  element("version").textContent = version;
  element("update").textContent = update ? `${update.version} ${update.stage}` : "";
}

async function showBackups() {
  element("backup_folder").textContent = (await shop("GET", "backups")).folder ?? "no folder yet";
}

async function chooseFolder() {
  const folder = await desktop.chooseFolder();
  return folder && (await shop("PUT", "backups/folder", { folder })).folder;
}

async function restoreTheLastOne() {
  const { backups } = await shop("GET", "backups");
  await shop("POST", "backups/restore", { file: backups[0].file });
  await desktop.restart();
}

if (desktop) {
  const asks = {
    look: desktop.updates.check,
    download: desktop.updates.download,
    install_on_close: desktop.updates.installOnClose,
    install_now: desktop.updates.installNow,
    report: desktop.saveReport,
    choose_folder: chooseFolder,
    back_up: async () => (await shop("POST", "backups", {})).backups.length,
    restore: restoreTheLastOne,
  };
  for (const [id, ask] of Object.entries(asks)) {
    element(id).addEventListener("click", async () => {
      element("answer").textContent = await ask().then(
        (answer) => `${id}: ${JSON.stringify(answer ?? "done")}`,
        (problem) => `${id}: ${problem.code}`,
      );
      await Promise.all([showProgram(), showBackups()]);
    });
  }
  element("program").hidden = false;
}

// With no `await`: WebKit stops the window that opened this one when it closes before that ends.
Promise.all([readSales(), desktop && showProgram(), desktop && showBackups()]);
