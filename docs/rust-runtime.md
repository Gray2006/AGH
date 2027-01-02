# Rust execution and recovery

Build in a Python 3.12 virtual environment with stable Rust. Run `python -m pip install . ./native/evidence pytest` from the repository root. Standard Python entry points remain compatible with installations without the extension.

Use `from agh.rust_preview import rust_runtime` and wrap a call to `run_mother` or `run_single_decision` in `with rust_runtime() as status:`. The scope is context-local. Start an explicit scope in each worker thread. Use `shadow()` separately for read-only comparisons. Exit the scope to return to the reference path.

The native cursor reserves one child attempt at a time. The host checks limits and human intervention before any call. Only a valid result or an allowed retry advances the cursor. Recovery from a cursor mismatch continues at the next outstanding action and never resubmits a completed call. Counters include reservations, fallbacks and successful writes.

The signed log format is unchanged. File ownership, locking, chain verification, signing and authority checks stay in the host. Rust writes a single delimited record under the existing lock and checks the byte count before flushing. A flush does not guarantee persistence through power loss. If writing fails, stop and reopen the log, verify the chain and reconcile the operation before retrying. Never infer that a failed acknowledgment means no write occurred.

Run `python -m pytest -o addopts= tests/test_rust_preview.py tests/test_eventlog.py` to exercise concurrency, framing, replay, failures and the budget cursor.
