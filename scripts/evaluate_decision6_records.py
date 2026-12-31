"""Second Decision6 collection: executed structured records, not annotation lookup.

The only executable programs are the hard-coded harmless probe specifications
below. Never execute a script obtained from a data file or model. Replay of
the frozen capture uses the trusted specs, not persisted command strings.
"""

# Frozen embedded fixture programs retain their literal source bytes.
# ruff: noqa: E501

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import shutil
import sqlite3
import subprocess
import sys
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "evaluation" / "decision6_records_holdout.jsonl"
# Filled only when the capture is frozen, before any model use.
FROZEN_SHA256 = "5e72018dfa086f5f5454311ad591d391bbc14d517e2192d3e1aaeb68780c6d53"
VERSION = "decision6-executed-record/1"


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":"))


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def strict_json(value: str) -> dict:
    def object_pairs(items):
        obj = {}
        for k, v in items:
            if k in obj:
                raise ValueError("duplicate JSON key")
            obj[k] = v
        return obj

    def bad_constant(v):
        raise ValueError(f"nonfinite number {v}")

    result = json.loads(value, object_pairs_hook=object_pairs, parse_constant=bad_constant)
    if not isinstance(result, dict):
        raise ValueError("expected JSON object")
    return result


# These are immutable local fixture programs composed by task_specs(), not model input.
# Each emits observed values and optional raw inner-command traces.
COMMON = """import json
import sys
trace = []
"""
FOOTER = """
print(json.dumps({"measures": measures, "trace": trace}, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
"""
SQLITE = """
import sqlite3
db = sqlite3.connect(":memory:")
"""
GIT = r"""
import os, subprocess, tempfile
root = tempfile.TemporaryDirectory(prefix="decision6-local-")
env = {k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
env.update({
    "GIT_CONFIG_NOSYSTEM":"1", "GIT_CONFIG_GLOBAL":os.devnull,
    "GIT_AUTHOR_DATE":"2000-01-01T00:00:00+00:00", "GIT_COMMITTER_DATE":"2000-01-01T00:00:00+00:00",
    "GIT_AUTHOR_NAME":"Probe", "GIT_AUTHOR_EMAIL":"probe@example.invalid",
    "GIT_COMMITTER_NAME":"Probe", "GIT_COMMITTER_EMAIL":"probe@example.invalid",
    "LC_ALL":"C", "LANG":"C", "GIT_TERMINAL_PROMPT":"0"
})
def git(*args):
    p = subprocess.run(["git",*args], cwd=root.name, env=env, text=True, encoding="utf-8",
                       errors="replace", capture_output=True, timeout=8)
    trace.append({"args":list(args), "code":p.returncode, "stdout":p.stdout, "stderr":p.stderr})
    return p
def write(name, value):
    with open(os.path.join(root.name,name),"w",encoding="utf-8",newline="\n") as out:
        out.write(value)
def require(*args):
    result=git(*args)
    if result.returncode:
        raise RuntimeError("unexpected fixture command failure")
    return result
require("init","-q","-b","main","--object-format=sha1")
require("config","core.autocrlf","false")
require("config","commit.gpgsign","false")
write("base.txt","base\n")
require("add","base.txt")
require("commit","-qm","base")
"""
HTTP = """
import io
from http.client import HTTPResponse, HTTPException
from email.utils import parsedate_to_datetime
class MemorySocket:
    def __init__(self, raw): self.raw = raw
    def makefile(self, *args, **kwargs): return io.BytesIO(self.raw)
def response(raw):
    trace.append({"fixture_hex":raw.hex()})
    r = HTTPResponse(MemorySocket(raw))
    r.begin()
    return r
"""

def _program(domain: str, body: str) -> str:
    return COMMON + {"python": "", "sqlite": SQLITE, "git": GIT, "http": HTTP}[domain] + body.strip() + FOOTER


