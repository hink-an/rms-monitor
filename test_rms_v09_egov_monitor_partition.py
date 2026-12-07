import copy, hashlib, json, os, unittest, zipfile
from collections import Counter
from rms_v09_egov_monitor_partition import diagnose
from rms_v09_egov_cross_reference import reconcile

class PartitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with zipfile.ZipFile(os.environ['RMS_TEST_ARTIFACT']) as z:
            assert z.testzip() is None
            cls.report=json.loads(z.read('report.json'))
            cls.raw={n:z.read(n) for n in z.namelist() if n.endswith('.raw')}
    def run_case(self,r=None,o=None):
        r=copy.deepcopy(self.report if r is None else r); o=dict(self.raw if o is None else o)
        before=copy.deepcopy(r); raw_before=dict(o)
        d=diagnose(r,o)
        self.assertEqual(r,before); self.assertEqual(o,raw_before)
        self.assertEqual(d['status'],'HOLD'); self.assertTrue(d['human_approval_required'])
        for k in ('comparison_allowed','notification_sent','rms_modified','legal_link_confirmed','tracking_closed'):
            self.assertFalse(d[k])
        return d
    def assert_block(self,d):
        self.assertTrue(d['acquisition_issues'])
        self.assertFalse(any(x.get('supplement')=='SUPPLEMENT_CANDIDATE' for x in d['unresolved']))
    def test_baseline(self):
        d=self.run_case(); self.assertEqual(len(d['groups']),159); self.assertEqual(len(d['unresolved']),8)
        self.assertEqual(Counter(x['supplement'] for x in d['unresolved']),{'NO_EVIDENCE':7,'SUPPLEMENT_CANDIDATE':1})
    def test_partition(self):
        d=self.run_case(); self.assertEqual(d['attribute_counts'],{'HISTORICAL_REFERENCE':149,'REVIEW_REQUIRED':150,'FOLLOW_UP_CANDIDATE':2,'MONITOR_CANDIDATE':9})
        self.assertTrue(all(g['tracking_end']=='NOT_ESTABLISHED' for g in d['groups']))
    def test_missing_raw(self):
        o=dict(self.raw); o.pop(next(iter(o))); self.assert_block(self.run_case(o=o))
    def test_tampered_raw(self):
        o=dict(self.raw); k=next(iter(o)); o[k]=o[k][:-1]+b'!'; self.assert_block(self.run_case(o=o))
    def test_hash_mismatch(self):
        r=copy.deepcopy(self.report); r['requests'][0]['sha256']='0'*64; self.assert_block(self.run_case(r))
    def test_failed_request(self):
        r=copy.deepcopy(self.report); r['requests'][0]['state']='FAILED'; self.assert_block(self.run_case(r))
    def test_url_mismatch(self):
        r=copy.deepcopy(self.report); r['requests'][0]['url']='https://example.invalid/'; self.assert_block(self.run_case(r))
    def test_duplicate_request(self):
        r=copy.deepcopy(self.report); r['requests'].append(r['requests'][0]); self.assert_block(self.run_case(r))
    def test_wrong_day(self):
        r=copy.deepcopy(self.report); r['requested_day']='20261125'; self.assert_block(self.run_case(r))
    def test_extra_original(self):
        o=dict(self.raw,extra=b'x'); self.assert_block(self.run_case(o=o))
    def test_report_mismatch(self):
        r=copy.deepcopy(self.report); r['reconciliation']['groups']=[]; self.assert_block(self.run_case(r))
    def test_skipped(self):
        r=copy.deepcopy(self.report); r['skipped_ids']=['TEST']; self.assert_block(self.run_case(r))
    def test_invalid_id(self):
        r=copy.deepcopy(self.report); r['invalid_id_rows']=['TEST']; self.assert_block(self.run_case(r))
    def test_missing_request_and_raw(self):
        r=copy.deepcopy(self.report); o=dict(self.raw); q=r['requests'].pop(); o.pop(q['name']+'.raw')
        r['reconciliation']=reconcile([('V1_UPDATES' if q['name'].startswith('v1') else 'V2_HISTORY',o[q['name']+'.raw']) for q in r['requests']])
        self.assert_block(self.run_case(r,o))

if __name__=='__main__': unittest.main()
