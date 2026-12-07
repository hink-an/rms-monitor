import copy, json, hashlib, unittest
from test_rms_v09_egov_monitor_partition import PartitionTests
from rms_v09_egov_cross_reference import reconcile

class AdditionalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        PartitionTests.setUpClass()
    def case(self, change, filename='v2_history_419M60000100129.raw'):
        r=copy.deepcopy(PartitionTests.report); o=dict(PartitionTests.raw)
        d=json.loads(o[filename]); change(d)
        o[filename]=json.dumps(d,ensure_ascii=False).encode()
        q=next(q for q in r['requests'] if q['name']+'.raw'==filename)
        q.update(bytes=len(o[filename]),sha256=hashlib.sha256(o[filename]).hexdigest())
        r['reconciliation']=reconcile([('V1_UPDATES' if q['name'].startswith('v1') else 'V2_HISTORY',o[q['name']+'.raw']) for q in r['requests']])
        return PartitionTests.run_case(self,r,o)
    def peer(self,d):
        return next(x for x in d['revisions'] if x.get('amendment_law_id')=='429M60000100069')
    def target(self,d):
        return next(x for x in d['unresolved'] if isinstance(x['raw_record'],dict) and x['raw_record'].get('amendment_law_id')=='429M60000100069' and not x['raw_record'].get('amendment_law_title'))
    def test_title_conflict(self):
        def change(d):
            p=copy.deepcopy(self.peer(d)); p['amendment_law_title']='CONFLICT_TEST'; d['revisions'].append(p)
        self.assertEqual(self.target(self.case(change))['supplement'],'CONFLICT')
    def test_id_conflict(self):
        self.assertEqual(self.target(self.case(lambda d:self.peer(d).update(amendment_law_id='429M60000199999')))['supplement'],'CONFLICT')
    def test_number_conflict(self):
        self.assertEqual(self.target(self.case(lambda d:self.peer(d).update(amendment_law_num='平成二十九年厚生労働省令第九十九号')))['supplement'],'CONFLICT')
    def test_date_conflict(self):
        self.assertEqual(self.target(self.case(lambda d:self.peer(d).update(amendment_promulgate_date='2017-07-01')))['supplement'],'CONFLICT')
    def test_missing_peer_title(self):
        self.assertEqual(self.target(self.case(lambda d:self.peer(d).update(amendment_law_title=None)))['supplement'],'NO_EVIDENCE')
    def test_invalid_peer_revision(self):
        self.assertEqual(self.target(self.case(lambda d:self.peer(d).update(law_revision_id='INVALID')))['supplement'],'NO_EVIDENCE')
    def test_wrong_response_id(self):
        PartitionTests.assert_block(self,self.case(lambda d:d['law_info'].update(law_id='429M60000199999')))
    def test_missing_enforcement_date(self):
        d=self.case(lambda d:self.peer(d).update(amendment_enforcement_date=None))
        g=next(g for g in d['groups'] if any(e['record']['origin_id']=='429M60000100069' for e in g['records']))
        self.assertIn('FOLLOW_UP_CANDIDATE',g['attributes'])
    def test_empty_v2_history(self):
        d=self.case(lambda d:d.update(revisions=[]))
        PartitionTests.assert_block(self,d)
    def test_nonobject_revision(self):
        d=self.case(lambda d:d['revisions'].append(None))
        PartitionTests.assert_block(self,d)
if __name__=='__main__': unittest.main()