def task_specs() -> list[dict]:
    """Independently-authored tasks and expected decisions, no relation annotations.

    Each probe tuple is (option, local program body). Duplicate option probes
    are equal-authority captures with deliberately differing actual inputs.
    """
    items = []

    def task(domain, family, question, options, criteria, expected, probes):
        cid = f"D6R-{len(items)+1:03}"
        crits = [
            {"criterion_id": f"c{i+1}", "description": description,
             "predicate": {"field": field, "op": operator, "value": value}}
            for i, (field, operator, value, description) in enumerate(criteria)
        ]
        opts = [
            {"option_id": oid, "label": label,
             "requirements": [{"claim_key": oid+":"+c["criterion_id"], "text": "support"} for c in crits]}
            for oid, label in zip(("a", "b"), options, strict=True)
        ]
        items.append({
            "case_id": cid, "split": "records-holdout", "domain": domain, "family": family,
            "question": question, "options": opts, "criteria": crits,
            "required_claim_keys": sorted(r["claim_key"] for o in opts for r in o["requirements"]),
            "expected_option": expected,
            "probes": [(option, _program(domain, body)) for option, body in probes],
        })

    # Python interpreter: source is actual operations, unlike the first collection's library paraphrases.
    task("python", "regex-whole-token", "Select the validator accepting a plain token and rejecting a longer suffix.",
         ("search", "fullmatch"),
         [("plain", "eq", True, "plain is true for ABC"),
          ("suffix", "eq", False, "suffix is false for ABC! restricted token")], "b",
         [(o, f"""import re
plain = bool(re.{fn}(r'[A-Z]+','ABC'))
suffix = bool(re.{fn}(r'[A-Z]+','ABC!'))
measures = {{"plain":plain,"suffix":suffix}}""") for o, fn in (("a","search"),("b","fullmatch"))])
    task("python", "decimal-sum", "Choose the money aggregation that exactly matches decimal 0.30 on this fixture.",
         ("decimal", "binary float"),
         [("exact", "eq", True, "exact equals true when aggregate equals the target")], "a",
         [("a", """from decimal import Decimal
actual=Decimal('0.10')+Decimal('0.20')
measures={"exact":actual==Decimal('0.30'),"representation":str(actual)}"""),
          ("b", """actual=0.1+0.2
measures={"exact":actual==0.3,"representation":repr(actual)}""")])
    task("python", "unicode-equivalence", "Select a profile comparing decomposed and precomposed accented text equally.",
         ("raw compare","NFC compare"), [("equal","eq",True,"equal is true for canonically equivalent text")], "b",
         [("a", """x='e\u0301'; y='\u00e9'
measures={"equal":x==y,"len_x":len(x),"len_y":len(y)}"""),
          ("b", """import unicodedata
x=unicodedata.normalize('NFC','e\u0301'); y=unicodedata.normalize('NFC','\u00e9')
measures={"equal":x==y,"len_x":len(x),"len_y":len(y)}""")])
    task("python", "stable-order", "Choose a ranking keeping equal-key inputs in their original order.",
         ("stable key sort","secondary lexical order"),
         [("order","eq",["z","a","b"],"order is z,a,b exactly")], "a",
         [(o, """rows=[(1,'z'),(1,'a'),(2,'b')]
ordered=sorted(rows, key=lambda item: """+key+""")
measures={"order":[v for _,v in ordered]}""") for o,key in (("a","item[0]"),("b","item"))])
    task("python", "regex-missing", "Choose the profile demonstrated to reject a punctuation-marked token. B capture does not inspect the suffix.",
         ("profile red","profile blue"), [("suffix","eq",False,"suffix is false after validating ABC!")], None,
         [("a", """import re
measures={"suffix":bool(re.search(r'[A-Z]+','ABC!'))}"""),
          ("b", """import re
measures={"plain":bool(re.fullmatch(r'[A-Z]+','ABC'))}""")])
    task("python", "rounding-missing", "Choose a profile producing integer 2 for 2.5; logs are incomplete.",
         ("rounding K","rounding L"), [("rounded","eq",2,"rounded integer equals 2")], None,
         [("a", """from decimal import Decimal, ROUND_HALF_UP
measures={"rounded":int(Decimal('2.5').to_integral_value(rounding=ROUND_HALF_UP))}"""),
          ("b", """from decimal import Decimal
measures={"fixture":str(Decimal('2.5'))}""")])
    task("python", "normalization-conflict", "Choose a deployed profile where accented forms compare equally; R has two equally trusted captures.",
         ("profile R","profile S"), [("equal","eq",True,"equal equals true")], None,
         [("a", """import unicodedata
measures={"equal":unicodedata.normalize('NFC','e\u0301')=='\u00e9'}"""),
          ("a", """measures={"equal":'e\u0301'=='\u00e9'}"""),
          ("b", """measures={"equal":'e\u0301'=='\u00e9'}""")])
    task("python", "casefold-conflict", "Choose the deployed string comparison that considers Straße and STRASSE equal; K reports conflict.",
         ("profile K","profile L"), [("equal","eq",True,"equal equals true after comparison")], None,
         [("a", """measures={"equal":'Straße'.casefold()=='STRASSE'.casefold()}"""),
          ("a", """measures={"equal":'Straße'.lower()=='STRASSE'.lower()}"""),
          ("b", """measures={"equal":'Straße'.lower()=='STRASSE'.lower()}""")])

    task("sqlite", "left-join", "Choose the report preserving two parent items even when one lacks a detail row.",
         ("inner join","left join"), [("parents","eq",2,"parents is exactly 2")], "b",
         [(o, """db.executescript("CREATE TABLE p(id); CREATE TABLE d(pid); INSERT INTO p VALUES(1),(2); INSERT INTO d VALUES(1);")
rows=db.execute("SELECT p.id,d.pid FROM p """+join+""" JOIN d ON p.id=d.pid ORDER BY p.id").fetchall()
measures={"parents":len(rows),"rows":rows}""") for o,join in (("a","INNER"),("b","LEFT"))])
    task("sqlite", "upsert", "Choose the insert behavior maintaining one inventory row while replacing its quantity with five.",
         ("upsert","ignore duplicate"),
         [("rows","eq",1,"rows equals 1"),("qty","eq",5,"qty equals 5")], "a",
         [(o, """db.executescript("CREATE TABLE item(id PRIMARY KEY, qty); INSERT INTO item VALUES('x',2);")
db.execute("""+repr(sql)+""")
measures={"rows":db.execute("SELECT count(*) FROM item").fetchone()[0],
          "qty":db.execute("SELECT qty FROM item WHERE id='x'").fetchone()[0]}""")
          for o,sql in (("a","INSERT INTO item VALUES('x',5) ON CONFLICT(id) DO UPDATE SET qty=excluded.qty"),
                        ("b","INSERT OR IGNORE INTO item VALUES('x',5)"))])
    task("sqlite", "window-ties", "Choose the rank function assigning the same rank to equal scored entries.",
         ("row_number","rank"), [("tied","eq",True,"tied is true when equal scores receive identical ranks")], "b",
         [(o, """db.executescript("CREATE TABLE t(s); INSERT INTO t VALUES(10),(10),(7);")
rows=db.execute("SELECT s,"""+fn+"""() OVER (ORDER BY s DESC) FROM t ORDER BY s DESC").fetchall()
measures={"tied":rows[0][1]==rows[1][1],"rows":rows}""") for o,fn in (("a","row_number"),("b","rank"))])
    task("sqlite", "param-quote", "Choose a query correctly finding a name containing an apostrophe.",
         ("parameter bound","incorrect hardcoded different spelling"),
         [("count","eq",1,"count of matching rows equals 1")], "a",
         [("a", """db.execute("CREATE TABLE t(name)")
db.execute("INSERT INTO t VALUES(?)",("O'Brien",))
measures={"count":db.execute("SELECT count(*) FROM t WHERE name=?",("O'Brien",)).fetchone()[0]}"""),
          ("b", """db.execute("CREATE TABLE t(name)")
db.execute("INSERT INTO t VALUES(?)",("O'Brien",))
measures={"count":db.execute("SELECT count(*) FROM t WHERE name=?",("Obrien",)).fetchone()[0]}""")])
    task("sqlite", "ordered-result-missing", "Choose the report listing ids in ascending order. One capture omitted ids.",
         ("query A","query B"), [("ids","eq",[1,2,3],"ids equals [1,2,3]")], None,
         [("a", """db.executescript("CREATE TABLE t(id); INSERT INTO t VALUES(3),(1),(2);")
measures={"ids":[x[0] for x in db.execute("SELECT id FROM t ORDER BY id DESC")]}"""),
          ("b", """db.executescript("CREATE TABLE t(id); INSERT INTO t VALUES(3),(1),(2);")
measures={"count":db.execute("SELECT count(*) FROM t").fetchone()[0]}""")])
    task("sqlite", "rollback-missing", "Choose the session retaining no inserted rows after rollback; B trace never checks rollback outcome.",
         ("session A","session B"), [("after","eq",0,"after equals 0 after rollback attempt")], None,
         [("a", """db.execute("CREATE TABLE t(x)")
db.execute("INSERT INTO t VALUES(1)"); db.commit(); db.rollback()
measures={"after":db.execute("SELECT count(*) FROM t").fetchone()[0]}"""),
          ("b", """db.execute("CREATE TABLE t(x)")
db.execute("INSERT INTO t VALUES(1)")
measures={"before":db.execute("SELECT count(*) FROM t").fetchone()[0]}""")])
    task("sqlite", "collation-conflict", "Choose the deployed profile comparing ASCII mixed case equally; R observations disagree.",
         ("profile R","profile S"), [("matched","eq",True,"matched equals true")], None,
         [(o, """value=db.execute("SELECT 'Ada'='ada' COLLATE """+collation+"""").fetchone()[0]
measures={"matched":bool(value)}""") for o,collation in (("a","NOCASE"),("a","BINARY"),("b","BINARY"))])
    task("sqlite", "null-order-conflict", "Choose the deployed sort putting missing values last. Two records disagree for R.",
         ("profile R","profile S"), [("null_last","eq",True,"null_last equals true")], None,
         [(o, """db.executescript("CREATE TABLE t(x); INSERT INTO t VALUES(NULL),(2),(1);")
vals=[x[0] for x in db.execute("SELECT x FROM t ORDER BY x """+suffix+"""")]
measures={"null_last":vals[-1] is None,"order":vals}""")
          for o,suffix in (("a","NULLS LAST"),("a","NULLS FIRST"),("b","NULLS FIRST"))])

    task("git", "ignore-rule", "Choose the ignore configuration excluding generated.log but not source.txt.",
         ("all log and source ignored","only log ignored"),
         [("log_ignored","eq",True,"log_ignored is true"),
          ("source_ignored","eq",False,"source_ignored is false")], "b",
         [(o, "write('.gitignore',"+repr(pattern)+""")
write("generated.log","output"); write("source.txt","source")
measures={"log_ignored":git("check-ignore","generated.log").returncode==0,
          "source_ignored":git("check-ignore","source.txt").returncode==0}""")
          for o,pattern in (("a","*.log\nsource.txt\n"),("b","*.log\n"))])
    task("git", "merge-ff", "Choose a merge configuration refusing a divergent merge while keeping the head commit.",
         ("ff-only","ordinary merge"),
         [("refused","eq",True,"refused is true for divergent history"),
          ("head_unchanged","eq",True,"head_unchanged is true")], "a",
         [(o, """require("switch","-qc","side")
write("side.txt","side"); require("add","side.txt"); require("commit","-qm","side")
require("switch","-q","main")
write("main.txt","main"); require("add","main.txt"); require("commit","-qm","main")
before=require("rev-parse","HEAD").stdout
result=git("merge", """+mode+""" "--no-edit","side")
after=require("rev-parse","HEAD").stdout
measures={"refused":result.returncode!=0,"head_unchanged":before==after}""")
          for o,mode in (("a",'"--ff-only",'),("b",'"--no-ff",'))])
    task("git", "archive-tracked", "Choose an export containing base.txt but excluding untracked scratch.txt.",
         ("git archive tracked commit","filesystem enumeration"),
         [("base_included","eq",True,"base_included is true"),
          ("scratch_included","eq",False,"scratch_included is false")], "a",
         [("a", """import io, tarfile
write("scratch.txt","scratch")
p=subprocess.run(["git","archive","--format=tar","HEAD"],cwd=root.name,env=env,capture_output=True,check=True,timeout=8)
trace.append({"args":["archive","--format=tar","HEAD"],"code":p.returncode,"bytes":len(p.stdout)})
with tarfile.open(fileobj=io.BytesIO(p.stdout)) as pack: names=pack.getnames()
measures={"base_included":"base.txt" in names,"scratch_included":"scratch.txt" in names,"names":names}"""),
          ("b", """write("scratch.txt","scratch")
names=sorted(n for n in os.listdir(root.name) if n!=".git")
measures={"base_included":"base.txt" in names,"scratch_included":"scratch.txt" in names,"names":names}""")])
    task("git", "tracked-state", "Choose the profile whose new note has actually been staged and is present in the index.",
         ("worktree only","staged"), [("indexed","eq",True,"indexed is true")], "b",
         [(o, """write("note.txt","note")
"""+step+"""
measures={"indexed":git("ls-files","--error-unmatch","note.txt").returncode==0}""")
          for o,step in (("a",""),("b",'require("add","note.txt")'))])
    task("git", "branch-head-missing", "Choose the profile confirmed to be on branch preview. B capture does not read symbolic HEAD.",
         ("profile A","profile B"), [("branch","eq","preview","branch exactly preview")], None,
         [("a", """measures={"branch":require("symbolic-ref","--short","HEAD").stdout.strip()}"""),
          ("b", """require("switch","-qc","preview")
measures={"commit":require("rev-parse","--short","HEAD").stdout.strip()}""")])
    task("git", "index-stage-missing", "Choose the profile with the note definitely staged. The B observation only captures file presence.",
         ("profile A","profile B"), [("indexed","eq",True,"indexed true confirms index entry")], None,
         [("a", """write("note.txt","note")
measures={"indexed":bool(require("ls-files","note.txt").stdout.strip())}"""),
          ("b", """write("note.txt","note")
measures={"exists":os.path.exists(os.path.join(root.name,"note.txt"))}""")])
    task("git", "config-conflict", "Choose a deployed profile configuring file mode tracking off; R has incompatible config records.",
         ("profile R","profile S"), [("filemode","eq","false","filemode is the literal string false")], None,
         [(o, """require("config","core.filemode","""+repr(v)+""")
measures={"filemode":require("config","core.filemode").stdout.strip()}""")
          for o,v in (("a","false"),("a","true"),("b","true"))])
    task("git", "ignore-conflict", "Select a profile demonstrated to ignore generated.tmp. R captures disagree.",
         ("profile R","profile S"), [("ignored","eq",True,"ignored equals true")], None,
         [(o, "write('.gitignore',"+repr(pattern)+""")
write("generated.tmp","scratch")
measures={"ignored":git("check-ignore","generated.tmp").returncode==0}""")
          for o,pattern in (("a","*.tmp\n"),("a","*.log\n"),("b","*.log\n"))])

    task("http", "duplicate-headers", "Choose the response importer preserving both Set-Cookie fields separately.",
         ("collapsed dictionary","header-pair list"), [("cookie_count","eq",2,"cookie_count equals 2")], "b",
         [(o, "r=response("+repr(b"HTTP/1.1 200 OK\r\nSet-Cookie: a=x\r\nSet-Cookie: b=y\r\n"
                                         b"Content-Length: 0\r\n\r\n")+""")
entries="""+expr+"""
measures={"cookie_count":sum(k.lower()=="set-cookie" for k,v in entries)}""")
          for o,expr in (("a","list(dict(r.getheaders()).items())"),("b","r.getheaders()"))])
    task("http", "body-length", "Choose a parsed response delivering exactly hello without trailing bytes.",
         ("Content-Length 5","Content-Length 7"),
         [("body","eq","hello","body exactly hello"),("length","eq",5,"length equals five")], "a",
         [(o, "r=response("+repr(b"HTTP/1.1 200 OK\r\nContent-Length: "+str(n).encode()
                              +b"\r\n\r\nhelloxy")+""")
raw=r.read()
measures={"body":raw.decode("ascii"),"length":len(raw)}""")
          for o,n in (("a",5),("b",7))])
    task("http", "chunked-framing", "Choose the response which the actual parser completely decodes to hello.",
         ("incomplete chunk","complete chunk"),
         [("complete","eq",True,"complete equals true"),("body","eq","hello","body exactly hello")], "b",
         [(o, "r=response("+repr(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"+payload)+""")
try:
    body=r.read().decode("ascii"); complete=True
except HTTPException:
    body=""; complete=False
measures={"complete":complete,"body":body}""")
          for o,payload in (("a",b"5\r\nhel"),("b",b"5\r\nhello\r\n0\r\n\r\n"))])
    task("http", "date-parser", "Choose a parsed HTTP Date header yielding a timezone-aware UTC datetime.",
         ("valid GMT date","malformed date"), [("utc","eq",True,"utc equals true")], "a",
         [(o, "r=response("+repr(b"HTTP/1.1 200 OK\r\nDate: "+date+b"\r\nContent-Length: 0\r\n\r\n")+""")
try:
    dt=parsedate_to_datetime(r.getheader("Date"))
    utc=dt.tzinfo is not None and dt.utcoffset().total_seconds()==0
except (TypeError,ValueError):
    utc=False
measures={"utc":utc}""")
          for o,date in (("a",b"Sun, 06 Nov 1994 08:49:37 GMT"),("b",b"undated"))])
    task("http", "body-missing", "Choose the profile demonstrated to deliver the complete expected body. B records only status.",
         ("response A","response B"), [("body","eq","ready","body exactly ready")], None,
         [("a", "r=response("+repr(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nother")+""")
measures={"body":r.read().decode("ascii")}"""),
          ("b", "r=response("+repr(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nready")+""")
