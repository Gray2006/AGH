"""Actual nonzero native calls on the installed combined stack, synthetic data only."""
import json
from dataclasses import asdict
from agh_cgk.user_relation.native_memory import NativeMemoryBackend, MemoryBackendStatus
from agh_cgk.user_relation.native_quality import NativeQualityBackend, QualityBackendStatus
from evoquant.market_scan import _percentiles
from evoquant.experimental_rank_native import InstalledRankBackend
m=NativeMemoryBackend().measure("图书目录",["图书插图目录","无关记录"])
q=NativeQualityBackend().measure("馆藏整理","馆藏整理",["馆藏整理"])
assert m.status is MemoryBackendStatus.NATIVE and m.denominator_pairs>0 and any(x is not None and x>0 for x in m.counts)
assert q.status is QualityBackendStatus.NATIVE and any(x>0 for x in q.metrics)
columns=[[float((i*i*(j+1)+j)%41) for i in range(400)] for j in range(13)]
r=InstalledRankBackend(_percentiles,min_rows=256)
assert r.rank(columns)==[_percentiles(c) for c in columns]
assert (r.native_batches,r.native_columns,r.python_batches)==(1,13,0)
print(json.dumps({"memory":asdict(m),"quality":asdict(q),"ranking":{"native_batches":r.native_batches,"native_columns":r.native_columns,"python_batches":r.python_batches}},ensure_ascii=False))
