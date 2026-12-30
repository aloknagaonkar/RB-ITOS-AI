import json,sys,tempfile,unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import research_nifty_oi_pcr_fcw_combined_v1 as c

T=datetime(2026,12,29,4,tzinfo=timezone.utc)
def body(o=106,h=112,l=102,cl=110):return dict(open=o,high=h,low=l,close=cl)
def snapshot(key="a",expiry="x"):
    return dict(expiry=expiry,catalog=[dict(strike=100,side="CE",key=key),dict(strike=100,side="PE",key="b")])
def leg(oi=2_000_000):return dict(call_oi=oi,put_oi=oi,call_ltp=100,put_ltp=100)
def wall(w,n,key="a",expiry="x",oi=2_000_000,full=True):
    return c.fixed_events(w,T+timedelta(minutes=3*n),expiry,110,body() if full else None,{100:leg(oi)},snapshot(key,expiry))

class Tests(unittest.TestCase):
    def test_matrix_and_dates(self):
        self.assertEqual(len(c.EXACT_DATES),50)
        self.assertEqual(len(c.MODELS),24)
        self.assertEqual(len(set(c.MODELS)),24)
        self.assertEqual(len(c.MODELS)*len(c.VARIANTS),72)
    def test_selected_pcr_not_change_or_ladder(self):
        r=dict(base=100,pcr=9,selected=[dict(strike=x,call_oi=100,put_oi=120) for x in (100,150,200)])
        self.assertEqual(c.basket_pcr(r),1.2)
        r["selected"][0]["call_oi"]=None;self.assertIsNone(c.basket_pcr(r))
        r["selected"][0]["call_oi"]=100;r["selected"][1]["strike"]=100;self.assertIsNone(c.basket_pcr(r))
        r["selected"]=[dict(strike=x,call_oi=0,put_oi=120) for x in (100,150,200)];self.assertIsNone(c.basket_pcr(r))
    def test_no_future_or_same_bar_establishment(self):
        w={}
        for n in range(4):self.assertEqual(wall(w,n),{})
        x=wall(w,4);self.assertEqual(x["CE",100]["kind"],"FARSH_BOUNCE")
        self.assertEqual(x["CE",100]["prior_age"],9)
    def test_gap_expiry_and_contract_reset(self):
        for what in ("GAP","KEY","EXPIRY"):
            w={}
            for n in range(4):wall(w,n)
            if what=="GAP":self.assertEqual(wall(w,5),{})
            if what=="KEY":self.assertEqual(wall(w,4,key="c"),{})
            if what=="EXPIRY":self.assertEqual(wall(w,4,expiry="y"),{})
    def test_missing_current_oi_or_full_body_fail_closed(self):
        for mode in ("oi","body"):
            w={}
            for n in range(4):wall(w,n)
            self.assertEqual(wall(w,4,oi=900_000) if mode=="oi" else wall(w,4,full=False),{})
    def test_wall_gate_exact_identity(self):
        svc=SimpleNamespace(wall_at=lambda row,side:{"strike":row["wall"]})
        row=dict(recommendations={"ITM":{"side":"CE"}},wall=100,expiry="x")
        ev={("CE",100):dict(expiry="x",kind="FARSH_BOUNCE")}
        self.assertIsNotNone(c.wall_gate(row,svc,ev,None))
        self.assertIsNone(c.wall_gate(row,svc,ev,"pcr_directional_threshold"))
        self.assertIsNone(c.wall_gate(dict(row,wall=150),svc,ev,None))
        self.assertIsNone(c.wall_gate(dict(row,expiry="y"),svc,ev,None))
    def test_alternative_pcr_reenrich_only_alternative(self):
        class S:
            @staticmethod
            def make_row(s,i,t,b,h):return dict(base=b,selected=[dict(strike=x,call_oi=100,put_oi=120) for x in (b,b+50,b+100)],pcr=.8)
            @staticmethod
            def enrich(row,history):row["seen_pcr"]=row["pcr"];return row
        self.assertEqual(c.row_for(S,{},1,T,100,[],"LADDER")["pcr"],.8)
        self.assertEqual(c.row_for(S,{},1,T,100,[],"THREE_STRIKE")["seen_pcr"],1.2)
    def test_cost_drawdown(self):
        self.assertEqual(c.metrics([100,-150,75])["max_closed_drawdown"],150)
        self.assertEqual(c.metrics([100,-150,75])["net"],25)
    def test_report_cohort_and_pins(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/"fcw";r=Path(d)/"role";f.mkdir();r.mkdir()
            baskets={b:{v:dict(zip(("closed","priced_net","max_closed_drawdown","shifts"),vals)) for v,vals in vs.items()} for b,vs in c.REFERENCE_TOTALS.items()}
            a=dict(model="NIFTY_FCW_LIFECYCLE_RESEARCH_V1",baseline_verified=True,observation_only=True,broker_execution_enabled=False,dates=c.EXACT_DATES,baskets={"ALL":baskets})
            z=dict(model="NIFTY_OI_WALL_ROLE_RETEST_RESEARCH_V1",prior_report_baseline_verified=True,observation_only=True,broker_execution_enabled=False,accepted_dates=c.EXACT_DATES)
            (f/"summary.json").write_text(json.dumps(a));(r/"summary.json").write_text(json.dumps(z))
            for day in c.EXACT_DATES:
                (f/(day+".json")).write_text("{}");(r/(day+".json")).write_text("{}")
            self.assertEqual(c.check_reports(f,r),c.EXACT_DATES)
            a["dates"]=a["dates"][:-1];(f/"summary.json").write_text(json.dumps(a))
            with self.assertRaisesRegex(ValueError,"COHORT_MISMATCH"):c.check_reports(f,r)
    def test_reconcile_mismatch_fails(self):
        t=dict(observation_id=1,side="CE",strike=100,expiry="x",entry_at=T.isoformat(),entry_spot=105,entry_ltp=100,stop=80,target=150,exit_at=T.isoformat(),exit_spot=150,exit_ltp=120,exit_reason="TARGET",itm_pnl=1300)
        ref=dict(day="d",baseline_verified=True,trades={b:{"E":[t],"F":[]} for b in c.CONFIGS},positions={b:{"E":None,"F":None} for b in c.CONFIGS},shifts={b:0 for b in c.CONFIGS})
        role=dict(day="d",reference_baseline_match=True,trades={"BASE_E":[t],"BASE_F":[]},open_positions={"BASE_E":None,"BASE_F":None})
        trades={c.label((b,"LADDER","NONE")):{"E":[dict(t)],"F":[]} for b in c.CONFIGS}
        pos={c.label((b,"LADDER","NONE")):{"E":None,"F":None} for b in c.CONFIGS}
        c.reconcile("d",trades,pos,ref["shifts"],ref,role)
        trades[c.label(c.BASE)]["E"][0]["itm_pnl"]+=1
        with self.assertRaisesRegex(ValueError,"FCW_CLOSED_IDENTITY_MISMATCH"):c.reconcile("d",trades,pos,ref["shifts"],ref,role)
if __name__=="__main__":unittest.main()
