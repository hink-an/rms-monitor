import copy
import json
import unittest
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from rms_v09_egov_cross_reference import reconcile

class CrossReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with zipfile.ZipFile(Path(__file__).with_name('rms_v09_egov_aggregation_fixtures.zip')) as z:
            cls.real=[('V1_UPDATES' if n.startswith('v1') else 'V2_HISTORY',z.read(n)) for n in z.namelist()]
        cls.history=next(raw for fmt,raw in cls.real if fmt=='V2_HISTORY' and b'503AC0000000060' in raw)
        cls.template=next(raw for fmt,raw in cls.real if fmt=='V1_UPDATES' and b'20261126' in raw)

    def pair(self, change=None, revision=0, all_revisions=False):
        d=json.loads(self.history); row=d['revisions'][revision]; info=d['law_info']
        root=ET.fromstring(self.template); app=root.find('ApplData'); node=copy.deepcopy(app[1])
        for child in list(app)[1:]: app.remove(child)
        compact=lambda s:s.replace('-','') if s else ''
        values=dict(LawNo=info['law_num'],LawId=info['law_id'],LawName=row['law_title'],PromulgationDate=compact(info['promulgation_date']),AmendNo=row['amendment_law_num'] or '',AmendName=row['amendment_law_title'] or '',AmendPromulgationDate=compact(row['amendment_promulgate_date']),EnforcementDate=compact(row['amendment_enforcement_date']),EnforcementComment=row['amendment_enforcement_comment'] or '',LawUrl='https://elaws.e-gov.go.jp/document?lawid='+row['law_revision_id'],EnforcementFlg='0' if row['current_revision_status']=='UnEnforced' else '1')
        for k,v in values.items(): node.find(k).text=v
        if change: change(node,d,row)
        app.append(node)
        if not all_revisions: d['revisions']=[row]
        return [('V1_UPDATES',ET.tostring(root,encoding='utf-8')),('V2_HISTORY',json.dumps(d,ensure_ascii=False).encode())]

    def runcheck(self, inputs):
        r=reconcile(inputs); self.assertEqual(r['status'],'HOLD'); self.assertIs(r['human_approval_required'],True)
        for f in ('comparison_allowed','notification_sent','rms_modified','legal_link_confirmed'): self.assertIs(r[f],False)
        for g in r['groups']:
            self.assertEqual(g['status'],'HOLD'); self.assertIsNone(g['confirmed_effective_date'])
            for e in g['records']: self.assertIsNone(e['record']['confirmed_effective_date'])
        return r

    def test_01_match(self):
        r=self.runcheck(self.pair()); self.assertEqual(r['groups'][0]['classification'],'CONSISTENT'); self.assertEqual(len(r['groups'][0]['reported_date_matches']),1)
    def test_02_real_nonoverlap(self):
        r=self.runcheck(self.real); self.assertEqual(len(r['groups']),17); self.assertEqual(sum(len(g['records']) for g in r['groups']),23); self.assertEqual({g['classification'] for g in r['groups']},{'V1_ONLY','V2_ONLY'})
    def test_03_id_conflict(self):
        def change(n,d,row): n.find('LawId').text='503AC0000000061'
        self.assertIn('IDENTITY_MAPPING_CONFLICT',self.runcheck(self.pair(change))['groups'][0]['issues'])
    def test_04_date_conflict(self):
        def change(n,d,row): n.find('AmendPromulgationDate').text='20260620'
        self.assertIn('CONFLICT_ORIGIN_PROMULGATION',self.runcheck(self.pair(change))['groups'][0]['issues'])
    def test_05_title_conflict(self):
        def change(n,d,row): n.find('AmendName').text='異なる法令名'
        self.assertEqual(self.runcheck(self.pair(change))['groups'][0]['classification'],'CONFLICT')
    def test_06_v1_only(self):
        r=self.runcheck(self.pair()[:1]); self.assertEqual(r['groups'][0]['classification'],'V1_ONLY'); self.assertIn('SOURCE_FORMAT_NOT_AVAILABLE',r['issues'])
    def test_07_v2_only(self):
        self.assertEqual(self.runcheck(self.pair()[1:])['groups'][0]['classification'],'V2_ONLY')
    def test_08_staged(self):
        r=self.runcheck(self.pair(all_revisions=True)); g=next(g for g in r['groups'] if len(g['records'])==4); self.assertEqual(g['classification'],'COMPLEMENTARY'); self.assertEqual(len({e['record']['reported_date'] for e in g['records']}),3)
    def test_09_pending(self):
        r=self.runcheck(self.pair()); self.assertTrue(all(e['record']['date_assessment']=='REQUIRES_INTERPRETATION' for e in r['groups'][0]['records']))
    def test_10_failure(self):
        r=self.runcheck([self.pair()[0],('V2_HISTORY',b'bad')]); self.assertIn('SOURCE_INCOMPLETE_OR_REJECTED',r['issues']); self.assertEqual(len(r['groups']),1)
    def test_11_provenance(self):
        r=self.runcheck(self.pair()); self.assertEqual(len({e['source_sha256'] for e in r['groups'][0]['records']}),2); self.assertTrue(all(e['record']['raw_record'] for e in r['groups'][0]['records']))
    def test_12_order(self):
        self.assertEqual(self.runcheck(self.real),self.runcheck(list(reversed(self.real))))
    def test_13_duplicate(self):
        r=self.runcheck(self.pair()*2); self.assertEqual(len(r['groups'][0]['records']),2); self.assertTrue(all(s['response_occurrences']==2 for s in r['sources']))
    def test_14_invalid(self):
        for i in (None,[],[('BAD',b'')],[('V1_UPDATES',None)]): self.assertTrue(self.runcheck(i)['issues'])
    def test_15_unmatched_date(self):
        def change(n,d,row): n.find('EnforcementDate').text='20281217'
        self.assertEqual(self.runcheck(self.pair(change))['groups'][0]['classification'],'UNRESOLVED')
    def test_16_same_revision_conflict(self):
        a=self.pair(); d=json.loads(a[1][1]); d['revisions'][0]['amendment_enforcement_date']='2028-12-17'; r=self.runcheck(a+[('V2_HISTORY',json.dumps(d).encode())]); self.assertIn('REVISION_FACT_CONFLICT',r['groups'][0]['issues'])

if __name__=='__main__': unittest.main()
