import unittest, tempfile,sys,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from replay import run
class Replay(unittest.TestCase):
 def test_synthetic_parity(self):
  import datetime as d
  t=d.datetime(2026,12,15,4,tzinfo=d.timezone.utc)
  def ts(i):return (t+d.timedelta(seconds=i)).isoformat()
  c=dict(id="x",side="CE",contract="SYNTHETIC",quantity=1,entry_at=ts(0),entry_spot_at=ts(0),entry_spot=1000,option_entry_fill=100,roundtrip_cost_rupees=1,observations=[])
  for i,p,opt in [(1,1040,120),(2,1020,110),(3,1015,108),(4,1000,100),(5,999,99)]:
   c["observations"].append(dict(at=ts(i),spot=p,spot_at=ts(i),option_bid=opt,option_quote_at=ts(i),option_exit_fill=opt,existing=["RSI"] if i==3 else [],safety=["SESSION_CLOSE"] if i==4 else []))
  data=dict(candidates=[c],baseline_reference={"x":{"exit_at":ts(4),"reason":"RSI","net_pnl":-1}})
  with tempfile.TemporaryDirectory() as td:
   out=Path(td)/"out";run(data,out);r=json.loads((out/"summary.json").read_text())["results"]
   self.assertEqual(r["matched_A"]["net_pnl"],-1);self.assertEqual(r["matched_B"]["net_pnl"],7);self.assertEqual(r["matched_C"]["net_pnl"],7)
   data["baseline_reference"]["x"]["net_pnl"]=999
   with self.assertRaisesRegex(ValueError,"BASELINE_EXIT_PARITY_FAIL"):run(data,Path(td)/"bad")
