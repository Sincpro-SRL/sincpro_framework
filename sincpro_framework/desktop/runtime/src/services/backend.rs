//! The life of the backend: started, heard, started again when it ends by itself, and closed.

use std::io::{BufRead, BufReader, Read};
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::thread;
use std::time::Instant;

use tauri::{AppHandle, Manager};
use uuid::Uuid;

use crate::adapters::installer::{Copied, copied};
use crate::domain::contract::{
    BackendState, CONTRACT, Failure, FailureCode, Launch, OpenedData,
};
use crate::domain::installation::Installation;
use crate::domain::product::Product;
use crate::domain::restarts::Restarts;
use crate::infrastructure::backend_process::BackendProcess;
use crate::infrastructure::log::Log;
use crate::services::screens;

/// What the backend writes that is not of the contract: `logs/output.log`.
pub struct Output(pub Log);

struct InPlay {
    start: u64,
    process: Option<BackendProcess>,
    state: BackendState,
    restarts: Restarts,
}

/// The backend in play.
pub struct Backend {
    key: String,
    in_play: Mutex<InPlay>,
}

impl Default for Backend {
    /// None started yet. The key is of this opening of the program: a backend that is started again
    /// has the same one, so the screens that are open go on.
    fn default() -> Self {
        let in_play = InPlay {
            start: 0,
            process: None,
            state: BackendState::starting(),
            restarts: Restarts::default(),
        };
        Self { key: Uuid::new_v4().to_string(), in_play: Mutex::new(in_play) }
    }
}

impl Backend {
    fn lock(&self) -> MutexGuard<'_, InPlay> {
        self.in_play.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

fn each_line(from: impl Read, mut heard: impl FnMut(&[u8])) {
    let mut from = BufReader::new(from);
    let mut line = Vec::new();
    while matches!(from.read_until(b'\n', &mut line), Ok(size) if size > 0) {
        heard(line.trim_ascii_end());
        line.clear();
    }
}

fn did_not_start(code: FailureCode, message: String) -> BackendState {
    BackendState::Failed(Failure {
        code,
        message,
        trace_id: None,
        restored: None,
        needs: None,
        copy_of: None,
        backup: None,
    })
}

/// What the backend of `start` said; one of an older start is not heard.
fn said(handle: &AppHandle, start: u64, state: &BackendState) {
    let backend = handle.state::<Backend>();
    {
        let mut in_play = backend.lock();
        if in_play.start != start {
            return;
        }
        in_play.state = state.clone();
    }
    match state {
        BackendState::Preparing { .. } => {}
        BackendState::Ready { port, version, .. } => {
            handle.state::<Log>().say(&format!("the backend {version} is ready on {port}"));
            screens::open(handle, *port, &backend.key);
        }
        BackendState::Failed(failure) => {
            handle
                .state::<Log>()
                .say(&format!("the backend did not start: {:?}", failure.code));
            screens::show_own_page(handle);
        }
    }
}

/// The backend of `start` ended.
///
/// 1. It was asked to, or it said why it did not start: nothing to do.
/// 2. It was working: it is started again, and the screens stay where they are.
///
/// Final: it ended before being ready, or for the fourth time in a minute: the own page says so.
fn ended(handle: &AppHandle, start: u64) {
    let backend = handle.state::<Backend>();
    let mut process = {
        let mut in_play = backend.lock();
        if in_play.start != start || matches!(in_play.state, BackendState::Failed(_)) {
            return;
        }
        let Some(process) = in_play.process.take() else { return };
        process
    };
    let message = format!("the backend ended by itself: {}", process.stop());
    handle.state::<Log>().say(&message);

    let starts_again = {
        let mut in_play = backend.lock();
        let was_working = matches!(in_play.state, BackendState::Ready { .. });
        was_working && in_play.restarts.allow(Instant::now())
    };
    if starts_again {
        self::start(handle, OpenedData::AsItIs);
    } else {
        said(handle, start, &did_not_start(FailureCode::CouldNotStart, message));
    }
}

fn follow(handle: &AppHandle, start: u64, mut process: BackendProcess) -> BackendProcess {
    if let Some(output) = process.output() {
        let handle = handle.clone();
        thread::spawn(move || {
            each_line(output, |line| match serde_json::from_slice(line) {
                Ok(state) => said(&handle, start, &state),
                Err(_) => handle.state::<Output>().0.write_line(line),
            });
            ended(&handle, start);
        });
    }
    if let Some(errors) = process.errors() {
        let handle = handle.clone();
        thread::spawn(move || {
            each_line(errors, |line| handle.state::<Output>().0.write_line(line));
        });
    }
    process
}

/// Close the backend and wait until it ends: nothing of it is running afterwards.
pub fn stop(handle: &AppHandle) {
    let Some(mut process) = handle.state::<Backend>().lock().process.take() else { return };
    let asked = Instant::now();
    let how = process.stop();
    let time = asked.elapsed().as_millis();
    handle.state::<Log>().say(&format!("the backend was closed in {time} ms: {how}"));
}

/// The backend running, or why there is none. Half of a program is not started: without all of its
/// migrations it would open the data as it is.
fn process_of(
    installation: &Installation,
    program: &str,
    launch: &Launch,
) -> Result<BackendProcess, (FailureCode, String)> {
    let being_installed = installation.being_installed();
    if copied(&being_installed) == Copied::Half {
        let message = format!("its installer did not end: {}", being_installed.display());
        return Err((FailureCode::InstallationUnfinished, message));
    }
    let program = installation.backend(program);
    let line = serde_json::to_string(launch).unwrap_or_default();
    BackendProcess::start(&program, &line).map_err(|error| {
        (FailureCode::CouldNotStart, format!("{}: {error}", program.display()))
    })
}

/// Start the backend on `data`.
///
/// It returns at once: what the backend says decides what the window shows.
pub fn start(handle: &AppHandle, data: OpenedData) {
    stop(handle);
    let backend = handle.state::<Backend>();
    let installation = handle.state::<Installation>();
    let launch = Launch {
        contract: CONTRACT,
        key: backend.key.clone(),
        program_folder: installation.program_folder.clone(),
        data_folder: installation.data_folder.clone(),
        use_copy: data == OpenedData::Copy,
        restore: match data {
            OpenedData::Backup(file) => Some(file),
            _ => None,
        },
    };

    let mut in_play = backend.lock();
    in_play.start += 1;
    in_play.state = BackendState::starting();
    let start = in_play.start;
    match process_of(&installation, &handle.state::<Product>().backend, &launch) {
        Ok(process) => in_play.process = Some(follow(handle, start, process)),
        Err((code, message)) => {
            drop(in_play);
            said(handle, start, &did_not_start(code, message));
        }
    }
}

/// Close the backend and open the program again, from its first screen.
///
/// Asked twice it is done once: the page that asked is left before it is answered, and Tauri asks
/// again by another way.
pub fn restart(handle: &AppHandle) {
    {
        let backend = handle.state::<Backend>();
        let mut in_play = backend.lock();
        if !matches!(in_play.state, BackendState::Ready { .. }) {
            return;
        }
        in_play.state = BackendState::starting();
    }
    screens::show_own_page(handle);
    start(handle, OpenedData::AsItIs);
}

/// The last thing the backend said.
pub fn state(handle: &AppHandle) -> BackendState {
    handle.state::<Backend>().lock().state.clone()
}
