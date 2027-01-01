#![forbid(unsafe_code)]

use agh_decision_kernel::{
    evaluate, Fact, InputError, MAX_FACTS, MAX_FRAME, MAX_OPTIONS, MAX_RULES, MAX_TEXT_BYTES,
    OptionRules, Rule, State, Task,
};
use std::io::{self, BufReader, BufWriter, Read, Write};
use std::time::Instant;

// Experimental private wire protocol, not a replacement for AGH's public
// event/replay/signing schema. Every request and response is length framed.
struct Decoder<'a> {
    data: &'a [u8],
}

impl<'a> Decoder<'a> {
    fn take(&mut self, n: usize) -> Result<&'a [u8], InputError> {
        if n > self.data.len() {
            return Err(InputError::Malformed);
        }
        let (head, rest) = self.data.split_at(n);
        self.data = rest;
        Ok(head)
    }

    fn count(&mut self, max: usize) -> Result<usize, InputError> {
        let raw = self.take(4)?;
        let n = u32::from_be_bytes(raw.try_into().map_err(|_| InputError::Malformed)?) as usize;
        if n > max || n > self.data.len() {
            return Err(InputError::Bounds);
        }
        Ok(n)
    }

    fn text(&mut self) -> Result<&'a str, InputError> {
        let n = self.count(MAX_TEXT_BYTES)?;
        std::str::from_utf8(self.take(n)?).map_err(|_| InputError::Utf8)
    }
}

fn decode(data: &[u8]) -> Result<(Task<'_>, usize), InputError> {
    let mut d = Decoder { data };
    if d.take(4)? != b"AGH1" {
        return Err(InputError::Malformed);
    }
    // Benchmark repeat count 1..2048. Validation per repeat. Inapplicable to
    // ordinary request path (always 1); CPU workload capped by frame size.
    let repetitions = u32::from_be_bytes(d.take(4)?.try_into().map_err(|_| InputError::Malformed)?) as usize;
    if !(1..=2048).contains(&repetitions)
        || data.len().saturating_mul(repetitions) > 128 * 1024 * 1024
    {
        return Err(InputError::Bounds);
    }
    let required = (0..d.count(MAX_RULES)?).map(|_| d.text()).collect::<Result<Vec<_>, _>>()?;
    let mut rules_remaining = MAX_RULES;
    let options = (0..d.count(MAX_OPTIONS)?).map(|_| {
        let id = d.text()?;
        let n = d.count(rules_remaining)?;
        rules_remaining -= n;
        let requirements = (0..n).map(|_| {
            Ok(Rule { key: d.text()?, expected: d.text()? })
        }).collect::<Result<Vec<_>, InputError>>()?;
        Ok(OptionRules { id, requirements })
    }).collect::<Result<Vec<_>, InputError>>()?;
    let accepted = (0..d.count(MAX_FACTS)?).map(|_| {
        Ok(Fact { key: d.text()?, text: d.text()? })
    }).collect::<Result<Vec<_>, InputError>>()?;
    if !d.data.is_empty() {
        return Err(InputError::Malformed);
    }
    Ok((Task { required, options, accepted }, repetitions))
}

fn put_count(buf: &mut Vec<u8>, n: usize) {
    // All list and text lengths are bounded by MAX_ constants.
    buf.extend_from_slice(&(n as u32).to_be_bytes());
}

fn put_text(buf: &mut Vec<u8>, text: &str) {
    put_count(buf, text.len());
    buf.extend_from_slice(text.as_bytes());
}

fn put_list(buf: &mut Vec<u8>, list: &[&str]) {
    put_count(buf, list.len());
    for s in list {
        put_text(buf, s);
    }
}

fn encode(state: &State<'_>, nanos: u64) -> Vec<u8> {
    let mut out = Vec::new();
    out.push(0);
    out.extend_from_slice(&nanos.to_be_bytes());
    out.push(match &state.reason {
        agh_decision_kernel::Reason::Conflict => 0,
        agh_decision_kernel::Reason::Missing => 1,
        agh_decision_kernel::Reason::Contradicted => 2,
        agh_decision_kernel::Reason::Ambiguous => 3,
        agh_decision_kernel::Reason::Unsupported => 4,
        agh_decision_kernel::Reason::NoObligation => 5,
        agh_decision_kernel::Reason::Unique => 6,
    });
    match state.chosen {
        Some(s) => { out.push(1); put_text(&mut out, s); }
        None => { out.push(0); }
    }
    put_count(&mut out, state.values.len());
    for (k, v) in &state.values { put_text(&mut out, k); put_text(&mut out, v); }
    put_list(&mut out, &state.conflicts);
    put_list(&mut out, &state.missing);
    put_list(&mut out, &state.possible);
    put_list(&mut out, &state.supported);
    out
}

