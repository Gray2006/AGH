#![forbid(unsafe_code)]
mod runtime;
use pyo3::exceptions::{PyTypeError, PyValueError};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString, PyTuple, PyType};
use std::collections::hash_map::Entry;
use std::collections::HashMap;

// First-seen order matters for serialization. A conflict is irreversible within a batch.
#[derive(Default)]
struct State<'a> {
    first: HashMap<&'a str, usize>,
    order: Vec<(usize, Option<&'a str>)>,
    conflicts: Vec<&'a str>,
}

impl<'a> State<'a> {
    fn observe(&mut self, key: &'a str, text: &'a str, position: usize) {
        match self.first.entry(key) {
            Entry::Vacant(entry) => {
                entry.insert(self.order.len());
                self.order.push((position, Some(text)));
            }
            Entry::Occupied(entry) => {
                let prior = &mut self.order[*entry.get()].1;
                if prior.is_some_and(|value| value != text) {
                    *prior = None;
                    self.conflicts.push(key);
                }
            }
        }
    }
}

fn exact(obj: &Bound<'_, PyAny>, cls: &Bound<'_, PyType>) -> PyResult<()> {
    if !obj.get_type().is(cls) {
        return Err(PyTypeError::new_err("INPUT: unexpected claim type"));
    }
    Ok(())
}

// Only called by the private adapter after the regular host verifier.
#[pyfunction]
fn aggregate<'py>(
    py: Python<'py>,
    claims: &Bound<'py, PyDict>,
    verified: &Bound<'py, PyType>,
    candidate: &Bound<'py, PyType>,
    verdict: &Bound<'py, PyType>,
) -> PyResult<(Bound<'py, PyDict>, Bound<'py, PyTuple>)> {
    if claims.len() > 65536 {
        return Err(PyValueError::new_err("LIMIT: too many claims"));
    }
    let mut rows = Vec::with_capacity(claims.len());
    let mut total = 0;
    for (id, claim) in claims.iter() {
        id.cast_exact::<PyString>()?;
        exact(&claim, verified)?;
        let audit = claim.getattr(intern!(py, "verdict"))?;
        exact(&audit, verdict)?;
        if audit
            .getattr(intern!(py, "status"))?
            .cast_exact::<PyString>()?
            .to_str()?
            != "accept"
        {
            return Err(PyValueError::new_err("INPUT: claim not admitted"));
        }
        let item = claim.getattr(intern!(py, "candidate"))?;
        exact(&item, candidate)?;
        let key = item
            .getattr(intern!(py, "claim_key"))?
            .cast_into_exact::<PyString>()?;
        let text = item
            .getattr(intern!(py, "text"))?
            .cast_into_exact::<PyString>()?;
        total += key.to_str()?.len() + text.to_str()?.len();
        if total > 16 * 1024 * 1024 {
            return Err(PyValueError::new_err("LIMIT: claim data"));
        }
        rows.push((key, text));
    }
    let mut state = State {
        first: HashMap::with_capacity(rows.len()),
        order: Vec::with_capacity(rows.len()),
        conflicts: Vec::new(),
    };
    for (i, (key, text)) in rows.iter().enumerate() {
        state.observe(key.to_str()?, text.to_str()?, i);
    }
    let values = PyDict::new(py);
    for (i, value) in state.order {
        if value.is_some() {
            values.set_item(&rows[i].0, &rows[i].1)?;
        }
    }
    state.conflicts.sort_unstable();
    Ok((values, PyTuple::new(py, state.conflicts)?))
}

#[pymodule]
fn agh_evidence(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("API_VERSION", 1)?;
    m.add_class::<runtime::TaskCursor>()?;
    m.add_function(wrap_pyfunction!(runtime::append_frame, m)?)?;
    m.add_function(wrap_pyfunction!(mother, m)?)?;
    m.add_function(wrap_pyfunction!(replay_tasks, m)?)?;
    m.add_function(wrap_pyfunction!(decision, m)?)?;
    m.add_function(wrap_pyfunction!(schedule, m)?)?;
    m.add_function(wrap_pyfunction!(aggregate, m)?)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn conflict_stays_excluded() {
        let mut s = State::default();
        for text in ["a", "a", "b", "a", "c"] {
            s.observe("key", text, 0);
        }
        assert_eq!(s.conflicts, ["key"]);
        assert_eq!(s.order[s.first["key"]].1, None);
    }
    #[test]
    fn preserves_first_position() {
        let mut s = State::default();
        for (i, k) in ["z", "a", "z", ""].iter().enumerate() {
            s.observe(k, "😀", i);
        }
        assert_eq!(s.order.iter().map(|p| p.0).collect::<Vec<_>>(), [0, 1, 3]);
        assert_eq!(s.order[s.first["z"]], (0, Some("😀")));
    }
}

