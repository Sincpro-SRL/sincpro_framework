//! The scale of the shop: a program in another language that is always on.
//!
//! It is told its port and its key in the first line of its input, and ends when that input closes.
//! Built with `rustc --edition 2024 -O tools/scale.rs -o tools/scale`.

use std::io::{BufRead, BufReader, Write, stdin};
use std::net::{TcpListener, TcpStream};
use std::{process, thread};

/// What follows `name` in a line of JSON, up to its comma or its quote.
fn value<'line>(line: &'line str, name: &str) -> &'line str {
    let after = line.split_once(&format!("\"{name}\":")).expect("the contract has it").1;
    after.trim_start_matches([' ', '"']).split([',', '"', '}']).next().unwrap_or_default()
}

fn answer(mut asked: TcpStream, key: &str) -> std::io::Result<()> {
    let wanted = format!("authorization: bearer {}", key.to_lowercase());
    let mut brings_the_key = false;
    for line in BufReader::new(asked.try_clone()?).lines() {
        let line = line?;
        brings_the_key |= line.to_lowercase() == wanted;
        if line.is_empty() {
            break;
        }
    }
    let (status, body) =
        if brings_the_key { ("200 OK", "{\"grams\": 250}") } else { ("403 Forbidden", "{}") };
    let size = body.len();
    write!(asked, "HTTP/1.1 {status}\r\ncontent-length: {size}\r\nconnection: close\r\n\r\n{body}")
}

fn main() -> std::io::Result<()> {
    let mut launch = String::new();
    stdin().read_line(&mut launch)?;
    let key = value(&launch, "key").to_owned();
    let listener = TcpListener::bind(("127.0.0.1", value(&launch, "port").parse().unwrap()))?;
    thread::spawn(|| {
        while stdin().read_line(&mut String::new()).is_ok_and(|size| size > 0) {}
        process::exit(0);
    });
    for asked in listener.incoming() {
        answer(asked?, &key).unwrap_or_default();
    }
    Ok(())
}
