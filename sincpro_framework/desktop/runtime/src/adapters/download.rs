//! A file of the internet, received in as many pieces as the connection needs.

use std::fs::{File, OpenOptions};
use std::io::{Seek, SeekFrom, Write};
use std::path::Path;
use std::thread;
use std::time::Duration;

use reqwest::header::RANGE;
use reqwest::{Client, StatusCode, Url};
use tauri::async_runtime::spawn_blocking;

use crate::domain::error::RuntimeError;

/// A line that is cut says nothing: what waits for it would wait for ever.
const WITH_NOTHING_NEW: Duration =
    if cfg!(test) { Duration::from_millis(300) } else { Duration::from_secs(30) };
const UNTIL_IT_COMES_BACK: Duration =
    if cfg!(test) { Duration::from_millis(1) } else { Duration::from_secs(3) };

impl From<reqwest::Error> for RuntimeError {
    fn from(error: reqwest::Error) -> Self {
        Self::NoAnswer(error.to_string())
    }
}

/// Add to `file` what it has not. A server that knows nothing of pieces gives it all again.
async fn receive(
    client: &Client,
    address: &Url,
    file: &mut File,
    received: &(impl Fn(u8) + Sync),
) -> Result<(), RuntimeError> {
    let mut there_is = file.metadata()?.len();
    let mut request = client.get(address.clone());
    if there_is > 0 {
        request = request.header(RANGE, format!("bytes={there_is}-"));
    }
    let mut answer = request.send().await?;
    if answer.status() == StatusCode::RANGE_NOT_SATISFIABLE {
        return Ok(()); // nothing is missing
    }
    answer = answer.error_for_status()?;
    if answer.status() != StatusCode::PARTIAL_CONTENT {
        file.set_len(0)?;
        file.rewind()?;
        there_is = 0;
    }
    let size = answer.content_length().map(|rest| there_is + rest);
    while let Some(piece) = answer.chunk().await? {
        file.write_all(&piece)?;
        there_is += piece.len() as u64;
        if let Some(hundredths) = size.and_then(|size| (there_is * 100).checked_div(size)) {
            received(u8::try_from(hundredths.min(100)).unwrap_or(100));
        }
    }
    Ok(())
}

/// Write in `path` what is at `address`, from where it was left: a minute ago or yesterday.
/// `received` hears how much there is, in hundredths.
///
/// Each time it is cut it goes on by itself, while it receives something more. Whether it is what
/// was published is told by its signature, and not here.
///
/// # Errors
/// `NoAnswer` when the network goes: what there is stays, for the next time. Any other is of the
/// disk.
pub async fn from_where_it_was(
    address: &Url,
    path: &Path,
    received: impl Fn(u8) + Sync,
) -> Result<(), RuntimeError> {
    let client = Client::builder()
        .user_agent(concat!(env!("CARGO_PKG_NAME"), "/", env!("CARGO_PKG_VERSION")))
        .connect_timeout(WITH_NOTHING_NEW)
        .read_timeout(WITH_NOTHING_NEW)
        .build()?;
    // Not to append: Windows never empties a file that was opened for that.
    let mut file = OpenOptions::new().create(true).write(true).truncate(false).open(path)?;
    file.seek(SeekFrom::End(0))?;
    loop {
        let there_was = file.metadata()?.len();
        match receive(&client, address, &mut file, &received).await {
            Err(RuntimeError::NoAnswer(_)) if file.metadata()?.len() > there_was => {
                spawn_blocking(|| thread::sleep(UNTIL_IT_COMES_BACK)).await?;
            }
            ended => return ended,
        }
    }
}

#[cfg(test)]
mod tests {
    use std::fs;
    use std::io::{BufRead, BufReader, Write};
    use std::net::TcpListener;
    use std::path::PathBuf;
    use std::sync::Mutex;
    use std::thread::{self, JoinHandle};

    use reqwest::Url;
    use tauri::async_runtime::block_on;

    use super::{WITH_NOTHING_NEW, from_where_it_was};
    use crate::domain::error::RuntimeError;

    const PACKAGE: &[u8] = b"a signed package, long enough to be cut in some places";

    /// How a question is answered.
    #[derive(Clone, Copy)]
    enum Line {
        /// The line is cut after so many bytes.
        CutAfter(usize),
        /// Nothing more is heard after so many bytes, and nobody hangs up.
        MuteAfter(usize),
        /// The server knows nothing of pieces, and gives it all.
        Whole,
    }