// Deterministic waves. Dependents released in this wave wait for the next.
#[pyfunction]
fn schedule(dependencies: Vec<Vec<usize>>) -> PyResult<Vec<usize>> {
    let n = dependencies.len();
    if n > 65536 || dependencies.iter().map(Vec::len).sum::<usize>() > 1_048_576 {
        return Err(PyValueError::new_err("LIMIT: graph"));
    }
    // Compressed adjacency and one queue. Only sort the newly unlocked wave.
    let mut offsets = vec![0usize; n + 1];
    let mut pending = Vec::with_capacity(n);
    let mut order = Vec::with_capacity(n);
    for (i, deps) in dependencies.iter().enumerate() {
        pending.push(deps.len());
        if deps.is_empty() {
            order.push(i);
        }
        for &d in deps {
            if d >= n {
                return Err(PyValueError::new_err("missing dependency"));
            }
            offsets[d] += 1;
        }
    }
    let mut total = 0;
    for offset in &mut offsets {
        total += *offset;
        *offset = total;
    }
    let mut edges = vec![0; total];
    for (i, deps) in dependencies.iter().enumerate() {
        for &d in deps {
            offsets[d] -= 1;
            edges[offsets[d]] = i;
        }
    }
    let mut start = 0;
    while start < order.len() {
        let end = order.len();
        for pos in start..end {
            let i = order[pos];
            for &j in &edges[offsets[i]..offsets[i + 1]] {
                pending[j] -= 1;
                if pending[j] == 0 {
                    order.push(j);
                }
            }
        }
        order[end..].sort_unstable();
        start = end;
    }
    if order.len() != n {
        return Err(PyValueError::new_err("cyclic dependency"));
    }
    Ok(order)
}

type OptionRules = (String, Vec<(String, String)>);

#[pyfunction]
fn decision(
    required: Vec<String>,
    options: Vec<OptionRules>,
    facts: HashMap<String, String>,
    conflict: bool,
) -> PyResult<(Option<String>, &'static str)> {
    if options.len() > 65536
        || required.len() > 65536
        || facts.len() > 65536
        || options.iter().map(|(_, r)| r.len()).sum::<usize>() > 1_048_576
    {
        return Err(PyValueError::new_err("LIMIT: decision inputs"));
    }
    if conflict {
        return Ok((None, "verified evidence conflict"));
    }
    let mut missing = required.iter().any(|key| !facts.contains_key(key));
    let mut possible = Vec::new();
    for (id, rules) in options {
        if rules
            .iter()
            .any(|(k, v)| facts.get(k).is_some_and(|x| x != v))
        {
            continue;
        }
        missing |= rules.iter().any(|(k, _)| !facts.contains_key(k));
        possible.push((id, !rules.is_empty()));
    }
    Ok(if missing {
        (None, "required evidence missing")
    } else {
        match possible.as_slice() {
            [] => (None, "all options contradicted by verified evidence"),
            [(_, false)] if required.is_empty() => {
                (None, "chosen option has no declared evidence obligation")
            }
            [(id, _)] => (Some(id.clone()), "unique independently verified option"),
            _ => (None, "multiple options compatible with verified evidence"),
        }
    })
}

