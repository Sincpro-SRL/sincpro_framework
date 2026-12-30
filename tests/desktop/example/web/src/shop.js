// The screens of the shop: they sell over the API, and ask the runtime about the program itself.
const element = (id) => document.getElementById(id);

const post = (path, body) =>
  fetch(`/api/shop/${path}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  }).then((answer) => answer.json());

async function readSales() {
  const answer = await fetch("/api/shop/sales?limit=1000");
  element("count").textContent = String((await answer.json()).sales.length);
}

element("sell").addEventListener("click", async () => {
  await post("sales", { number: Number(element("count").textContent) + 1, total: 1500 });
  await readSales();
});

element("weigh").addEventListener("click", async () => {
  element("grams").textContent = `${(await post("weights", {})).grams} g`;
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

if (desktop) {
  const asks = {
    look: desktop.updates.check,
    download: desktop.updates.download,
    install_on_close: desktop.updates.installOnClose,
    install_now: desktop.updates.installNow,
    report: desktop.saveReport,
  };
  for (const [id, ask] of Object.entries(asks)) {
    element(id).addEventListener("click", async () => {
      element("answer").textContent = await ask().then(
        (answer) => `${id}: ${JSON.stringify(answer ?? "done")}`,
        (problem) => `${id}: ${problem.code}`,
      );
      await showProgram();
    });
  }
  element("program").hidden = false;
  await showProgram();
}

await readSales();
