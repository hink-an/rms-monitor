"""Offline cross-source candidate reconciliation. Never confirms legal facts.
Exact identifiers only; V1 dates do not identify a V2 revision by themselves.
Input: iterable of (source_format, raw_bytes) pairs, bounded to 32 responses.
"""
from collections import defaultdict
import json
from rms_v09_egov_candidate_aggregation import aggregate

VERSION = 'rms_v09_egov_cross_reference_v01'
FORMATS = ('V1_UPDATES', 'V2_HISTORY')


def _key(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def reconcile(responses):
    result = dict(tool=VERSION, status='HOLD', human_approval_required=True,
                  comparison_allowed=False, notification_sent=False, rms_modified=False,
                  legal_link_confirmed=False, issues=[], sources=[], groups=[], unresolved=[])
    if not isinstance(responses, (list, tuple)) or not 1 <= len(responses) <= 32:
        result['issues'].append('INVALID_RESPONSE_COLLECTION')
        return result
    grouped = defaultdict(list)
    seen = {}
    identities = defaultdict(set)
    numbers = defaultdict(set)
    revisions = defaultdict(list)
    for item in responses:
        if not isinstance(item, (tuple, list)) or len(item) != 2 or item[0] not in FORMATS:
            result['issues'].append('INVALID_SOURCE_ENTRY')
            continue
        fmt, raw = item
        a = aggregate(raw, source_format=fmt)
        digest = a['source_sha256']
        token = (fmt, digest)
        if digest is not None and token in seen:
            seen[token]['response_occurrences'] += 1
            continue
        source = {k:a[k] for k in ('source_format','source_sha256','response_state','input_count','unique_count','duplicate_count','issues')}
        source['response_occurrences'] = 1
        result['sources'].append(source)
        if digest is not None:
            seen[token] = source
        if a['response_state'] not in ('PARSED', 'EMPTY'):
            result['issues'].append('SOURCE_INCOMPLETE_OR_REJECTED')
        for u in a['unresolved']:
            result['unresolved'].append(dict(source_format=fmt,source_sha256=digest,**u))
        for g in a['groups']:
            for row in g['records']:
                entry = dict(source_format=fmt,source_sha256=digest,record=row,source_group_issues=g['issues'])
                grouped[g['origin_number']].append(entry)
                for number, lid in ((row['origin_number'],row['origin_id']), (row['affected_number'],row['affected_id'])):
                    if lid is not None:
                        identities[lid].add(number); numbers[number].add(lid)
                if row['revision_id']:
                    revisions[row['revision_id']].append(entry)
    if not all(any(s['source_format']==f and s['response_state'] in ('PARSED','EMPTY') for s in result['sources']) for f in FORMATS):
        result['issues'].append('SOURCE_FORMAT_NOT_AVAILABLE')
    for number, entries in sorted(grouped.items()):
        rows = [e['record'] for e in entries]
        issues = set(i for e in entries for i in e['source_group_issues'])
        for field in ('origin_title','origin_promulgation','origin_id','kind'):
            if len({r[field] for r in rows if r[field] is not None}) > 1:
                issues.add('CONFLICT_'+field.upper())
        for r in rows:
            for n, lid in ((r['origin_number'],r['origin_id']), (r['affected_number'],r['affected_id'])):
                if len(numbers[n]) > 1 or (lid is not None and len(identities[lid]) > 1):
                    issues.add('IDENTITY_MAPPING_CONFLICT')
            if r['revision_id']:
                # Compare the core reported facts, not snapshot timestamp or historical state.
                peers = revisions[r['revision_id']]
                facts = {tuple(p['record'].get(f) for f in ('origin_number','affected_id','reported_date','scheduled_date','comment','origin_promulgation')) for p in peers}
                if len(facts)>1:
                    issues.add('REVISION_FACT_CONFLICT')
        formats = {e['source_format'] for e in entries}
        matches = []
        unmatched = []
        v1 = [e for e in entries if e['source_format']=='V1_UPDATES']
        v2 = [e for e in entries if e['source_format']=='V2_HISTORY']
        for e in v1:
            r=e['record']
            peers=[p for p in v2 if p['record']['affected_id']==r['affected_id'] and r['reported_date'] is not None and p['record']['reported_date']==r['reported_date'] and (p['record']['comment'] or '')==(r['comment'] or '')]
            ids={p['record']['revision_id'] for p in peers}
            if len(ids)==1:
                matches.append(dict(source_sha256=e['source_sha256'],affected_id=r['affected_id'],reported_date=r['reported_date'],candidate_revision_id=next(iter(ids))))
            else:
                unmatched.append(dict(source_sha256=e['source_sha256'],affected_id=r['affected_id'],reported_date=r['reported_date'],reason='NO_UNAMBIGUOUS_REPORTED_DATE_MATCH'))
        matched_ids={m['candidate_revision_id'] for m in matches}
        if issues: classification='CONFLICT'
        elif len(formats)==1: classification='V1_ONLY' if v1 else 'V2_ONLY'
        elif not matches: classification='UNRESOLVED'
        elif unmatched or any(e['record']['revision_id'] not in matched_ids for e in v2): classification='COMPLEMENTARY'
        else: classification='CONSISTENT'
        result['groups'].append(dict(origin_number=number,status='HOLD',classification=classification,
              issues=sorted(issues),records=sorted(entries,key=_key),reported_date_matches=sorted(matches,key=_key),unmatched_v1=sorted(unmatched,key=_key),confirmed_effective_date=None))
    if any(g['issues'] for g in result['groups']): result['issues'].append('CROSS_SOURCE_CONFLICT')
    result['issues']=sorted(set(result['issues']))
    result['sources'].sort(key=_key); result['unresolved'].sort(key=_key)
    return result