type Attempt = (String, String, Option<u64>);
/// Read-only replay of task transitions, including retries and externally cancelled prefixes.
/// Host retains all signature, role, evidence and intervention checks.
#[pyfunction]
fn replay_tasks(
    order: Vec<String>,
    attempts: Vec<Attempt>,
    limits: (usize, u64, usize),
    initial: u64,
    stop: &str,
) -> PyResult<(usize, Option<u64>, usize)> {
    let (calls, tokens, retries) = limits;
    let invalid = || PyValueError::new_err("invalid task transition");
    let used_calls = 1 + attempts.len();
    if used_calls > calls
        || initial > tokens
        || order.is_empty()
        || order.iter().collect::<std::collections::HashSet<_>>().len() != order.len()
    {
        return Err(invalid());
    }
    let (mut i, mut retry, mut spent, mut terminal) = (0, 0, Some(initial), None);
    for (id, status, usage) in attempts {
        if terminal.is_some() || order.get(i) != Some(&id) || (tokens > 0 && spent == Some(tokens))
        {
            return Err(invalid());
        }
        spent = match usage {
            Some(u) => Some(spent.and_then(|s| s.checked_add(u)).ok_or_else(invalid)?),
            None => None,
        };
        match (status.as_str(), spent) {
            ("error", None) => terminal = Some("child_failed_unknown_usage"),
            ("unknown_usage", None) => terminal = Some("unknown_usage"),
            ("over_budget", Some(s)) if s > tokens => terminal = Some("token_budget"),
            (_, Some(s)) if s > tokens => return Err(invalid()),
            ("retry", Some(_)) => {
                retry += 1;
                if retry > retries {
                    terminal = Some("retry_limit");
                }
            }
            ("malformed", Some(_)) => terminal = Some("invalid_child_result"),
            ("complete", Some(_)) => {
                i += 1;
                retry = 0;
            }
            _ => return Err(invalid()),
        }
    }
    let ok = if let Some(reason) = terminal {
        reason == stop
    } else {
        match stop {
            "completed" => i == order.len(),
            "call_budget" => i < order.len() && used_calls == calls,
            "token_budget" => i < order.len() && tokens > 0 && spent == Some(tokens),
            "human_intervention" | "invalid_control" | "control_failed" => true,
            _ => false,
        }
    };
    if !ok {
        return Err(invalid());
    }
    Ok((used_calls, spent, i))
}

type Cell = (usize, usize);
type Outcome = (Option<usize>, &'static str, Vec<Cell>, Vec<Cell>);
type Vote = (usize, usize, bool, usize, usize);

// Source IDs are normalized to exact content equivalence by the verifier host.
// Only the first contributor to an independent relation receives credit.
#[pyfunction]
fn mother(options: usize, criteria: usize, votes: Vec<Vote>) -> PyResult<Outcome> {
    if options == 0
        || criteria == 0
        || options.saturating_mul(criteria) > 65536
        || votes.len() > 1048576
    {
        return Err(PyValueError::new_err("invalid decision dimensions"));
    }
    let mut cells = vec![0u8; options * criteria];
    let mut seen = std::collections::HashSet::new();
    let mut agents = std::collections::HashSet::new();
    for (o, c, support, source, agent) in votes {
        if o >= options || c >= criteria {
            return Err(PyValueError::new_err("evidence outside task"));
        }
        cells[o * criteria + c] |= if support { 1 } else { 2 };
        if seen.insert((o, c, support, source)) {
            agents.insert(agent);
        }
    }
    let mut gaps = Vec::new();
    let mut conflicts = Vec::new();
    let mut supported = Vec::new();
    let mut excluded = 0;
    for (o, row) in cells.chunks_exact(criteria).enumerate() {
        for (c, mask) in row.iter().enumerate() {
            match mask {
                0 => gaps.push((o, c)),
                3 => conflicts.push((o, c)),
                _ => {}
            }
        }
        if row.iter().all(|&v| v == 1) {
            supported.push(o);
        }
        if row.iter().any(|v| v & 2 != 0) {
            excluded += 1;
        }
    }
    let reason = if !conflicts.is_empty() {
        "conflicting_evidence"
    } else if supported.len() == 1 && excluded == options - 1 {
        if agents.len() >= 2 {
            return Ok((
                Some(supported[0]),
                "unique_verified_option",
                gaps,
                conflicts,
            ));
        }
        "insufficient_child_evidence"
    } else if supported.len() > 1 {
        "multiple_supported_options"
    } else if excluded == options {
        "all_options_refuted"
    } else {
        "evidence_gap"
    };
    Ok((None, reason, gaps, conflicts))
}
