#![forbid(unsafe_code)]

//! Read-only evidence aggregation and option-rule evaluation.
//!
//! The caller is responsible for checking evidence independently. This module
//! does not validate source authority, budget, interventions or model views,
//! choose actual actions, or mutate the AGH event log.

use std::collections::{BTreeSet, HashMap, HashSet};
pub mod prepared;

pub const MAX_FRAME: usize = 8 * 1024 * 1024;
pub const MAX_OPTIONS: usize = 4096;
pub const MAX_FACTS: usize = 16_384;
pub const MAX_RULES: usize = 65_536;
pub const MAX_TEXT_BYTES: usize = 262_144;

#[derive(Debug, PartialEq, Eq)]
pub enum InputError {
    Bounds,
    Blank,
    DuplicateOption,
    DuplicateRule,
    DuplicateRequired,
    UndeclaredFact,
    Malformed,
    Utf8,
}

impl InputError {
    pub const fn code(&self) -> u8 {
        match self {
            Self::Bounds => 1,
            Self::Blank => 2,
            Self::DuplicateOption => 3,
            Self::DuplicateRule => 4,
            Self::DuplicateRequired => 5,
            Self::UndeclaredFact => 6,
            Self::Malformed => 7,
            Self::Utf8 => 8,
        }
    }
}

#[derive(Debug)]
pub struct Rule<'a> {
    pub key: &'a str,
    pub expected: &'a str,
}

#[derive(Debug)]
pub struct OptionRules<'a> {
    pub id: &'a str,
    pub requirements: Vec<Rule<'a>>,
}

#[derive(Debug)]
pub struct Fact<'a> {
    pub key: &'a str,
    pub text: &'a str,
}

/// The projection omits labels, question, evidence metadata and all model state.
/// It must contain all declared and already verified facts (including conflicts).
#[derive(Debug)]
pub struct Task<'a> {
    pub required: Vec<&'a str>,
    pub options: Vec<OptionRules<'a>>,
    pub accepted: Vec<Fact<'a>>,
}

/// Codes are stable for protocol version AGH1 and follow Python branch order.
#[derive(Debug, PartialEq, Eq)]
#[repr(u8)]
pub enum Reason {
    Conflict = 0,
    Missing = 1,
    Contradicted = 2,
    Ambiguous = 3,
    Unsupported = 4,
    NoObligation = 5,
    Unique = 6,
}

#[derive(Debug, PartialEq, Eq)]
pub struct State<'a> {
    pub values: Vec<(&'a str, &'a str)>,
    pub conflicts: Vec<&'a str>,
    pub missing: Vec<&'a str>,
    pub possible: Vec<&'a str>,
    pub supported: Vec<&'a str>,
    pub chosen: Option<&'a str>,
    pub reason: Reason,
}

/// Python str.strip's Unicode whitespace set on the exact Python 3.12
/// reference includes U+001C..U+001F, unlike Rust's is_whitespace.
fn python_whitespace(c: char) -> bool {
    c.is_whitespace() || ('\u{001c}'..='\u{001f}').contains(&c)
}

fn text(s: &str) -> Result<(), InputError> {
    if s.len() > MAX_TEXT_BYTES {
        return Err(InputError::Bounds);
    }
    if s.trim_matches(python_whitespace).is_empty() {
        return Err(InputError::Blank);
    }
    Ok(())
}

