//! Live task transitions and framed writes. Host owns authorization and the file lock.
use pyo3::exceptions::{PyIOError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyBytes;

#[pyclass]
pub struct TaskCursor(task_runtime::TaskCursor);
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
        task_runtime::TaskCursor::new(total, calls, max_retries, tokens, initial)
            .map(Self)
            .map_err(PyValueError::new_err)
    }
    fn reserve(&mut self) -> PyResult<(usize, usize, u64, &'static str)> {
        self.0.reserve().map_err(PyValueError::new_err)
    }
    fn settle(&mut self, index: usize, retry: usize, used: u64, again: bool) -> PyResult<()> {
        self.0
            .settle(index, retry, used, again)
            .map_err(PyValueError::new_err)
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
