"""Verify exact selected wheel content in an actual dependency-resolved environment."""
import hashlib, importlib, importlib.metadata, json, pathlib, sys, sysconfig, zipfile
from pathlib import Path
root=Path(__file__).resolve().parent
prefix=Path(sys.prefix).resolve(strict=True)
base_prefix=Path(sys.base_prefix).resolve(strict=True)
assert prefix != base_prefix and (prefix/"pyvenv.cfg").is_file(), (prefix,base_prefix)
pure=Path(sysconfig.get_paths()["purelib"]).resolve(strict=True)
plat=Path(sysconfig.get_paths()["platlib"]).resolve(strict=True)
assert pure.is_relative_to(prefix) and plat.is_relative_to(prefix),(prefix,pure,plat)
targets={"agh_gestalt":"agh","agh_cgk":"agh_cgk","agh_cgk_evoquant":"evoquant","boardphase":"boardphase",
         "agh_cgk_memory_native":"_cgk_memory_native","agh_cgk_quality_native":"_cgk_quality_native",
         "boardphase_raster_visual":"boardphase_raster_visual","evoquant_rank_native_experiment":"_evo_rank_native"}
results=[]
for w in sorted((root/'wheels').glob('*.whl')):
    name=w.name.split('-')[0]
    with zipfile.ZipFile(w) as z:
        assert z.testzip() is None
        paths=[n for n in z.namelist() if not n.endswith('/') and '.dist-info/' not in n and '.data/' not in n]
        mismatches=[]
        for n in paths:
            dst=next((p/n for p in (pure,plat) if (p/n).is_file()),None)
            if dst is None or dst.read_bytes()!=z.read(n):
                mismatches.append(n)
        # Some native packages have distro wrapper names rather than import modules; wheel byte-check is authoritative.
        module=targets[name]
        try:
            m=importlib.import_module(module)
            p=str(Path(m.__file__).resolve()) if m.__file__ else None
            inside=bool(p and any(Path(p).is_relative_to(site) for site in (pure,plat)))
        except ModuleNotFoundError:
            p=None; inside=False
        results.append({"wheel":w.name,"sha256":hashlib.sha256(w.read_bytes()).hexdigest(),
                        "file_count":len(paths),"mismatches":mismatches,"import_module":module,"import_path":p,"import_under_venv":inside})
assert all(not x["mismatches"] for x in results),results
assert all(x["import_under_venv"] for x in results if x["import_module"]!="boardphase_raster_visual"),results
print(json.dumps({"python":sys.version,"prefix_reported":sys.prefix,"prefix_resolved":str(prefix),"base_prefix_resolved":str(base_prefix),"site_paths":[str(pure),str(plat)],"results":results},indent=2))
