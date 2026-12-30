//! The backend as a process: started with one line, read line by line, ended by closing its input.

use std::io::{self, Write};
use std::path::Path;
use std::process::{Child, ChildStderr, ChildStdout, Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

const TIME_TO_END: Duration = Duration::from_secs(10);

/// A process that is asked to end before it is ended.
pub struct BackendProcess(Child);

impl BackendProcess {
    /// Start `program` and give it its first line. One that ended before reading it is told by how
    /// it ended.
    ///
    /// # Errors
    /// When the program is not there, or the system does not let it run.
    pub fn start(program: &Path, first_line: &str) -> io::Result<Self> {
        let mut command = Command::new(program);
        command.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            command.creation_flags(CREATE_NO_WINDOW);
        }
        let mut process = command.spawn()?;
        if let Some(input) = process.stdin.as_mut() {
            let _ = writeln!(input, "{first_line}").and_then(|()| input.flush());
        }
        Ok(Self(process))
    }

    /// What it says, once.
    pub fn output(&mut self) -> Option<ChildStdout> {
        self.0.stdout.take()
    }

    /// Where it writes what goes wrong, once.
    pub fn errors(&mut self) -> Option<ChildStderr> {
        self.0.stderr.take()
    }

    /// Close its input, which asks it to end, and end it ten seconds later. How it ended.
    pub fn stop(&mut self) -> String {
        let asked = Instant::now();
        drop(self.0.stdin.take());
        while asked.elapsed() < TIME_TO_END {
            match self.0.try_wait() {
                Ok(None) => thread::sleep(Duration::from_millis(20)),
                Ok(Some(status)) => return status.to_string(),
                Err(error) => return error.to_string(),
            }
        }
        let _ = self.0.kill();
        let _ = self.0.wait();
        "it did not answer, so it was ended".to_owned()
    }
}
