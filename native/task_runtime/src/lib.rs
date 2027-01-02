#![forbid(unsafe_code)]
pub mod graph;
pub mod learning;
pub type ContractResult<T> = Result<T, &'static str>;

pub struct TaskCursor {
    total: usize,
    index: usize,
    retry: usize,
    max_retries: usize,
    calls: usize,
    remaining: u64,
    limited: bool,
    pending: bool,
}
impl TaskCursor {
    pub fn new(
        total: usize,
        calls: usize,
        max_retries: usize,
        tokens: u64,
        initial: u64,
    ) -> ContractResult<Self> {
        if initial > tokens || calls == 0 {
            return Err("invalid planner usage");
        }
        Ok(Self {
            total,
            index: 0,
            retry: 0,
            max_retries,
            calls: calls - 1,
            remaining: tokens - initial,
            limited: tokens > 0,
            pending: false,
        })
    }

    pub fn reserve(&mut self) -> ContractResult<(usize, usize, u64, &'static str)> {
        if self.pending || self.index >= self.total {
            return Err("no reservable task");
        }
        let reason = if self.calls == 0 {
            "call_budget"
        } else if self.limited && self.remaining == 0 {
            "token_budget"
        } else {
            self.calls -= 1;
            self.pending = true;
            ""
        };
        Ok((self.index, self.retry, self.remaining, reason))
    }

    pub fn settle(
        &mut self,
        index: usize,
        retry: usize,
        used: u64,
        again: bool,
    ) -> ContractResult<()> {
        if !self.pending
            || (index, retry) != (self.index, self.retry)
            || used > self.remaining
            || (again && retry >= self.max_retries)
        {
            return Err("invalid completion");
        }
        self.pending = false;
        self.remaining -= used;
        if again {
            self.retry += 1;
        } else {
            self.index += 1;
            self.retry = 0;
        }
        Ok(())
    }
}

#[test]
fn boundary_contract() {
    for limit in 1..100 {
        let mut state = TaskCursor::new(100, limit, 1, 100, 0).unwrap();
        for i in 0..limit - 1 {
            assert_eq!(state.reserve().unwrap(), (i, 0, 100 - i as u64, ""));
            assert!(state.reserve().is_err());
            assert!(state.settle(i, 0, 101, false).is_err());
            state.settle(i, 0, 1, false).unwrap();
        }
        assert_eq!(state.reserve().unwrap().3, "call_budget");
    }
}
