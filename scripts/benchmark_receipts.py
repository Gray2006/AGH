import json
from hashlib import sha256
from time import perf_counter

from agh.claims import TransparencyLog, sign_statement
from agh.crypto import Key

issuer = Key("issuer", b"issuer")
key = Key("log", b"log")
size = 5000
rows = [
    sign_statement(
        issuer,
        statement_id=str(i),
        issuer="issuer",
        subject="subject",
        claim="claim",
        payload={"i": i},
        issued_at_ms=100,
    )
    for i in range(size)
]
log = TransparencyLog(key, clock=lambda: 200)
t = perf_counter()
for row in rows:
    log.append(row)
append_time = perf_counter() - t
out = []
t = perf_counter()
for i in range(250):
    idx = (i * 997) % size
    out.append((log.root(), log.prove(idx)))
query = perf_counter() - t
print(
    json.dumps(
        {
            "append_s": round(append_time, 6),
            "250_roots_and_proofs_s": round(query, 6),
            "sha256": sha256(json.dumps(out, sort_keys=True).encode()).hexdigest(),
        }
    )
)
