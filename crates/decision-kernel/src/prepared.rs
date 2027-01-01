//! AGH2 prepared task: immutable, read-only per-connection projection.
//! A verified fact is still supplied on every request; nothing is learned.
use super::*;
use std::collections::BTreeMap;

struct PreparedOption {
    id: String,
    rules: Vec<(usize, String)>,
}

pub struct PreparedTask {
    keys: Vec<String>, // Unicode scalar order for deterministic output.
    index: HashMap<String, usize>,
    required: Vec<usize>,
    options: Vec<PreparedOption>,
    static_frame_size: usize,
}

impl PreparedTask {
    pub fn compile(task: &Task<'_>, static_frame_size: usize) -> Result<Self, InputError> {
        if !task.accepted.is_empty() || static_frame_size > MAX_FRAME {
            return Err(InputError::Bounds);
        }
        validate(task)?;
        let mut ordered = BTreeMap::new();
        for key in &task.required {
            ordered.insert(*key, 0usize);
        }
        for option in &task.options {
            for rule in &option.requirements {
                ordered.insert(rule.key, 0);
            }
        }
        let keys: Vec<String> = ordered.keys().map(|&key| key.to_owned()).collect();
        let index: HashMap<String, usize> = keys.iter().enumerate().map(|(i,key)| (key.clone(), i)).collect();
        let required = task.required.iter().map(|key| index[*key]).collect();
        let options = task.options.iter().map(|option| PreparedOption {
            id: option.id.to_owned(),
            rules: option.requirements.iter().map(|r| (index[r.key], r.expected.to_owned())).collect()
        }).collect();
        Ok(Self { keys,index,required,options,static_frame_size })
    }

    pub fn evaluate<'a>(&'a self, facts: &[Fact<'a>]) -> Result<State<'a>, InputError> {
        if facts.len() > MAX_FACTS {
            return Err(InputError::Bounds);
        }
        // None=unseen; Some(None)=conflicting; Some(Some(text))=settled.
        let mut observed: Vec<Option<Option<&str>>> = vec![None; self.keys.len()];
        let mut bytes = self.static_frame_size;
        for fact in facts {
            text(fact.key)?;
            text(fact.text)?;
            bytes = bytes.checked_add(8+fact.key.len()+fact.text.len()).ok_or(InputError::Bounds)?;
            if bytes > MAX_FRAME {
                return Err(InputError::Bounds);
            }
            let i = *self.index.get(fact.key).ok_or(InputError::UndeclaredFact)?;
            match observed[i] {
                None => observed[i] = Some(Some(fact.text)),
                Some(Some(prior)) if prior != fact.text => observed[i] = Some(None),
                _ => (),
            }
        }
        let settled = |i: usize| observed[i].flatten();
        let mut missing = vec![false; self.keys.len()];
        for &i in &self.required {
            if settled(i).is_none() { missing[i] = true; }
        }
        let mut possible = Vec::new();
        let mut supported = Vec::new();
        let mut possible_has_rules = false;
        for option in &self.options {
            let mut incomplete = false;
            let mut inconsistent = false;
            for (i, expected) in &option.rules {
                match settled(*i) {
                    Some(v) if v != expected => {
                        inconsistent = true;
                        break;
                    },
                    Some(_) => (),
                    None => incomplete = true,
                }
            }
            if !inconsistent {
                possible.push(option.id.as_str());
                possible_has_rules = !option.rules.is_empty();
                if incomplete {
                    for (i,_) in &option.rules {
                        if settled(*i).is_none() { missing[*i] = true; }
                    }
                } else {
                    supported.push(option.id.as_str());
                }
            }
        }
        let mut values = Vec::new();
        let mut conflicts = Vec::new();
        for (key,seen) in self.keys.iter().zip(observed.iter()) {
            match seen {
                Some(Some(value)) => values.push((key.as_str(),*value)),
                Some(None) => conflicts.push(key.as_str()),
                None => (),
            }
        }
        let missing: Vec<&str> = self.keys.iter().zip(missing).filter_map(|(k,b)| b.then_some(k.as_str())).collect();
        let reason = if !conflicts.is_empty() { Reason::Conflict }
            else if !missing.is_empty() { Reason::Missing }
            else if possible.is_empty() { Reason::Contradicted }
            else if possible.len()!=1 { Reason::Ambiguous }
            else if supported.first()!=possible.first() { Reason::Unsupported }
            else if self.required.is_empty() && !possible_has_rules { Reason::NoObligation }
            else { Reason::Unique };
        let chosen = (reason == Reason::Unique).then(|| possible[0]);
        Ok(State { values, conflicts, missing, possible, supported, chosen, reason })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn prepared_matches_and_each_request_is_fresh() {
        let task = Task { required: vec!["b"], options: vec![
            OptionRules{id:"α",requirements:vec![Rule{key:"a",expected:"好"}]},
            OptionRules{id:"β",requirements:vec![Rule{key:"a",expected:"x"}]},
        ],accepted:vec![] };
        let prepared = PreparedTask::compile(&task,100).unwrap();
        for facts in [
            vec![Fact{key:"a",text:"好"},Fact{key:"b",text:"é"}],
            vec![Fact{key:"a",text:"好"},Fact{key:"a",text:"x"},Fact{key:"a",text:"好"}],
            vec![],
        ] {
            let full = Task { required:task.required.clone(), options:task.options.iter().map(|x| OptionRules {id:x.id, requirements:x.requirements.iter().map(|r| Rule {key:r.key,expected:r.expected}).collect()}).collect(), accepted:facts.iter().map(|f| Fact{key:f.key,text:f.text}).collect() };
            assert_eq!(prepared.evaluate(&facts).unwrap(),evaluate(&full).unwrap());
        }
        assert_eq!(prepared.evaluate(&[Fact{key:"UNKNOWN",text:"v"}]),Err(InputError::UndeclaredFact));
        assert_eq!(prepared.evaluate(&[Fact{key:"a",text:"\t"}]),Err(InputError::Blank));
    }
}