fn process(data: &[u8]) -> Result<Vec<u8>, InputError> {
    let (task, repetitions) = decode(data)?;
    let started = Instant::now();
    let mut state = evaluate(std::hint::black_box(&task))?;
    for _ in 1..repetitions {
        state = evaluate(std::hint::black_box(&task))?;
        std::hint::black_box(&state);
    }
    let nanos = u64::try_from(started.elapsed().as_nanos()).unwrap_or(u64::MAX);
    let bytes = encode(&state, nanos);
    if bytes.len() > MAX_FRAME {
        return Err(InputError::Bounds);
    }
    Ok(bytes)
}

// Only one prepared immutable task per connection. A failed prepare invalidates
// the previous slot rather than risking stale evaluation. AGH1 remains valid.
#[derive(Default)]
struct Connection {
    prepared: Option<(u64, agh_decision_kernel::prepared::PreparedTask)>,
}
impl Connection {
    fn handle(&mut self, data: &[u8]) -> Result<Vec<u8>, InputError> {
        if data.starts_with(b"AGHP") {
            self.prepared = None;
            let mut d = Decoder { data: &data[4..] };
            let generation = u64::from_be_bytes(d.take(8)?.try_into().map_err(|_| InputError::Malformed)?);
            let (task, repetitions) = decode(d.data)?;
            if generation == 0 || repetitions != 1 { return Err(InputError::Malformed); }
            let compiled = agh_decision_kernel::prepared::PreparedTask::compile(&task,d.data.len())?;
            self.prepared = Some((generation,compiled));
            let mut response = vec![0];
            response.extend_from_slice(&generation.to_be_bytes());
            return Ok(response);
        }
        if data.starts_with(b"AGHF") {
            let mut d = Decoder { data: &data[4..] };
            let generation = u64::from_be_bytes(d.take(8)?.try_into().map_err(|_| InputError::Malformed)?);
            let sequence = d.take(8)?;
            let (current,task) = self.prepared.as_ref().ok_or(InputError::Malformed)?;
            if *current != generation { return Err(InputError::Malformed); }
            let facts = (0..d.count(MAX_FACTS)?).map(|_| {
                Ok(Fact { key:d.text()?, text:d.text()? })
            }).collect::<Result<Vec<_>,InputError>>()?;
            if !d.data.is_empty() { return Err(InputError::Malformed); }
            let started = Instant::now();
            let state=task.evaluate(&facts)?;
            let ns=u64::try_from(started.elapsed().as_nanos()).unwrap_or(u64::MAX);
            let encoded=encode(&state,ns);
            if encoded.len().saturating_add(17) > MAX_FRAME { return Err(InputError::Bounds); }
            let mut out=Vec::with_capacity(encoded.len()+17);
            out.push(2);
            out.extend_from_slice(&generation.to_be_bytes());
            out.extend_from_slice(sequence);
            out.extend_from_slice(&encoded);
            return Ok(out);
        }
        process(data)
    }
}

fn serve(mut reader: impl Read, mut writer: impl Write) -> io::Result<()> {
    let mut connection=Connection::default();
    loop {
        let mut len = [0u8; 4];
        if reader.read(&mut len[..1])? == 0 {
            return Ok(());
        }
        reader.read_exact(&mut len[1..])?;
        let count = u32::from_be_bytes(len) as usize;
        // An oversized or truncated stream cannot be safely resynchronized;
        // fail closed and let the host choose its unchanged local fallback.
        if count > MAX_FRAME {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "oversized frame"));
        }
        let mut data = vec![0; count];
        reader.read_exact(&mut data)?;
        let response = connection.handle(&data).unwrap_or_else(|e| vec![1, e.code()]);
        writer.write_all(&(response.len() as u32).to_be_bytes())?;
        writer.write_all(&response)?;
        writer.flush()?;
    }
}

fn main() -> io::Result<()> {
    serve(BufReader::new(io::stdin().lock()), BufWriter::new(io::stdout().lock()))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_invalid_protocol_version_and_utf8() {
        assert_eq!(decode(b"AGH0").unwrap_err(), InputError::Malformed);
        let mut frame = b"AGH1\0\0\0\x01\0\0\0\x01\0\0\0\x01".to_vec();
        frame.push(255);
        assert_eq!(decode(&frame).unwrap_err(), InputError::Utf8);
    }

    #[test]
    fn invalid_bounded_frame_can_recover_next_frame() {
        let mut stream = Vec::new();
        for data in [b"bad".as_slice(), b"bad2".as_slice()] {
            stream.extend_from_slice(&(data.len() as u32).to_be_bytes());
            stream.extend_from_slice(data);
        }
        let mut out = Vec::new();
        serve(&stream[..], &mut out).unwrap();
        assert_eq!(out, b"\0\0\0\x02\x01\x07\0\0\0\x02\x01\x07");
    }

    #[test]
    fn truncated_and_oversized_transport_fail_closed() {
        let mut out = Vec::new();
        assert_eq!(serve(&[0, 0, 0, 10, 1][..], &mut out).unwrap_err().kind(), io::ErrorKind::UnexpectedEof);
        assert_eq!(serve(&u32::MAX.to_be_bytes()[..], &mut out).unwrap_err().kind(), io::ErrorKind::InvalidData);
        assert!(out.is_empty());
    }
}