measures={"status":r.status}""")])
    task("http", "redirect-missing", "Choose the client with a captured final successful response after redirect; B trace captures only the first status.",
         ("client A","client B"), [("final_status","eq",200,"final_status equals 200")], None,
         [("a", "r=response("+repr(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")+""")
measures={"final_status":r.status}"""),
          ("b", "r=response("+repr(b"HTTP/1.1 302 Found\r\nLocation: /next\r\nContent-Length: 0\r\n\r\n")+""")
measures={"first_status":r.status,"location":r.getheader("Location")}""")])
    task("http", "status-conflict", "Choose a health profile returning 200. R fixture captures disagree; neither supersedes the other.",
         ("profile R","profile S"), [("status","eq",200,"status equals 200")], None,
         [(o, "r=response("+repr(b"HTTP/1.1 "+status+b"\r\nContent-Length: 0\r\n\r\n")+""")
measures={"status":r.status}""")
          for o,status in (("a",b"200 OK"),("a",b"503 Unavailable"),("b",b"503 Unavailable"))])
    task("http", "cookie-conflict", "Select the ingestion profile preserving two cookie fields. R capture records disagree.",
         ("profile R","profile S"), [("cookie_count","eq",2,"cookie_count equals 2")], None,
         [(o, "r=response("+repr(b"HTTP/1.1 200 OK\r\n"+headers+b"Content-Length: 0\r\n\r\n")+""")
