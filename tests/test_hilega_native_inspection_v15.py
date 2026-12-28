import copy
import unittest
from market_lab.hilega_rsi_two_route_v1.native_inspection import inspection,V15_VERSION

class NativeInspectionV15(unittest.TestCase):
    def test_body60_and_entry_window(self):
        a=dict(strategy_version=V15_VERSION,checks=[dict(direction='BULLISH',status='WAIT',entry_window_open=False,frame={'close':25000},moderate_entry_strength=dict(body_pct=62,checks=dict(body_at_least_60pct=True,adverse_wick_at_most_20pct=False)),route_checks={'Normal Route':{'entry_window_open':False}},reasons=['OUTSIDE_NEW_ENTRY_WINDOW_0930_1400_IST'])])
        original=copy.deepcopy(a);out=inspection(a)
        body=next(r for r in out if r['label'].endswith('body_at_least_60pct'))
        self.assertEqual((body['status'],body['value']),('PASS','62'))
        self.assertIn('>=60%',body['requirement'])
        self.assertTrue(any(r['label'].endswith('New entry window') and r['status']=='FAIL' for r in out))
        self.assertEqual(a,original)
    def test_followup_not_body60(self):
        a=dict(strategy_version=V15_VERSION,checks=[dict(direction='BEARISH',status='WAIT',policy_strength60={'confirmation':dict(checks={'adverse_wick_at_most_body':True},adverse_wick_points=4)},policy_zone_followup={'phase':'FOLLOWUP_CONFIRMED','checks':{'close_beyond_signal':True}})])
        out=inspection(a);self.assertTrue(any(r['label'].endswith('adverse_wick_at_most_body') and r['value']=='4' and 'follow-up' in r['requirement'] for r in out))
        self.assertFalse(any('>=60%' in r['requirement'] for r in out))
    def test_old_route_no_invented_pass(self):
        a=dict(strategy_version=V15_VERSION,checks=[dict(direction='BEARISH',status='WAIT',old_hilega_in_zone={'zones':['Z'],'confirmed':False},current_entry_checks_not_applicable=True)],exit_validation={'exit_policy_owner':'OLD_HILEGA_3_0_2','old_structural_exit':False,'unknown_flag':None})
        out=inspection(a);self.assertTrue(any(r['label'].endswith('Old in-zone selector') and r['status']=='FAIL' for r in out))
        self.assertTrue(any(r['label']=='Exit · old_structural_exit' and r['status']=='FAIL' for r in out))
        self.assertFalse(any('Normal gate' in r['label'] for r in out))
    def test_empty_and_versions(self):
        self.assertIn('V1.5.0',inspection({'strategy_version':V15_VERSION,'checks':[]})[0]['value'])
        self.assertIn('Moderate every entry',inspection({'strategy_version':'1.2.0','checks':[]})[0]['value'])
        self.assertTrue(any('BODY60' in r['value'] for r in inspection({'strategy_version':'1.4.0','checks':[]})))
    def test_missing_recorded_flags_are_info(self):
        a={'strategy_version':V15_VERSION,'checks':[{'direction':'BEARISH','status':'WAIT','route_checks':{'Normal Route':{'new_unknown_gate':None}}}]}
        row=next(r for r in inspection(a) if r['label'].endswith('new_unknown_gate'))
        self.assertEqual(row['status'],'INFO')
if __name__=='__main__': unittest.main()
