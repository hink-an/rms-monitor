"""Bounded read-only V1 -> V2 diagnostic. All conclusions remain HOLD."""
import hashlib
import json
import re
import time
from pathlib import Path
import urllib.request
import urllib.error
from rms_v09_egov_api_live_probe import BASE, MAX_BYTES, NoRedirect
from rms_v09_egov_candidate_aggregation import _v1, _v2, aggregate
from rms_v09_egov_cross_reference import reconcile

DAY = '20261126'
MAX_IDS = 20
ID = re.compile(r'[0-9A-Z]{15}', re.ASCII)


def fetch(path, opener):
    req = urllib.request.Request(BASE + path, method='GET', headers={
        'User-Agent': 'RMS-v09-cross-diagnostic/1.0',
        'Accept': 'application/xml' if path.startswith('/api/1/') else 'application/json'})
    with opener.open(req, timeout=15) as response:
        if response.status != 200:
            raise ValueError('UNEXPECTED_HTTP_STATUS')
        data = response.read(MAX_BYTES + 1)
        if not data or len(data) > MAX_BYTES:
            raise ValueError('INVALID_RESPONSE_SIZE')
        return data


def run(out, get, pause=time.sleep):
    out = Path(out)
    out.mkdir(exist_ok=False)
    report = dict(status='HOLD', human_approval_required=True, comparison_allowed=False,
                  notification_sent=False, rms_modified=False, legal_link_confirmed=False,
                  requested_day=DAY, requests=[], issues=[], requested_ids=[],
                  skipped_ids=[], invalid_id_rows=[], reconciliation=None)
    responses = []

    def request(name, path):
        item = dict(name=name, url=BASE+path, state='FAILED')
        report['requests'].append(item)
        try:
            if len(report['requests']) > 1:
                pause(1)
            raw = get(path)
            if type(raw) is not bytes or not raw or len(raw)>MAX_BYTES:
                raise ValueError('INVALID_RESPONSE_SIZE')
            (out / (name+'.raw')).write_bytes(raw)
            item.update(sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw), state='RECEIVED')
            return raw, item
        except Exception as exc:
            item['error'] = str(exc)[:500]
            if isinstance(exc, urllib.error.HTTPError):
                item['http_status'] = exc.code
            report['issues'].append('REQUEST_FAILED:'+name)
            return None, item

    try:
        raw, entry = request('v1_updates_'+DAY, '/api/1/updatelawlists/'+DAY)
        if raw is not None:
            try:
                import xml.etree.ElementTree as ET
                pairs = _v1(raw)
                # Check date even when the response contains no records.
                if ET.fromstring(raw.decode('utf-8')).findtext('./ApplData/Date') != DAY:
                    raise ValueError('UPDATE_DAY_MISMATCH')
                entry['state']='VALIDATED'
                responses.append(('V1_UPDATES',raw))
                report['v1_input_count']=len(pairs)
                ids=set()
                for index,(row,_) in enumerate(pairs):
                    lid=row.get('LawId')
                    if not isinstance(lid,str) or not ID.fullmatch(lid):
                        report['invalid_id_rows'].append(index)
                    else:
                        ids.add(lid)
                ordered=sorted(ids)
                report['requested_ids']=ordered[:MAX_IDS]
                report['skipped_ids']=ordered[MAX_IDS:]
                if report['invalid_id_rows']:
                    report['issues'].append('INVALID_V1_IDS')
                if report['skipped_ids']:
                    report['issues'].append('REQUEST_CAP_REACHED')
            except Exception as exc:
                entry.update(state='REJECTED',error=str(exc)[:500])
                report['issues'].append('V1_RESPONSE_REJECTED')
            for lid in report['requested_ids']:
                history, item=request('v2_history_'+lid,'/api/2/law_revisions/'+lid)
                if history is None:
                    continue
                try:
                    _v2(history)
                    if json.loads(history)['law_info']['law_id'] != lid:
                        raise ValueError('RETURNED_LAW_ID_MISMATCH')
                    item['state']='VALIDATED'
                    responses.append(('V2_HISTORY',history))
                except Exception as exc:
                    item.update(state='REJECTED',error=str(exc)[:500])
                    report['issues'].append('V2_RESPONSE_REJECTED:'+lid)
        if responses:
            result=reconcile(responses)
            report['reconciliation']=result
            report['issues'].extend(result['issues'])
            report['classification_counts']={}
            for g in result['groups']:
                k=g['classification']
                report['classification_counts'][k]=report['classification_counts'].get(k,0)+1
            report['v1_record_coverage']=[dict(origin_number=g['origin_number'],
                affected_id=e['record']['affected_id'],reported_date=e['record']['reported_date'],
                classification=g['classification']) for g in result['groups'] for e in g['records']
                if e['source_format']=='V1_UPDATES']
    except Exception as exc:
        report['issues'].append('DIAGNOSTIC_ERROR:'+str(exc)[:500])
    finally:
        report['issues']=sorted(set(report['issues']))
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    return report


if __name__=='__main__':
    opener=urllib.request.build_opener(NoRedirect())
    report=run('egov-cross-live-output',lambda path:fetch(path,opener))
    print(json.dumps({k:v for k,v in report.items() if k!='reconciliation' and k!='v1_record_coverage'},ensure_ascii=False,indent=2))
