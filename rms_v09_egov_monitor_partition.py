"""Offline diagnostic prototype; no legal confirmation, notification or state writes.
Input is a saved live-probe report and its raw responses, not trusted live evidence.
"""
import hashlib
import re
import json
import xml.etree.ElementTree as ET
from collections import Counter
from rms_v09_egov_cross_reference import reconcile
from rms_v09_egov_candidate_aggregation import _v2, _row2, _v1, _id

VERSION = 'rms_v09_egov_monitor_partition_v03'


def identity(raw):
    return tuple(raw.get(k) for k in ('amendment_law_id', 'amendment_law_num', 'amendment_promulgate_date'))


def diagnose(report, originals):
    out = dict(tool=VERSION, status='HOLD', human_approval_required=True,
               comparison_allowed=False, notification_sent=False, rms_modified=False,
               legal_link_confirmed=False, tracking_closed=False, issues=[], groups=[],
               unresolved=[], sources=[], acquisition_issues=[], notification_history_available=False)
    try:
        requests = report['requests']
        if not isinstance(requests, list) or not 1 <= len(requests) <= 21:
            raise ValueError('INVALID_REQUEST_COLLECTION')
        seen = set(); responses = []; v2_pairs = []
        expected_ids = set(); requested_ids = set(); validated_ids = set(); valid_v1 = 0
        for req in requests:
            name = req['name']
            if not isinstance(name, str) or name in seen:
                raise ValueError('INVALID_OR_DUPLICATE_REQUEST_NAME')
            seen.add(name)
            v1 = re.fullmatch(r'v1_updates_([0-9]{8})', name)
            v2 = re.fullmatch(r'v2_history_([0-9A-Z]{15})', name)
            if not (v1 or v2):
                raise ValueError('INVALID_REQUEST_NAME')
            if v2: requested_ids.add(v2[1])
            expected = ('https://laws.e-gov.go.jp/api/1/updatelawlists/' + v1[1] if v1 else
                        'https://laws.e-gov.go.jp/api/2/law_revisions/' + v2[1])
            raw = originals.get(name + '.raw')
            if (req['url'] != expected or req['state'] != 'VALIDATED' or type(raw) is not bytes or
                not 0 < len(raw) <= 8*1024*1024 or len(raw) != req['bytes'] or
                hashlib.sha256(raw).hexdigest() != req['sha256']):
                out['acquisition_issues'].append(dict(name=name, reason='SOURCE_INVALID_OR_MISSING'))
                continue
            if v1 and v1[1] != report['requested_day']:
                raise ValueError('REQUEST_DAY_MISMATCH')
            if v1:
                pairs1 = _v1(raw)
                if any(day.replace('-', '') != v1[1] for _, day in pairs1):
                    raise ValueError('RESPONSE_DAY_MISMATCH')
                root = ET.fromstring(raw.decode('utf-8'))
                if root[1][0].text != v1[1]:
                    raise ValueError('RESPONSE_DAY_MISMATCH')
                valid_v1 += 1
                for row, _ in pairs1:
                    expected_ids.add(_id(row['LawId']))
            if v2:
                pairs = _v2(raw)
                if json.loads(raw)['law_info']['law_id'] != v2[1]:
                    raise ValueError('RESPONSE_ID_MISMATCH')
                if any(info['law_id'] != v2[1] for _, info in pairs):
                    raise ValueError('RESPONSE_ID_MISMATCH')
                if not pairs:
                    out['acquisition_issues'].append(dict(name=name, reason='V2_HISTORY_EMPTY', law_id=v2[1]))
                else:
                    validated_ids.add(v2[1])
                v2_pairs.extend((row, info, req['sha256']) for row, info in pairs)
            responses.append(('V1_UPDATES' if v1 else 'V2_HISTORY', raw))
            out['sources'].append(dict(name=name, sha256=req['sha256'], url=expected))
        if valid_v1 != 1:
            out['acquisition_issues'].append(dict(reason='V1_COUNT_INVALID', count=valid_v1))
        out['coverage'] = dict(expected_ids=sorted(expected_ids), requested_ids=sorted(requested_ids), validated_ids=sorted(validated_ids), missing_requests=sorted(expected_ids-requested_ids), missing_validated=sorted(expected_ids-validated_ids), unexpected_requests=sorted(requested_ids-expected_ids))
        for key in ('missing_requests', 'missing_validated', 'unexpected_requests'):
            if out['coverage'][key]:
                out['acquisition_issues'].append(dict(reason=key.upper(), ids=out['coverage'][key]))
        for key in ('skipped_ids', 'invalid_id_rows'):
            if report[key]:
                out['acquisition_issues'].append(dict(reason=key, detail=report[key]))
        if set(originals) - {n+'.raw' for n in seen}:
            out['acquisition_issues'].append(dict(reason='UNDECLARED_ORIGINALS'))
        rec = reconcile(responses)
        out['issues'] = rec['issues'][:]
        if rec != report['reconciliation']:
            out['acquisition_issues'].append(dict(reason='RECONCILIATION_MISMATCH'))
        out['acquisition_issues'].extend(dict(reason=s['response_state'], sha256=s['source_sha256']) for s in rec['sources'] if s['response_state']=='REJECTED')
        # No positive supplementation on an incomplete acquisition. Missing titles are
        # expected partial records, not by themselves a transport failure.
        for u in rec['unresolved']:
            item = dict(u, attributes=['REVIEW_REQUIRED'], status='HOLD', supplement='UNRESOLVED', evidence=[])
            raw = u['raw_record']
            if u['source_format']=='V2_HISTORY' and isinstance(raw, dict) and raw.get('amendment_law_title') in (None, ''):
                targets = [(r,i,h) for r,i,h in v2_pairs if h==u['source_sha256'] and r==raw]
                if len(targets)==1 and raw.get('amendment_law_num'):
                    _, info, _ = targets[0]
                    try:
                        _row2((dict(raw, amendment_law_title='DIAGNOSTIC_ONLY'), info))
                    except (ValueError, TypeError, KeyError, AttributeError):
                        item['supplement']='TARGET_INVALID'
                    else:
                        key = identity(raw)
                        peers = [(r,i,h) for r,i,h in v2_pairs if r.get('amendment_law_id')==key[0] or r.get('amendment_law_num')==key[1]]
                        titles = {r['amendment_law_title'] for r,i,h in peers if isinstance(r.get('amendment_law_title'),str) and r['amendment_law_title'].strip()}
                        # Also inspect parsed V1/V2 records for contradicting identity/title.
                        parsed = [e['record'] for g in rec['groups'] for e in g['records'] if e['record']['origin_number']==key[1] or e['record']['origin_id']==key[0]]
                        conflict = any(identity(r)!=key for r,i,h in peers) or any((r['origin_id'] not in (None,key[0]) or r['origin_number']!=key[1] or r['origin_promulgation']!=key[2]) for r in parsed)
                        titles.update(r['origin_title'] for r in parsed)
                        if conflict or len(titles)>1:
                            item['supplement']='CONFLICT'
                        elif out['acquisition_issues']:
                            item['supplement']='SOURCE_INVALID'
                        else:
                            for r,i,h in peers:
                                if identity(r)!=key: continue
                                try: valid = _row2((r,i))
                                except (ValueError, TypeError, KeyError, AttributeError): continue
                                item['evidence'].append(dict(source_sha256=h, raw_record=r, law_info=i, title=valid['origin_title']))
                            item['supplement']='SUPPLEMENT_CANDIDATE' if item['evidence'] else 'NO_EVIDENCE'
                            if item['evidence']: item['candidate_title']=item['evidence'][0]['title']
            out['unresolved'].append(item)
        for g in rec['groups']:
            attrs=set(); reasons=[]; v2rows=[e['record'] for e in g['records'] if e['source_format']=='V2_HISTORY']
            if any(e['source_format']=='V1_UPDATES' for e in g['records']): attrs.add('MONITOR_CANDIDATE')
            if g['classification']=='V2_ONLY':
                attrs.add('REVIEW_REQUIRED'); reasons.append('NOTIFICATION_HISTORY_UNKNOWN')
                if v2rows and all(r['reported_state']=='PreviousEnforced' for r in v2rows): attrs.add('HISTORICAL_REFERENCE')
            if g['classification'] in ('CONFLICT','UNRESOLVED','V1_ONLY') or g['issues']:
                attrs.add('REVIEW_REQUIRED')
            if any(r['reported_state']=='UnEnforced' or not r['reported_date'] or r['comment'] for r in v2rows) or any(e['source_format']=='V1_UPDATES' and (not e['record']['reported_date'] or e['record']['comment']) for e in g['records']):
                attrs.add('FOLLOW_UP_CANDIDATE')
            if any(r['reported_state']=='UnEnforced' for r in v2rows) and any(r['reported_state'] in ('PreviousEnforced','CurrentEnforced') for r in v2rows): reasons.append('MIXED_REVISION_STATES_NOT_PROOF_OF_PHASES')
            if any(isinstance(u['raw_record'],dict) and u['raw_record'].get('amendment_law_num')==g['origin_number'] for u in out['unresolved']): attrs.add('REVIEW_REQUIRED')
            out['groups'].append(dict(g, attributes=sorted(attrs), diagnostic_reasons=reasons, tracking_end='NOT_ESTABLISHED', notification_status='UNKNOWN'))
        out['attribute_counts']=dict(Counter(a for g in out['groups'] for a in g['attributes']))
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError, ET.ParseError) as exc:
        out['acquisition_issues'].append(dict(reason='INPUT_REJECTED', detail=str(exc)))
        out['groups']=[]; out['unresolved']=[]
    return out