    /// From which byte the next one that calls asks, when it says it.
    fn answer(listener: &TcpListener, line: Line) -> Option<usize> {
        let (mut connection, _) = listener.accept().unwrap();
        let said = BufReader::new(&connection).lines().map_while(Result::ok);
        let headers: Vec<String> = said.take_while(|header| !header.is_empty()).collect();
        let asked = headers.iter().find_map(|header| {
            let range = header.to_lowercase().strip_prefix("range: bytes=")?.to_owned();
            range.strip_suffix('-')?.parse().ok()
        });

        let from = if matches!(line, Line::Whole) { 0 } else { asked.unwrap_or(0) };
        let rest = &PACKAGE[from..];
        let status = match asked {
            Some(from) if from > 0 && rest.is_empty() => "416 Range Not Satisfiable",
            Some(_) if !matches!(line, Line::Whole) => "206 Partial Content",
            _ => "200 OK",
        };
        let headers = format!("HTTP/1.1 {status}\r\ncontent-length: {}\r\n\r\n", rest.len());
        connection.write_all(headers.as_bytes()).unwrap();
        let (Line::CutAfter(size) | Line::MuteAfter(size)) = line else {
            connection.write_all(rest).unwrap();
            return asked;
        };
        connection.write_all(&rest[..size.min(rest.len())]).unwrap();
        if matches!(line, Line::MuteAfter(_)) {
            // It hangs up much later. The next one that calls is answered meanwhile.
            thread::spawn(move || {
                thread::sleep(WITH_NOTHING_NEW * 10);
                drop(connection);
            });
        }
        asked
    }

    /// Answers a question with each of `lines`. Once it ends, it says from where each one asked.
    #[expect(deprecated, reason = "it is the one the updater asks with")]
    fn server(lines: &'static [Line]) -> (Url, JoinHandle<Vec<Option<usize>>>) {
        let _ = rustls::crypto::ring::default_provider().install_default();
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = format!("http://{}/", listener.local_addr().unwrap());
        let served = thread::spawn(move || {
            lines.iter().map(|line| answer(&listener, *line)).collect()
        });
        (address.parse().unwrap(), served)
    }

    /// Where a file is downloaded, with what is there of it since yesterday.
    fn part(there_is: &[u8]) -> PathBuf {
        let path = std::env::temp_dir().join(format!("part{}", uuid::Uuid::new_v4()));
        fs::write(&path, there_is).unwrap();
        path
    }

    #[test]
    fn what_is_cut_goes_on_from_where_it_was() {
        let (address, served) =
            server(&[Line::CutAfter(10), Line::MuteAfter(15), Line::CutAfter(usize::MAX)]);
        let path = part(b"");
        let heard = Mutex::new(Vec::new());
        let received = |hundredths| heard.lock().unwrap().push(hundredths);

        block_on(from_where_it_was(&address, &path, received)).unwrap();

        assert_eq!(served.join().unwrap(), [None, Some(10), Some(25)]);
        assert_eq!(fs::read(&path).unwrap(), PACKAGE);
        let heard = heard.into_inner().unwrap();
        assert!(heard.is_sorted() && heard.last() == Some(&100), "{heard:?}");
        fs::remove_file(path).unwrap();
    }

    #[test]
    fn what_was_left_yesterday_goes_on_today() {
        for there_is in [&PACKAGE[..20], PACKAGE] {
            let (address, served) = server(&[Line::CutAfter(usize::MAX)]);
            let path = part(there_is);
            block_on(from_where_it_was(&address, &path, |_| {})).unwrap();
            assert_eq!(served.join().unwrap(), [Some(there_is.len())]);
            assert_eq!(fs::read(&path).unwrap(), PACKAGE);
            fs::remove_file(path).unwrap();
        }
    }

    #[test]
    fn a_server_that_knows_nothing_of_pieces_gives_it_all_again() {
        let (address, served) = server(&[Line::Whole]);
        let path = part(&PACKAGE[..20]);
        block_on(from_where_it_was(&address, &path, |_| {})).unwrap();
        assert_eq!(served.join().unwrap(), [Some(20)]);
        assert_eq!(fs::read(&path).unwrap(), PACKAGE);
        fs::remove_file(path).unwrap();
    }

    #[test]
    fn when_nothing_more_arrives_it_says_so_and_what_there_is_stays() {
        let (address, served) = server(&[Line::CutAfter(10), Line::CutAfter(0)]);
        let path = part(b"");
        let is_no_answer = |address| {
            let ended = block_on(from_where_it_was(address, &path, |_| {}));
            matches!(ended, Err(RuntimeError::NoAnswer(_)))
        };

        assert!(is_no_answer(&address));
        assert_eq!(served.join().unwrap(), [None, Some(10)]);
        assert!(is_no_answer(&address), "nobody listens there now");
        assert_eq!(fs::read(&path).unwrap(), &PACKAGE[..10]);
        fs::remove_file(path).unwrap();
    }
}
