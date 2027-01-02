import json
from hashlib import sha256
from time import perf_counter

from agh.hive import FRAMES, GestaltReading, HiveConfig, RuleWorker, run_hive_chain

worker = RuleWorker(
    "rule",
    lambda material, frame: GestaltReading("rule", frame.name, frame.principle, figure=("a", "b", "c"), closure=1.0),
)
out = []
t = perf_counter()
for _ in range(1000):
    r = run_hive_chain("a b c", [worker], frames=FRAMES, cfg=HiveConfig(max_rounds=1))
    out.append((r.final.foreground, r.reads))
print(json.dumps({"elapsed_s": round(perf_counter() - t, 4), "sha256": sha256(json.dumps(out).encode()).hexdigest()}))
