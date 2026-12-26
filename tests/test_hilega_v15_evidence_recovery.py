from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import importlib.util
import json
import unittest

spec=importlib.util.spec_from_file_location('recover',Path(__file__).resolve().parents[1]/'scripts/recover_hilega_v15_evidence_v1.py')
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class Tests(unittest.TestCase):
    def test_complete_chain_and_tamper(self):
        d=date(2026,12,24)
        start=datetime.fromisoformat('2026-12-24T09:15:00+05:30')
        rows=[dict(timestamp=(start+timedelta(minutes=i)).isoformat(),open=100+i,high=101+i,low=99+i,close=100+i) for i in range(375)]
        with TemporaryDirectory() as td:
            f=Path(td)/'evidence.jsonl'
            seq=0;prev='0'*64
            with f.open('w') as out:
                for n in range(3,376,3):
                    observed=(start+timedelta(minutes=n)).isoformat()
                    seq+=1
                    row=dict(model=m.MODEL,sequence=seq,previous_hash=prev,kind='underlying',
                             acquired_utc=observed,status='OK',args={'now':observed},response=rows[:min(n+1,375)])
                    prev=m.digest(row);row['record_hash']=prev
                    out.write(json.dumps(row)+'\n')
            result,proof=m.extract_market(f,d)
            self.assertEqual(len(result),375)
            self.assertEqual(len(proof['boundaries']),125)
            original=f.read_bytes()
            f.write_bytes(original.replace(b'"open": 100',b'"open": 101',1))
            with self.assertRaisesRegex(ValueError,'CHAIN_INVALID'):
                m.extract_market(f,d)
            f.write_bytes(original[:original.rfind(b'\n',0,len(original)-1)+1])
            with self.assertRaisesRegex(ValueError,'MARKET_EVIDENCE_INCOMPLETE'):
                m.extract_market(f,d)

    def test_historical_strict_grid(self):
        d=date(2026,12,24)
        start=datetime.fromisoformat('2026-12-24T09:15:00+05:30')
        candles=[[(start+timedelta(minutes=i)).isoformat(),100,101,99,100,0,0]
                 for i in range(375)]
        def raw(rows):
            return json.dumps(dict(status='success',data=dict(candles=rows))).encode()
        self.assertEqual(len(m.historical_rows(raw(candles[::-1]),d)),375)
        for invalid in (candles[:-1], candles[:-1]+[candles[0]], candles+[[*candles[-1]]]):
            with self.assertRaises(ValueError):
                m.historical_rows(raw(invalid),d)
        with self.assertRaises(ValueError):
            m.historical_rows(raw(candles),date(2026,12,23))

    def test_historical_reviewed_postclose_extension(self):
        d=date(2026,12,24)
        start=datetime.fromisoformat('2026-12-24T09:15:00+05:30')
        candles=[[(start+timedelta(minutes=i)).isoformat(),100,101,99,100,0,0]
                 for i in range(384)]
        def raw(rows):
            return json.dumps(dict(status='success',data=dict(candles=rows))).encode()
        self.assertEqual(m.historical_rows(raw(candles[::-1]),d),
                         m.historical_rows(raw(candles[:375]),d))
        for invalid in (candles[1:], candles+[candles[-1]], candles+[candles[0]],
                        candles+[[ (start+timedelta(minutes=384)).isoformat(),100,101,99,100,0,0]]):
            with self.assertRaises(ValueError):
                m.historical_rows(raw(invalid),d)

if __name__=='__main__':unittest.main()
