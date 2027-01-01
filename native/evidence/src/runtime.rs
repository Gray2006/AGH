//! Live task transitions and framed writes. Host owns authorization and the file lock.
use pyo3::exceptions::{PyIOError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyBytes;

#[pyclass]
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

#[pymethods]
impl TaskCursor {
    #[new]
    fn new(
        total: usize,
        calls: usize,
        max_retries: usize,
        tokens: u64,
        initial: u64,
    ) -> PyResult<Self> {
        if initial > tokens || calls == 0 {
            return Err(PyValueError::new_err("invalid planner usage"));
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

    fn reserve(&mut self) -> PyResult<(usize, usize, u64, &'static str)> {
        if self.pending || self.index >= self.total {
            return Err(PyValueError::new_err("no reservable task"));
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

    fn settle(&mut self, index: usize, retry: usize, used: u64, again: bool) -> PyResult<()> {
        if !self.pending
            || (index, retry) != (self.index, self.retry)
            || used > self.remaining
            || (again && retry >= self.max_retries)
        {
            return Err(PyValueError::new_err("invalid completion"));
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

#[pyfunction]
pub fn append_frame(file: &Bound<'_, PyAny>, frame: &[u8]) -> PyResult<()> {
    if frame.last() != Some(&b'\n') || frame.len() < 2 || frame[..frame.len() - 1].contains(&b'\n')
    {
        return Err(PyValueError::new_err("expected one JSONL frame"));
    }
    let size = file.call_method1("seek", (0, 2))?.extract::<u64>()?;
    let separator = if size > 0 {
        file.call_method1("seek", (-1, 2))?;
        let last = file.call_method1("read", (1,))?;
        let tail = last.cast::<PyBytes>()?.as_bytes();
        if tail.len() != 1 {
            return Err(PyIOError::new_err("missing log tail"));
        }
        tail != b"\n"
    } else {
        false
    };
    let mut buffer = Vec::new();
    let data = if separator {
        buffer.push(b'\n');
        buffer.extend_from_slice(frame);
        &buffer[..]
    } else {
        frame
    };
    let n = file
        .call_method1("write", (PyBytes::new(file.py(), data),))?
        .extract::<usize>()?;
    if n != data.len() {
        return Err(PyIOError::new_err(
            "short event log write; reopen and verify",
        ));
    }
    file.call_method0("flush")?;
    Ok(())
}
