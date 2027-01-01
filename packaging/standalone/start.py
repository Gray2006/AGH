import sys, os, subprocess
from pathlib import Path
from agh.cli import main
if len(sys.argv)>1:
    sys.exit(main())
try:
    main(['--help'])
except SystemExit as exc:
    if exc.code: raise
os.environ['PATH']=str(Path(sys.executable).parent)+os.pathsep+os.environ['PATH']
print('\nAGH Preview   |   agh --help   |   exit\n',flush=True)
sys.exit(subprocess.call([os.environ['COMSPEC'],'/d','/k']))
