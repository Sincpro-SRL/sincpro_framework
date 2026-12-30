//! How many times a backend that ends by itself is started again.

use std::time::{Duration, Instant};

const WITHIN: Duration = Duration::from_mins(1);
const LIMIT: usize = 3;

/// The last times it was started again.
#[derive(Debug, Default)]
pub struct Restarts(Vec<Instant>);

impl Restarts {
    /// Whether to start it again at `now`: three times in a minute, and then the person decides.
    pub fn allow(&mut self, now: Instant) -> bool {
        self.0.retain(|before| now.duration_since(*before) < WITHIN);
        if self.0.len() >= LIMIT {
            return false;
        }
        self.0.push(now);
        true
    }
}

#[cfg(test)]
mod tests {
    use std::time::{Duration, Instant};

    use super::Restarts;

    #[test]
    fn three_times_in_a_minute_and_again_when_the_minute_passed() {
        let mut restarts = Restarts::default();
        let first = Instant::now();
        let at = |seconds| first + Duration::from_secs(seconds);
        let answers: Vec<bool> =
            [0, 1, 2, 3, 61, 62].map(|seconds| restarts.allow(at(seconds))).into();
        assert_eq!(answers, [true, true, true, false, true, true]);
    }
}
