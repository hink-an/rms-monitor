import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET
import rms_v09_egov_cross_live_probe as p

with zipfile.ZipFile(Path(__file__).with_name('rms_v09_egov_aggregation_fixtures.zip')) as z:
    V1=z.read('v1_updates_20261126.raw')
    V2=z.read('v2_history_503AC0000000060.raw')

class ProbeTests(unittest.TestCase):
    def execute(self,v1=V1,history=None):
        calls=[]; pauses=[]
        def get(path):
            calls.append(path)
            if len(calls)==1:
                if isinstance(v1,Exception): raise v1
                return v1
            if history is None: raise OSError('simulated failure')
            return history
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/'result'
            r=p.run(out,get,pauses.append)
            self.assertEqual(r,json.loads((out/'report.json').read_text()))
            self.assertEqual(r['status'],'HOLD')
            self.assertTrue(r['human_approval_required'])
            for key in ('comparison_allowed','notification_sent','rms_modified','legal_link_confirmed'):
                self.assertIs(r[key],False)
            self.assertEqual(pauses,[1]*(len(calls)-1))
            return r,calls
    def test_real_v1_unique_ids(self):
        r,c=self.execute()
        self.assertEqual(r['v1_input_count'],12)
        self.assertEqual(len(r['requested_ids']),10)
        self.assertEqual(len(c),11)
        self.assertEqual(len(set(c)),11)
    def test_failed_v1(self):
        r,c=self.execute(OSError('offline'))
        self.assertEqual(len(c),1)
        self.assertIsNone(r['reconciliation'])
    def test_wrong_day(self):
        r,c=self.execute(V1.replace(b'20261126',b'20261125'))
        self.assertEqual(len(c),1)
        self.assertIn('V1_RESPONSE_REJECTED',r['issues'])
    def test_wrong_law_id(self):
        r,c=self.execute(history=V2)
        self.assertTrue(all(i['state']=='REJECTED' for i in r['requests'][1:]))
        self.assertEqual(len(r['reconciliation']['sources']),1)
    def test_valid_history_for_requested_id(self):
        root=ET.fromstring(V1); app=root.find('ApplData'); row=app[1]
        for child in list(app)[2:]: app.remove(child)
        row.find('LawId').text='503AC0000000060'
        r,c=self.execute(ET.tostring(root,encoding='utf-8'),V2)
        self.assertEqual(r['requests'][1]['state'],'VALIDATED')
        self.assertEqual(len(r['reconciliation']['sources']),2)
    def test_cap(self):
        with patch.object(p,'MAX_IDS',2):
            r,c=self.execute()
        self.assertEqual(len(c),3)
        self.assertEqual(len(r['skipped_ids']),8)
        self.assertIn('REQUEST_CAP_REACHED',r['issues'])
    def test_bad_xml(self):
        r,c=self.execute(b'<!DOCTYPE a><a/>')
        self.assertEqual(len(c),1)
        self.assertIn('V1_RESPONSE_REJECTED',r['issues'])
    def test_invalid_id(self):
        root=ET.fromstring(V1); root.find('./ApplData/LawNameListInfo/LawId').text='../outside'
        r,c=self.execute(ET.tostring(root,encoding='utf-8'))
        self.assertIn('INVALID_V1_IDS',r['issues'])
        self.assertTrue(all('..' not in x for x in c))
    def test_empty(self):
        root=ET.fromstring(V1); app=root.find('ApplData')
        for child in list(app)[1:]: app.remove(child)
        r,c=self.execute(ET.tostring(root,encoding='utf-8'))
        self.assertEqual(len(c),1)
        self.assertEqual(r['v1_input_count'],0)
        self.assertEqual(r['requests'][0]['state'],'VALIDATED')

if __name__=='__main__': unittest.main()