/// Projection bounds are stricter than unconstrained Python objects.
/// A caller encountering a rejected projection must use the unchanged Python
/// path instead of truncating/coercing evidence.
fn validate(task: &Task<'_>) -> Result<(), InputError> {
    if task.options.is_empty()
        || task.options.len() > MAX_OPTIONS
        || task.required.len() > MAX_RULES
        || task.accepted.len() > MAX_FACTS
    {
        return Err(InputError::Bounds);
    }
    let mut required = HashSet::new();
    let mut declared = HashSet::new();
    let mut bytes = 0usize;
    // Include the framed protocol's field overhead in the bound, also for
    // direct Rust callers.
    let mut add_text = |s: &str| -> Result<(), InputError> {
        text(s)?;
        bytes = bytes.checked_add(s.len() + 4).ok_or(InputError::Bounds)?;
        if bytes > MAX_FRAME {
            return Err(InputError::Bounds);
        }
        Ok(())
    };
    for key in &task.required {
        add_text(key)?;
        if !required.insert(*key) {
            return Err(InputError::DuplicateRequired);
        }
        declared.insert(*key);
    }

    let mut options = HashSet::new();
    let mut count = 0usize;
    for option in &task.options {
        add_text(option.id)?;
        if !options.insert(option.id) {
            return Err(InputError::DuplicateOption);
        }
        count = count
            .checked_add(option.requirements.len())
            .ok_or(InputError::Bounds)?;
        if count > MAX_RULES {
            return Err(InputError::Bounds);
        }
        let mut keys = HashSet::new();
        for rule in &option.requirements {
            add_text(rule.key)?;
            add_text(rule.expected)?;
            if !keys.insert(rule.key) {
                return Err(InputError::DuplicateRule);
            }
            declared.insert(rule.key);
        }
    }
    for fact in &task.accepted {
        add_text(fact.key)?;
        add_text(fact.text)?;
        if !declared.contains(fact.key) {
            return Err(InputError::UndeclaredFact);
        }
    }
    if bytes.checked_add(16 + task.options.len() * 4)
        .ok_or(InputError::Bounds)? > MAX_FRAME {
        return Err(InputError::Bounds);
    }
    Ok(())
}

/// Implements the deterministic subset of agh.decision_single: group exact
/// values, block conflicts, exclude contradicted options, and compute missing
/// keys for all still-possible options. Options retain declaration order;
/// keys are sorted by Unicode scalar order (UTF-8 ordinal order).
pub fn evaluate<'a>(task: &Task<'a>) -> Result<State<'a>, InputError> {
    validate(task)?;
    let mut values: HashMap<&str, Option<&str>> =
        HashMap::with_capacity(task.accepted.len());
    for fact in &task.accepted {
        values.entry(fact.key).and_modify(|v| {
            if *v != Some(fact.text) {
                *v = None;
            }
        }).or_insert(Some(fact.text));
    }
    let settled = |key: &str| values.get(key).copied().flatten();

    let mut missing: BTreeSet<&str> = task.required.iter().copied()
        .filter(|key| settled(key).is_none()).collect();
    let mut possible = Vec::new();
    let mut supported = Vec::new();
    let mut possible_has_rules = false;
    for option in &task.options {
        let mut inconsistent = false;
        let mut incomplete = false;
        for rule in &option.requirements {
            match settled(rule.key) {
                Some(v) if v != rule.expected => {
                    inconsistent = true;
                    break;
                }
                Some(_) => (),
                None => incomplete = true,
            }
        }
        if !inconsistent {
            possible.push(option.id);
            possible_has_rules = !option.requirements.is_empty();
            if incomplete {
                missing.extend(option.requirements.iter().filter_map(|rule| {
                    settled(rule.key).is_none().then_some(rule.key)
                }));
            } else {
                supported.push(option.id);
            }
        }
    }
    let mut conflicts = Vec::new();
    let mut settled_values = Vec::new();
    for (key, value) in values {
        match value {
            Some(v) => settled_values.push((key, v)),
            None => conflicts.push(key),
        }
    }
    conflicts.sort_unstable();
    settled_values.sort_unstable_by_key(|(key, _)| *key);
    let missing = missing.into_iter().collect::<Vec<_>>();
    let reason = if !conflicts.is_empty() {
        Reason::Conflict
    } else if !missing.is_empty() {
        Reason::Missing
    } else if possible.is_empty() {
        Reason::Contradicted
    } else if possible.len() != 1 {
        Reason::Ambiguous
    } else if supported.first() != possible.first() {
        Reason::Unsupported
    } else if task.required.is_empty() && !possible_has_rules {
        Reason::NoObligation
    } else {
        Reason::Unique
    };
    let chosen = if reason == Reason::Unique { possible.first().copied() } else { None };
    Ok(State { values: settled_values, conflicts, missing, possible, supported, chosen, reason })
}

