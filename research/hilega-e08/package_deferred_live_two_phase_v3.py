"""Build a standalone two-phase release, preserving the exact V2 payload."""
import hashlib,runpy
from pathlib import Path
root=Path(__file__).resolve().parents[2];d=root.parent/"deliverables"
base=runpy.run_path(str(d/"deploy_hilega_e08_deferred_live_v2.py"),run_name="qualified_payload")
keys=("SOURCES","STAGE","STAGE_HASHES","INSTALL","FRONTEND_BEFORE","PINNED_RUNTIME")
source=root/"research/hilega-e08/deploy_deferred_live_two_phase_v3.py"
code=source.read_text();needle="# Embedded payload assembled from reviewed local source."
assert code.count(needle)==1
out=d/"deploy_hilega_e08_deferred_live_two_phase_v3.py"
assert not out.exists()
artifact=code.replace(needle,"\n".join(k+" = "+repr(base[k]) for k in keys))
compile(artifact,str(out),"exec")
out.write_text(artifact)
print(out,out.stat().st_size,hashlib.sha256(out.read_bytes()).hexdigest())
