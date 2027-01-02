// Credit, uniform control and UCB1 share deterministic declaration-order ties.
pub fn rank(
    rows: &[(u64, f64)],
    strategy: &str,
    log_trials: f64,
    explore: f64,
) -> crate::ContractResult<Vec<usize>> {
    if rows.len() > 65536
        || !matches!(strategy, "uniform" | "credit" | "bandit")
        || !log_trials.is_finite()
        || log_trials < 0.
        || !explore.is_finite()
    {
        return Err("invalid learning parameters");
    }
    let mut scores = Vec::with_capacity(rows.len());
    for &(tries, total) in rows {
        if !total.is_finite() || tries > 1 << 53 {
            return Err("invalid frame credit");
        }
        let weight = match (strategy, tries) {
            ("uniform", _) => 1.,
            (_, 0) => 0.5,
            ("bandit", n) => total / n as f64 + explore * (log_trials / n as f64).sqrt(),
            (_, n) => total / n as f64,
        };
        if !weight.is_finite() {
            return Err("invalid frame weight");
        }
        scores.push(weight);
    }
    let mut order: Vec<_> = (0..scores.len()).collect();
    order.sort_by(|&a, &b| scores[b].partial_cmp(&scores[a]).expect("finite scores"));
    Ok(order)
}
#[test]
fn ties_and_unobserved() {
    let rows = [(2, 1.), (0, 0.), (1, 1.)];
    assert_eq!(rank(&rows, "credit", 0., 0.).unwrap(), [2, 0, 1]);
    assert_eq!(rank(&rows, "uniform", 0., 1.).unwrap(), [0, 1, 2]);
    assert!(rank(&[(1, f64::NAN)], "credit", 0., 0.).is_err());
}

// Evaluate only the numerical gate. Authorization, provenance and holdout
// consumption remain with the transaction owner.
pub fn improvement(rows: &[(f64, f64, u64, u64)]) -> crate::ContractResult<bool> {
    if !(4..=10000).contains(&rows.len()) {
        return Err("invalid replay size");
    }
    let mut gain = false;
    let (mut original, mut candidate) = (0u64, 0u64);
    let mut regression = false;
    for &(base, score, a, b) in rows {
        if !(0.0..=1.0).contains(&base)
            || !(0.0..=1.0).contains(&score)
            || a > 1_000_000_000_000
            || b > 1_000_000_000_000
        {
            return Err("invalid replay result");
        }
        regression |= score < base;
        gain |= score > base;
        original += a;
        candidate += b;
    }
    Ok(!regression && (gain || candidate < original))
}

#[test]
fn no_regression_even_with_token_savings() {
    let mut rows = [(0.5, 0.5, 30, 20); 4];
    assert_eq!(improvement(&rows), Ok(true));
    rows[0].1 = 0.4;
    assert_eq!(improvement(&rows), Ok(false));
}
