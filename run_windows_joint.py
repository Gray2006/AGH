"""Prepared Windows validation kit, not a published release; run in a fresh isolated directory."""
import argparse, hashlib, json, os, pathlib, platform, subprocess, sys, tempfile, venv, zipfile, xml.etree.ElementTree as ET
root=pathlib.Path(__file__).resolve().parent
def run(cmd, output, env=None):
    result=subprocess.run([str(x) for x in cmd],cwd=work,env=env,capture_output=True,text=True,encoding="utf-8",errors="replace")
    (receipts/output).write_text(result.stdout+"\n"+result.stderr,encoding="utf-8")
    if result.returncode: raise SystemExit(f"Command failed ({result.returncode}); see {receipts/output}")
    print(output, "PASS",flush=True)
p=argparse.ArgumentParser()
p.add_argument("--dependency-wheelhouse",type=pathlib.Path,help="Offline third-party dependency wheel directory. If absent, normal pip resolves from configured index.")
p.add_argument("--check-only",action="store_true",help="Inspect packaged wheel hashes and CRC only, without installing or connecting.")
p.add_argument("--receipt-dir",type=pathlib.Path,required=False)
a=p.parse_args()
w=root/"wheels"
names={}
for line in (w/"SHA256SUMS.txt").read_text().splitlines():
    digest,name=line.split()
    file=w/name
    assert name==file.name and hashlib.sha256(file.read_bytes()).hexdigest()==digest
    with zipfile.ZipFile(file) as z: assert z.testzip() is None
    names[name.split("-")[0]]=file
assert len(names)==8
print("Eight wheel hashes and CRC verified.")
if a.check_only: raise SystemExit(0)
if platform.system()!="Windows" or platform.machine().upper()!="AMD64" or sys.version_info[:2]!=(3,12):
    raise SystemExit("Actual validation requires Windows x64 CPython 3.12; no emulation claim.")
work=pathlib.Path(tempfile.mkdtemp(prefix="agh-phase9-joint-"))
receipts=a.receipt_dir.resolve() if a.receipt_dir else work/"receipts"
receipts.mkdir(parents=True,exist_ok=False)
(receipts/"platform.json").write_text(json.dumps({"python":sys.version,"machine":platform.machine(),"platform":platform.platform(),"commit":os.environ.get("GITHUB_SHA"),"run_id":os.environ.get("GITHUB_RUN_ID")},indent=2),encoding="utf-8")
env={**os.environ,"PYTHONNOUSERSITE":"1","PYTHONUTF8":"1","PYTHONIOENCODING":"utf-8","QT_QPA_PLATFORM":"offscreen","PYTEST_DISABLE_PLUGIN_AUTOLOAD":"1"}
env.pop("PYTHONPATH",None)
venv.EnvBuilder(with_pip=True).create(work/"venv")
py=work/"venv"/"Scripts"/"python.exe"
args=[py,"-m","pip","install","--disable-pip-version-check","--report",receipts/"resolver.json","--constraint",root/"constraints.txt"]
if a.dependency_wheelhouse: args += ["--no-index","--find-links",a.dependency_wheelhouse.resolve()]
for name,f in names.items():
    suffix="[integrated-cgk,native-rank,online,online-test]" if name=="agh_cgk_evoquant" else "[desktop]" if name=="boardphase" else ""
    args.append(str(f)+suffix)
args+=["pytest>=8,<10","pytest-cov>=5"]
run(args,"install.log",env)
run([py,"-m","pip","check"],"pip-check.log",env)
run([py,"-m","pip","freeze"],"freeze.txt",env)
run([py,root/"identity.py"],"wheel-identity.json",env)
run([py,root/"native_probes.py"],"native-probes.json",env)
# Tests are copied outside the source checkout; only the installed packages can be imported.
stats={}
for project,minimum in (("agh",41),("cgk",32),("evo",12),("bp",33)):
    xml=receipts/(project+".xml")
    run([py,"-m","pytest","-q",root/"tests"/project,"--junitxml",xml],"tests-"+project+".log",env)
    cases=ET.parse(xml).getroot().findall(".//testcase")
    assert len(cases)>=minimum and not any(c.find("skipped") is not None or c.find("failure") is not None or c.find("error") is not None for c in cases),(project,len(cases))
    stats[project]={"cases":len(cases),"minimum":minimum,"failed":0,"skipped":0}
(receipts/"summary.json").write_text(json.dumps(stats,indent=2),encoding="utf-8")
print("Combined Windows validation completed. Evidence directory:",receipts)