#[cfg(test)]
mod tests {
    use super::*;
    fn option<'a>(id: &'a str, reqs: &[(&'a str, &'a str)]) -> OptionRules<'a> {
        OptionRules { id, requirements: reqs.iter().map(|(key, expected)| Rule { key, expected }).collect() }
    }
    fn fact<'a>(key: &'a str, text: &'a str) -> Fact<'a> { Fact { key, text } }

    #[test]
    fn conflict_is_sticky_and_precedes_missing() {
        let result = evaluate(&Task {
            required: vec!["缺失"],
            options: vec![option("o", &[("甲", "x")])],
            accepted: vec![fact("甲", "x"), fact("甲", "y"), fact("甲", "x")],
        }).unwrap();
        assert_eq!(result.reason, Reason::Conflict);
        assert_eq!(result.conflicts, vec!["甲"]);
        assert_eq!(result.missing, vec!["甲", "缺失"]);
        assert!(result.values.is_empty());
        assert_eq!(result.chosen, None);
    }

    #[test]
    fn missing_rule_on_excluded_alternative_is_not_blocking() {
        let result = evaluate(&Task {
            required: vec![],
            options: vec![option("b", &[("key", "no"), ("other", "unused")]), option("a", &[("key", "yes")])],
            accepted: vec![fact("key", "yes"), fact("key", "yes")],
        }).unwrap();
        assert_eq!(result.reason, Reason::Unique);
        assert_eq!(result.possible, vec!["a"]);
        assert_eq!(result.chosen, Some("a"));
        assert!(result.missing.is_empty());
    }

    #[test]
    fn empty_obligation_cannot_choose_and_order_is_unchanged() {
        let result = evaluate(&Task { required: vec![], options: vec![option("z", &[]), option("a", &[])], accepted: vec![] }).unwrap();
        assert_eq!(result.reason, Reason::Ambiguous);
        assert_eq!(result.supported, vec!["z", "a"]);
        let single = evaluate(&Task { required: vec![], options: vec![option("z", &[])], accepted: vec![] }).unwrap();
        assert_eq!(single.reason, Reason::NoObligation);
    }
    #[test]
    fn declared_required_key_blocks_even_if_all_options_contradicted() {
        let result = evaluate(&Task {
            required: vec!["unknown"],
            options: vec![option("z", &[("key", "yes")])],
            accepted: vec![fact("key", "no")],
        }).unwrap();
        assert_eq!(result.reason, Reason::Missing);
    }

    #[test]
    fn invalid_duplicate_blank_and_unknown_data_are_errors() {
        assert_eq!(evaluate(&Task { required: vec!["x", "x"], options: vec![option("z", &[])], accepted: vec![] }), Err(InputError::DuplicateRequired));
        assert_eq!(evaluate(&Task { required: vec![], options: vec![option("z", &[]), option("z", &[])], accepted: vec![] }), Err(InputError::DuplicateOption));
        assert_eq!(evaluate(&Task { required: vec![], options: vec![option("z", &[("k", "a"), ("k", "b")])], accepted: vec![] }), Err(InputError::DuplicateRule));
        assert_eq!(evaluate(&Task { required: vec![], options: vec![option("\u{1f}\t", &[])], accepted: vec![] }), Err(InputError::Blank));
        assert_eq!(evaluate(&Task { required: vec![], options: vec![option("z", &[])], accepted: vec![fact("k", "v")] }), Err(InputError::UndeclaredFact));
        assert_eq!(evaluate(&Task { required: vec![], options: vec![], accepted: vec![] }), Err(InputError::Bounds));
    }
}
