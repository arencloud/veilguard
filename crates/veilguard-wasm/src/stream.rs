//! Deterministic lifecycle shared by native tests and the Wasm adapter.

use crate::config::FIXTURE;

/// Adapter obligation, never an inspection result for arbitrary traffic.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Outcome {
    /// Hold headers and accumulate body within the host buffer.
    Hold,
    /// Release the complete validated message once.
    Release,
    /// Deny without forwarding the protected message.
    Deny,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum State {
    Initial,
    Buffering,
    Complete,
    Denied,
}

/// Per-direction state, with no owned payload and no cross-stream global state.
pub struct Stream {
    state: State,
    limit: usize,
    observed: usize,
}

impl Stream {
    /// Create an isolated lifecycle for one direction.
    #[must_use]
    pub const fn new(limit: usize) -> Self {
        Self {
            state: State::Initial,
            limit,
            observed: 0,
        }
    }

    /// Begin holding a supported message with a body.
    pub fn headers(&mut self, supported: bool, end: bool) -> Outcome {
        if self.state != State::Initial || !supported || end {
            return self.deny();
        }
        self.state = State::Buffering;
        Outcome::Hold
    }

    /// Inspect callback size before asking the host to copy any payload bytes.
    pub fn progress(&mut self, size: usize, end: bool) -> Outcome {
        self.progress_for_length(size, end, Some(FIXTURE.len()))
    }

    pub(crate) fn progress_for_length(
        &mut self,
        size: usize,
        end: bool,
        expected: Option<usize>,
    ) -> Outcome {
        if self.state != State::Buffering || size > self.limit || size < self.observed {
            return self.deny();
        }
        self.observed = size;
        if end && (size == 0 || expected.is_some_and(|n| n != size)) {
            return self.deny();
        }
        Outcome::Hold
    }

    /// Validate the complete body; only the fixed fixture may be released.
    pub fn finish(&mut self, bytes: &[u8]) -> Outcome {
        if bytes != FIXTURE {
            return self.deny();
        }
        self.complete(bytes.len())
    }

    /// Finalize after the adapter has validated the complete buffer.
    pub(crate) fn complete(&mut self, size: usize) -> Outcome {
        if self.state != State::Buffering || size != self.observed || size == 0 {
            return self.deny();
        }
        self.state = State::Complete;
        Outcome::Release
    }

    /// Terminal denial, also used for timeouts, trailers, and host errors.
    pub fn deny(&mut self) -> Outcome {
        self.state = State::Denied;
        Outcome::Deny
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_chunk_boundary_holds_until_complete_and_releases_only_once() {
        for split in 0..=FIXTURE.len() {
            let mut stream = Stream::new(64);
            assert_eq!(stream.headers(true, false), Outcome::Hold);
            assert_eq!(stream.progress(split, false), Outcome::Hold);
            assert_eq!(stream.progress(FIXTURE.len(), true), Outcome::Hold);
            assert_eq!(stream.finish(FIXTURE), Outcome::Release);
            assert_eq!(stream.finish(FIXTURE), Outcome::Deny);
        }
    }

    #[test]
    fn rejects_last_byte_change_size_limit_and_nonmonotonic_callbacks() {
        let mut changed = FIXTURE.to_vec();
        *changed.last_mut().unwrap() = b'!';
        let mut stream = Stream::new(64);
        stream.headers(true, false);
        stream.progress(changed.len(), true);
        assert_eq!(stream.finish(&changed), Outcome::Deny);
        for (first, second) in [(1, 65), (30, 29)] {
            let mut stream = Stream::new(64);
            stream.headers(true, false);
            stream.progress(first, false);
            assert_eq!(stream.progress(second, false), Outcome::Deny);
        }
    }

    #[test]
    fn rejects_empty_unsupported_trailer_only_and_out_of_order_messages() {
        for (supported, end) in [(false, false), (true, true)] {
            assert_eq!(Stream::new(64).headers(supported, end), Outcome::Deny);
        }
        assert_eq!(Stream::new(64).finish(FIXTURE), Outcome::Deny);
        assert_eq!(Stream::new(64).progress(1, false), Outcome::Deny);
    }

    #[test]
    fn concurrent_streams_are_independent() {
        let mut a = Stream::new(64);
        let mut b = Stream::new(64);
        a.headers(true, false);
        b.headers(true, false);
        a.deny();
        b.progress(FIXTURE.len(), true);
        assert_eq!(b.finish(FIXTURE), Outcome::Release);
        assert_eq!(a.progress(FIXTURE.len(), true), Outcome::Deny);
    }
}
