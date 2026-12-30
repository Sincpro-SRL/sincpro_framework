// What a person reads, in the language of their system. A function takes what is not the same twice.

export const language = navigator.language.toLowerCase().startsWith("es") ? "es" : "en";
const written = (moment) =>
  moment.toLocaleString(language, { dateStyle: "long", timeStyle: "short" });

const english = {
  preparing: "Preparing…",
  step: (name, number, of) => `Preparing your data: ${name} (${number} of ${of})`,
  slow: "It is taking longer than usual. The first opening after an update can.",
  installing: (version) => `Installing version ${version}…`,
  number: (trace) => `Number of this error: ${trace}`,
  details: "Details for support",
  tryAgain: "Try again",
  installAgain: (version) => `Install version ${version} again`,
  goBack: (version) => `Back to version ${version}`,
  openCopy: (version) => `Open the copy of version ${version}`,
  openBackup: (moment) => `Open the backup of ${written(moment)}`,
  chooseBackup: "Choose a backup…",
  openFolder: "Open the folder of the settings",
  look: "Look for a new version",
  update: (version) => `Install version ${version}`,
  downloading: (received) => `Downloading… ${received} %`,
  saveReport: "Save a report",
  saved: (path) => `The report was saved. Send it to who helps you with this program:\n${path}`,
  noNews: "There is no newer version.",
  problems: {
    no_answer: "The server of the updates did not answer. Is there internet?",
    not_verified: "What was downloaded is not the original version, so it was not installed.",
    nothing_to_install: "There is no other version to install.",
    failed: "It could not be done. The report says why.",
  },
  failures: {
    configuration_invalid: () => [
      "A setting cannot be used",
      "Correct it in the file of the settings, and try again. Nothing of yours was changed.",
    ],
    migration_failed: () => [
      "The update could not prepare your data",
      "Your data is as it was before the update: nothing was lost.",
    ],
    data_is_newer: ({ needs }) => [
      needs ? `Your data was saved by version ${needs}` : "Your data was saved by a later version",
      "This version does not know how to read it. Install the later one, or open the copy that was made before the update: what was done since then is not in the copy, and it is not deleted.",
    ],
    data_is_damaged: () => [
      "Your data cannot be read",
      "Nothing was changed. You can open a backup, without what was saved after it; what there is now is not deleted. If you have none, save a report and ask for help before doing anything else.",
    ],
    backup_refused: () => [
      "That backup was not opened",
      "It may be of another program, of a later version, or not be whole. Your data is as it was: with “Try again” it opens.",
    ],
    disk_is_full: () => [
      "There is no room on the disk",
      "Before preparing your data a copy of it is made. Free some room and try again.",
    ],
    installation_unfinished: () => [
      "The installation of this version did not finish",
      "Install it again. Your data was not touched.",
    ],
    could_not_start: () => ["The program could not start", "Nothing you saved was lost."],
  },
};

const spanish = {
  preparing: "Preparando…",
  step: (name, number, of) => `Preparando tus datos: ${name} (${number} de ${of})`,
  slow: "Está tardando más de lo normal. La primera vez después de una actualización puede pasar.",
  installing: (version) => `Instalando la versión ${version}…`,
  number: (trace) => `Número de este error: ${trace}`,
  details: "Detalles para soporte",
  tryAgain: "Intentar de nuevo",
  installAgain: (version) => `Instalar de nuevo la versión ${version}`,
  goBack: (version) => `Volver a la versión ${version}`,
  openCopy: (version) => `Abrir la copia de la versión ${version}`,
  openBackup: (moment) => `Abrir la copia de seguridad del ${written(moment)}`,
  chooseBackup: "Elegir una copia de seguridad…",
  openFolder: "Abrir la carpeta de los ajustes",
  look: "Buscar una versión nueva",
  update: (version) => `Instalar la versión ${version}`,
  downloading: (received) => `Descargando… ${received} %`,
  saveReport: "Guardar un reporte",
  saved: (path) => `El reporte se guardó. Envíalo a quien te ayuda con este programa:\n${path}`,
  noNews: "No hay una versión más nueva.",
  problems: {
    no_answer: "El servidor de las actualizaciones no respondió. ¿Hay internet?",
    not_verified: "Lo que se descargó no es la versión original, así que no se instaló.",
    nothing_to_install: "No hay otra versión para instalar.",
    failed: "No se pudo hacer. El reporte dice por qué.",
  },
  failures: {
    configuration_invalid: () => [
      "Hay un ajuste que no se puede usar",
      "Corrígelo en el archivo de los ajustes e intenta de nuevo. Nada tuyo cambió.",
    ],
    migration_failed: () => [
      "La actualización no pudo preparar tus datos",
      "Tus datos están como antes de la actualización: no se perdió nada.",
    ],
    data_is_newer: ({ needs }) => [
      needs
        ? `Tus datos se guardaron con la versión ${needs}`
        : "Tus datos se guardaron con una versión posterior",
      "Esta versión no sabe leerlos. Instala la posterior, o abre la copia que se hizo antes de actualizar: lo que hiciste después no está en la copia, y no se borra.",
    ],
    data_is_damaged: () => [
      "No se pueden leer tus datos",
      "No se cambió nada. Puedes abrir una copia de seguridad, sin lo que guardaste después; lo que hay ahora no se borra. Si no tienes ninguna, guarda un reporte y pide ayuda antes de hacer otra cosa.",
    ],
    backup_refused: () => [
      "Esa copia de seguridad no se abrió",
      "Puede ser de otro programa, de una versión posterior, o no estar completa. Tus datos están como estaban: con «Intentar de nuevo» se abren.",
    ],
    disk_is_full: () => [
      "No hay espacio en el disco",
      "Antes de preparar tus datos se hace una copia. Libera espacio e intenta de nuevo.",
    ],
    installation_unfinished: () => [
      "La instalación de esta versión no terminó",
      "Instálala de nuevo. Tus datos no se tocaron.",
    ],
    could_not_start: () => ["El programa no pudo abrir", "No se perdió nada de lo que guardaste."],
  },
};

export const texts = language === "es" ? spanish : english;
