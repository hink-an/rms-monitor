import copy
import json
import unittest
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from rms_v09_egov_candidate_aggregation import aggregate

FIXTURE = Path(__file__).with_name('rms_v09_egov_aggregation_fixtures.zip')

class AggregationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with zipfile.ZipFile(FIXTURE) as z:
            cls.raw = z.read('v1_updates_20261126.raw')
            cls.history = z.read('v2_history_503AC0000000060.raw')
            cls.old = z.read('v1_updates_20220119.raw')
            cls.decree = z.read('v2_history_504CO0000000025.raw')

    def review(self, raw=None, fmt='V1_UPDATES'):
        r = aggregate(self.raw if raw is None else raw, source_format=fmt)
        self.assertEqual(r['status'], 'HOLD')
        self.assertIs(r['human_approval_required'], True)
        for flag in ('comparison_allowed','notification_sent','rms_modified','legal_link_confirmed'):
            self.assertIs(r[flag], False)
        for g in r['groups']:
            self.assertEqual(g['status'],'HOLD')
            for row in g['records']:
                self.assertIsNone(row['confirmed_effective_date'])
        return r

    def changed(self, fn):
        root = ET.fromstring(self.raw)
        fn(root.find('ApplData'))
        return ET.tostring(root,encoding='utf-8')

    def test_01_real_v1(self):
        r = self.review()
        self.assertEqual((r['input_count'],len(r['groups']),r['unique_count']), (12,9,12))
        self.assertFalse(r['issues'])
        self.assertFalse(r['unresolved'])

    def test_02_affected_retained(self):
        r = self.review()
        self.assertEqual(sorted(len(g['records']) for g in r['groups']),[1]*7+[2,3])
        for g in r['groups']:
            self.assertEqual(len({x['affected_id'] for x in g['records']}),len(g['records']))

    def test_03_exact_duplicate(self):
        r = self.review(self.changed(lambda a:a.append(copy.deepcopy(a[1]))))
        self.assertEqual((r['input_count'],r['unique_count'],r['duplicate_count'],len(r['groups'])),(13,12,1,9))
        self.assertEqual(sum(x['occurrences'] for g in r['groups'] for x in g['records']),13)

    def test_04_different_origin(self):
        r = self.review()
        groups = [g for g in r['groups'] if any(x['affected_id']=='419M60000100129' for x in g['records'])]
        self.assertEqual(len(groups),2)

    def test_05_missing_number(self):
        for f in (lambda a:a[2].remove(a[2].find('AmendNo')),lambda a:setattr(a[2].find('AmendNo'),'text','')):
            r = self.review(self.changed(f))
            self.assertEqual(len(r['unresolved']),1)
            self.assertEqual(r['response_state'],'PARTIAL_HOLD')

    def test_06_date_conflict(self):
        r = self.review(self.changed(lambda a:setattr(a[2].find('AmendPromulgationDate'),'text','20261029')))
        self.assertTrue(any('CONFLICT_ORIGIN_PROMULGATION' in g['issues'] for g in r['groups']))
        self.assertEqual(r['response_state'],'PARTIAL_HOLD')

    def test_07_multiple_dates(self):
        r = self.review(self.history,'V2_HISTORY')
        g = next(g for g in r['groups'] if g['origin_number']=='令和八年法律第四十三号')
        self.assertEqual({x['reported_date'] for x in g['records']},{'2026-06-19','2026-09-16','2028-12-18'})
        self.assertEqual(len(g['records']),3)

    def test_08_pending_date(self):
        r = self.review(self.history,'V2_HISTORY')
        row = next(x for g in r['groups'] for x in g['records'] if x['reported_date']=='2028-12-18')
        self.assertEqual(row['date_assessment'],'REQUIRES_INTERPRETATION')
        self.assertIn('政令で定める日',row['comment'])
        self.assertEqual(row['reported_state'],'UnEnforced')

    def test_09_invalid_inputs(self):
        for raw,fmt in [(b'<bad','V1_UPDATES'),(b'<!DOCTYPE a><a/>','V1_UPDATES'),(b'{bad','V2_HISTORY'),(b'{"law_info":{},"law_info":{},"revisions":[]}','V2_HISTORY'),(b'<html/>','V1_UPDATES'),(b'{"error":1}','V2_HISTORY')]:
            self.assertEqual(self.review(raw,fmt)['response_state'],'REJECTED')

    def test_10_empty_vs_failure(self):
        empty = self.changed(lambda a:[a.remove(x) for x in list(a)[1:]])
        self.assertEqual(self.review(empty)['response_state'],'EMPTY')
        self.assertEqual(self.review(b'')['response_state'],'REJECTED')
        self.assertEqual(self.review(self.raw.replace(b'<Code>0</Code>',b'<Code>1</Code>'))['response_state'],'REJECTED')

    def test_11_input_order(self):
        def reverse(a):
            nodes=list(a)[1:]
            for x in nodes:a.remove(x)
            a.extend(reversed(nodes))
        a=self.review(); b=self.review(self.changed(reverse))
        self.assertEqual(a['groups'],b['groups'])
        self.assertNotEqual(a['source_sha256'],b['source_sha256'])

    def test_12_other_real_responses(self):
        for raw,fmt,n,g in [(self.old,'V1_UPDATES',2,2),(self.history,'V2_HISTORY',6,3),(self.decree,'V2_HISTORY',3,3)]:
            r=self.review(raw,fmt)
            self.assertEqual((r['input_count'],len(r['groups'])),(n,g))
            self.assertFalse(r['issues'])

    def test_13_invalid_date_and_state(self):
        for field,value in [('EnforcementDate','20260230'),('EnforcementFlg','2')]:
            r=self.review(self.changed(lambda a:setattr(a[1].find(field),'text',value)))
            self.assertEqual(len(r['unresolved']),1)

    def test_14_revision_conflict(self):
        d=json.loads(self.history); row=copy.deepcopy(d['revisions'][0]); row['amendment_enforcement_date']='2028-12-17'; d['revisions'].append(row)
        r=self.review(json.dumps(d).encode(),'V2_HISTORY')
        self.assertTrue(any('REVISION_CONFLICT' in g['issues'] for g in r['groups']))

    def test_15_base_law_not_missing_amendment(self):
        r=self.review()
        self.assertEqual(sum(x['kind']=='BASE_LAW_REPORTED' for g in r['groups'] for x in g['records']),2)
        r=self.review(self.changed(lambda a:setattr(a[1].find('LawUrl'),'text','https://example.invalid')))
        self.assertEqual(len(r['unresolved']),1)

if __name__=='__main__': unittest.main()
