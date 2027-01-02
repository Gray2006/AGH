// Deterministic waves. Dependents released in this wave wait for the next.
pub fn schedule(dependencies: &[Vec<usize>]) -> crate::ContractResult<Vec<usize>> {
    let n = dependencies.len();
    if n > 65536 || dependencies.iter().map(Vec::len).sum::<usize>() > 1_048_576 {
        return Err("LIMIT: graph");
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
                return Err("missing dependency");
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
        return Err("cyclic dependency");
    }
    Ok(order)
}

// Independent pass over prerequisite lists. No reuse of scheduler offsets or counters.
pub fn valid_order(deps: &[Vec<usize>], order: &[usize]) -> bool {
    let n = deps.len();
    if n != order.len() || n > 65536 || deps.iter().map(Vec::len).sum::<usize>() > 1_048_576 {
        return false;
    }
    let mut levels = vec![0usize; n];
    let mut previous = None;
    for &i in order {
        if i >= n || levels[i] != 0 {
            return false;
        }
        let mut level = 1;
        for &d in &deps[i] {
            if d >= n || levels[d] == 0 {
                return false;
            }
            level = level.max(levels[d] + 1);
        }
        if previous.is_some_and(|p| p >= (level, i)) {
            return false;
        }
        previous = Some((level, i));
        levels[i] = level;
    }
    true
}

#[test]
fn rejects_partial_duplicate_and_unstable_waves() {
    let graph = [vec![2], vec![], vec![], vec![1, 1]];
    assert_eq!(schedule(&graph).unwrap(), [1, 2, 0, 3]);
    assert!(valid_order(&graph, &[1, 2, 0, 3]));
    for bad in [
        &[1, 2, 0][..],
        &[1, 2, 0, 0],
        &[1, 2, 3, 0],
        &[1, 3, 2, 0],
        &[1, 0, 2, 3],
        &[1, 2, 0, 4],
    ] {
        assert!(!valid_order(&graph, bad));
    }
    assert!(!valid_order(&[vec![1]], &[0]));
    assert!(schedule(&[vec![0]]).is_err());
}