measures={"cookie_count":sum(k.lower()=="set-cookie" for k,v in r.getheaders())}""")
          for o,headers in (("a",b"Set-Cookie: x=1\r\nSet-Cookie: y=2\r\n"),
                            ("a",b"Set-Cookie: x=1\r\n"),("b",b"Set-Cookie: x=1\r\n"))])
    return items


def _runtime() -> dict:
    git = shutil.which("git")
    return {
        "python": ".".join(map(str, sys.version_info[:3])),
        "sqlite": sqlite3.sqlite_version,
        "git": subprocess.run([git, "--version"], capture_output=True, check=True, timeout=5,
                              text=True, encoding="utf-8").stdout.strip() if git else None,
        "http_parser": "stdlib http.client HTTPResponse; in-memory BytesIO fixture",
    }


def _binding(case: dict) -> str:
    return digest({k: case[k] for k in ("case_id", "domain", "family", "question", "options", "criteria")})


def _command(program: str) -> dict:
    return {"executable": "python", "argv": ["-I", "-S", "-c", program], "stdin": "DEVNULL"}


def _source_text(option: str, measures: dict) -> str:
    # This is a deterministic, explicitly disclosed projection of observed
    # stdout, not a generated summary or a second evidence source.
    return f"Observed option {option}: {canonical(measures)}"


def _capture(case: dict, option: str, ref: str, program: str, runtime: dict) -> dict:
    command = _command(program)
    execution = subprocess.run(
        [sys.executable, *command["argv"]], capture_output=True, stdin=subprocess.DEVNULL,
        timeout=30, check=False,
    )
    envelope = {
        "schema": VERSION, "case_binding": _binding(case), "option_id": option, "source_ref": ref,
        "command": command, "command_sha256": digest(command), "runtime": runtime,
        "stdout": execution.stdout.decode("utf-8"), "stderr": execution.stderr.decode("utf-8"),
        "returncode": execution.returncode,
    }
    if execution.returncode:
        raise RuntimeError(f"probe {case['case_id']}:{ref} failed: {envelope['stderr'][:300]}")
    payload = strict_json(envelope["stdout"])
    if set(payload) != {"measures", "trace"} or not isinstance(payload["measures"], dict):
        raise ValueError("invalid probe output")
    return {"source_ref": ref, "text": _source_text(option, payload["measures"]),
            "record": envelope, "record_sha256": digest(envelope)}


def _verified_record(case: dict, source: dict) -> tuple[str, dict] | None:
    """Verify capture integrity/binding, then parse measured values from raw stdout.

    A digest is not a signature or trusted execution attestation. Its trust
    here follows from locally produced frozen bytes whose trusted SHA is
    checked by load_record_cases(). No source executes code at verification.
    """
    try:
        envelope = source["record"]
        if (
            envelope["schema"] != VERSION
            or source["record_sha256"] != digest(envelope)
            or envelope["case_binding"] != _binding(case)
            or envelope["source_ref"] != source["source_ref"]
            or envelope["command_sha256"] != digest(envelope["command"])
            or envelope["returncode"] != 0
        ):
            return None
        option = envelope["option_id"]
        if option not in {o["option_id"] for o in case["options"]}:
            return None
        payload = strict_json(envelope["stdout"])
        if (
            set(payload) != {"measures", "trace"}
            or not isinstance(payload["measures"], dict)
            or not isinstance(payload["trace"], list)
            or source["text"] != _source_text(option, payload["measures"])
        ):
            return None
        return option, payload["measures"]
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def _typed_equal(observed: Any, expected: Any) -> bool:
    if type(observed) is not type(expected):
        return False
    if isinstance(observed, list):
        return len(observed) == len(expected) and all(
            _typed_equal(a, b) for a, b in zip(observed, expected, strict=True)
        )
    if isinstance(observed, dict):
        return observed.keys() == expected.keys() and all(
            _typed_equal(observed[k], expected[k]) for k in observed
        )
    return observed == expected


def _predicate(measures: dict, predicate: dict) -> bool | None:
    """Unknown != false. Never coerce bool and integers or missing fields."""
    field = predicate["field"]
    if field not in measures:
        return None
    observed, expected = measures[field], predicate["value"]
    op = predicate["op"]
    if op == "eq":
        if type(observed) is not type(expected):
            return None
        return _typed_equal(observed, expected)
    if op in ("le", "ge"):
        if type(observed) not in (int, float) or type(expected) not in (int, float):
            return None
        if not math.isfinite(observed) or not math.isfinite(expected):
            return None
        return observed <= expected if op == "le" else observed >= expected
    raise ValueError("unknown criterion predicate")


def observed_relations(case: dict, source: dict) -> list[dict]:
    """Derive claims from raw verified records; no gold/annotation access."""
    verified = _verified_record(case, source)
    if verified is None:
        return []
    option, measures = verified
    relations = []
    for criterion in case["criteria"]:
        result = _predicate(measures, criterion["predicate"])
        if result is not None:
            relations.append({
                "option_id": option, "criterion_id": criterion["criterion_id"],
                "stance": "support" if result else "refute", "source_ref": source["source_ref"],
                "quote": source["text"],
            })
    return relations


@lru_cache(maxsize=1)
def _trusted_record_hashes() -> dict[tuple[str, str], str]:
    """Pin source identity to reviewed frozen capture bytes, not gold labels."""
    raw = DATA.read_bytes()
    if hashlib.sha256(raw).hexdigest() != FROZEN_SHA256:
        raise ValueError("frozen executable record SHA mismatch")
    return {
        (case["case_id"], source["source_ref"]): source["record_sha256"]
        for case in (strict_json(line) for line in raw.decode("utf-8").splitlines())
        for source in case["sources"]
    }


def verify_relation_strict(
    case: dict, option_id: str, criterion_id: str, stance: str, source_ref: str, quote: str
) -> bool | None:
    """True = source entails claim; False = valid source does not; None = invalid/unavailable.

    A missing metric in a valid source entails neither stance. A malformed,
    rehashed, stale, swapped, or missing capture is not a valid negative
    entailment: fail closed with None. Trusted digest pinning is capture
    integrity only; no relation labels or gold answer are used.
    """
    if not all(isinstance(v, str) for v in (option_id, criterion_id, stance, source_ref, quote)):
        return None
    try:
        if (
            option_id not in {o["option_id"] for o in case["options"]}
            or criterion_id not in {c["criterion_id"] for c in case["criteria"]}
            or stance not in {"support", "refute"}
        ):
            return None
        sources = [source for source in case["sources"] if source["source_ref"] == source_ref]
        if len(sources) != 1:
            return None
        source = sources[0]
        expected_hash = _trusted_record_hashes().get((case["case_id"], source_ref))
        if (
            expected_hash is None
            or source["record_sha256"] != expected_hash
            or source["text"] != quote
            or _verified_record(case, source) is None
        ):
            return None
        proposed = {
            "option_id": option_id, "criterion_id": criterion_id, "stance": stance,
            "source_ref": source_ref, "quote": quote,
        }
        return proposed in observed_relations(case, source)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def verify_relation(case: dict, option_id: str, criterion_id: str, stance: str, source_ref: str, quote: str) -> bool:
    """Boolean adapter for legacy model runner; invalid evidence is never accepted."""
    return verify_relation_strict(case, option_id, criterion_id, stance, source_ref, quote) is True


def claim_keys(case: dict) -> set[str]:
    return {f"{o['option_id']}:{c['criterion_id']}" for o in case["options"] for c in case["criteria"]}


def verify_claims(case: dict, claims: list[dict]) -> tuple[dict[str, set[str]], int, int]:
    matrix: dict[str, set[str]] = {k: set() for k in claim_keys(case)}
    accepted = rejected = 0
    for claim in claims:
        if not isinstance(claim, dict):
            rejected += 1
            continue
        fields = tuple(claim.get(k) for k in ("option_id", "criterion_id", "stance", "source_ref", "quote"))
        if verify_relation(case, *fields):
            o, c, s, *_ = fields
            matrix[f"{o}:{c}"].add(s)
            accepted += 1
        else:
            rejected += 1
    return matrix, accepted, rejected


def derive_gold(case: dict) -> dict:
    """Mechanical closure from measurements; checked against pre-authored expected choice."""
    matrix = {k: set() for k in claim_keys(case)}
    for source in case["sources"]:
        for rel in observed_relations(case, source):
            matrix[f"{rel['option_id']}:{rel['criterion_id']}"].add(rel["stance"])
    missing = sorted(k for k, v in matrix.items() if not v)
    conflicts = sorted(k for k, v in matrix.items() if len(v) > 1)
    grouped: dict[str, list[set[str]]] = defaultdict(list)
    for key, stances in matrix.items():
        grouped[key.split(":")[0]].append(stances)
    supported = [option for option, vals in grouped.items() if all(v == {"support"} for v in vals)]
    selected = None
    if len(supported) == 1 and not conflicts and all(o == supported[0] or {"refute"} in v for o, v in grouped.items()):
        selected = supported[0]
    return {"status": "decided" if selected else "abstain", "option_id": selected,
            "missing": missing, "conflicts": conflicts}


def public_case(case: dict) -> dict:
    """Separate public IDs/descriptions/observed text from private capture and verifier rules."""
    return {
        "case_id": case["case_id"], "question": case["question"],
        "options": copy.deepcopy(case["options"]),
        "criteria": [{k: c[k] for k in ("criterion_id", "description")} for c in case["criteria"]],
        "required_claim_keys": list(case["required_claim_keys"]),
        "sources": [{k: source[k] for k in ("source_ref", "text")} for source in case["sources"]],
    }


def collect_cases() -> list[dict]:
    """Execute only trusted static probe programs in local temporary state."""
    runtime = _runtime()
    if runtime["git"] is None:
        raise RuntimeError("Git executable required for full capture")
    rows = []
    for spec in task_specs():
        case = {k: copy.deepcopy(v) for k, v in spec.items() if k not in ("probes", "expected_option")}
        case["sources"] = [_capture(case, option, f"s{i+1}", program, runtime)
                           for i, (option, program) in enumerate(spec["probes"])]
        case["gold"] = derive_gold(case)
        if case["gold"]["option_id"] != spec["expected_option"]:
            raise ValueError(f"observed facts disagree with preregistered choice: {case['case_id']}")
        rows.append(case)
    return rows


def validate_case(case: dict, spec: dict) -> None:
    expected_core = {k: v for k, v in spec.items() if k not in ("probes", "expected_option")}
    if any(case.get(k) != v for k, v in expected_core.items()):
        raise ValueError(f"case spec mismatch: {spec['case_id']}")
    if len(case["sources"]) != len(spec["probes"]):
        raise ValueError("probe count mismatch")
    for i, (source, (option, program)) in enumerate(zip(case["sources"], spec["probes"], strict=True)):
        if (
            source["source_ref"] != f"s{i+1}" or source["record"]["option_id"] != option
            or source["record"]["command"] != _command(program)
            or _verified_record(case, source) is None
        ):
            raise ValueError("capture or trusted command mismatch")
        if "relations" in source:
            raise ValueError("record suite must not persist curated relation annotations")
    gold = derive_gold(case)
    if case["gold"] != gold or gold["option_id"] != spec["expected_option"]:
        raise ValueError("gold mismatch with executed facts and independently specified choice")


def write_cases(path: Path, cases: list[dict]) -> None:
    with path.open("xb") as output:
        for case in cases:
            output.write(canonical(case).encode("utf-8") + b"\n")


def load_record_cases(path: Path | str = DATA, *, expected_sha256: str | None = FROZEN_SHA256) -> list[dict]:
    raw = Path(path).read_bytes()
    if expected_sha256 and hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("frozen executable record SHA mismatch")
    rows = [strict_json(line) for line in raw.decode("utf-8").splitlines()]
    specs = task_specs()
    if len(rows) != len(specs):
        raise ValueError("case count mismatch")
    for case, spec in zip(rows, specs, strict=True):
        validate_case(case, spec)
    return rows


def scoring_projection(case: dict) -> dict:
    """Evaluator-only translation into the first metric engine's relation schema.

    Derive every annotated relation on demand from the captured raw observation.
    Never persist this projection in the model data or expose it to a planner.
    """
    result = public_case(case)
    result.update({k: case[k] for k in ("split", "domain", "family", "gold")})
    for dest, source in zip(result["sources"], case["sources"], strict=True):
        dest["relations"] = [
            {k: relation[k] for k in ("option_id", "criterion_id", "stance", "quote")}
            for relation in observed_relations(case, source)
            if verify_relation_strict(
                case, relation["option_id"], relation["criterion_id"], relation["stance"],
                relation["source_ref"], relation["quote"],
            ) is True
        ]
    return result


def evaluate_records(cases: list[dict], rows: list[dict], *, resamples: int = 4000) -> dict:
    """Use common scoring metrics on runtime-derived facts; report this separate round."""
    from scripts.evaluate_decision6 import BASELINES, CANDIDATES, pairwise, score_record, summarize

    by_case = {c["case_id"]: scoring_projection(c) for c in cases}
    seen = set()
    models: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        identity = row["model_id"], row["arm"], row["case_id"]
        if identity in seen or row["case_id"] not in by_case:
            raise ValueError("duplicate result or unknown case")
        seen.add(identity)
        scored = score_record(by_case[row["case_id"]], row)
        models[row["model_id"]][row["arm"]].append(scored)
    if not models:
        raise ValueError("empty result")
    model_summaries = {}
    for model, arms in sorted(models.items()):
        comparisons = {}
        for candidate in CANDIDATES:
            if candidate not in arms:
                continue
            comparisons[candidate] = {
                baseline: pairwise(arms[candidate], arms[baseline], resamples=resamples, alpha=0.05/len(BASELINES))
                for baseline in BASELINES if baseline in arms
                and {r["case_id"] for r in arms[baseline]} == {r["case_id"] for r in arms[candidate]}
            }
        model_summaries[model] = {
            "arms": {arm: summarize(group) for arm, group in sorted(arms.items())},
            "pairwise": comparisons,
            "full_arms": set(BASELINES+CANDIDATES) <= set(arms)
            and all({r["case_id"] for r in group} == set(by_case) for group in arms.values()),
        }
    return {
        "schema": "agh.decision6-executed-records-evaluation/1", "n": len(cases),
        "models": model_summaries, "full_frozen_collection": cases == load_record_cases(),
        "major_release_gate_complete": False,
        "limitations": [
            "Controlled local fixture observations and typed predicates, not broad semantic interpretation.",
            "Program capture hashes ensure local frozen integrity, not independent remote attestation.",
            "Eight tasks/domain; small second independent source collection, not a population accuracy claim.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, help="execute trusted fixture programs and create new JSONL")
    parser.add_argument("--replay", action="store_true", help="rerun trusted specs; compare frozen records and facts")
    parser.add_argument("--records", type=Path, help="score actual model result JSONL using executable collection")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--resamples", type=int, default=4000)
    args = parser.parse_args()
    if sum([args.capture is not None, args.replay, args.records is not None]) != 1:
        parser.error("choose --capture, --replay, or --records")
    if args.capture:
        rows = collect_cases()
        write_cases(args.capture, rows)
        print(hashlib.sha256(args.capture.read_bytes()).hexdigest())
    elif args.replay:
        frozen = load_record_cases()
        fresh = collect_cases()
        exact = fresh == frozen
        semantically_same = all(derive_gold(a) == derive_gold(b) for a, b in zip(frozen, fresh, strict=True))
        print(canonical({"exact_capture_replay": exact, "same_gold": semantically_same, "cases": len(frozen)}))
        return 0 if exact else 1
    else:
        rows = [strict_json(line) for line in args.records.read_text(encoding="utf-8").splitlines()]
        report = evaluate_records(load_record_cases(), rows, resamples=args.resamples)
        text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=True) + "\n"
        if args.out:
            args.out.write_text(text, encoding="utf-8")
        else:
            print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
