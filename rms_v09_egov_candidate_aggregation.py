"""Offline candidate grouping, not legal validation or notification.
Accept only the observed V1 update XML and V2 history JSON shapes.
All dates are source-reported, never automatically confirmed.
No network, filesystem, notification or RMS access.
"""
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from datetime import date

VERSION = 'rms_v09_egov_candidate_aggregation_v01'
MAX_BYTES = 8 * 1024 * 1024
ID = re.compile(r'[0-9A-Z]{15}', re.ASCII)
NUMBER = re.compile(r'(?:明治|大正|昭和|平成|令和)[元一二三四五六七八九十百千〇零0-9０-９]+年[^\s\x00-\x1f]+第[一二三四五六七八九十百千〇零0-9０-９]+号')


def _day(value, compact=False, optional=False):
    if optional and value in ('', None):
        return None
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{8}' if compact else r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        raise ValueError('INVALID_DATE')
    if compact:
        value = value[:4]+'-'+value[4:6]+'-'+value[6:]
    return date.fromisoformat(value).isoformat()


def _number(value):
    if not isinstance(value, str) or not NUMBER.fullmatch(value):
        raise ValueError('LAW_NUMBER_MISSING_OR_UNSUPPORTED')
    return value


def _id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError('LAW_ID_INVALID')
    return value


def _string(value):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError('TEXT_MISSING_OR_INVALID')
    return value


def _unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError('DUPLICATE_JSON_KEY')
        result[k] = v
    return result


def _constant(value):
    raise ValueError('INVALID_JSON_CONSTANT')


def _xml_fields(node):
    result = {}
    for child in node:
        if child.tag in result or len(child) or child.attrib:
            raise ValueError('UNSUPPORTED_XML_FIELDS')
        result[child.tag] = child.text or ''
    return result


def _v1(raw):
    # Explicit UTF-8 only, so encoded DTD/entity declarations cannot evade the guard.
    text = raw.decode('utf-8')
    if '\x00' in text or re.search(r'<!\s*(?:DOCTYPE|ENTITY)', text, re.I):
        raise ValueError('UNSAFE_XML')
    root = ET.fromstring(text)
    if root.tag != 'DataRoot' or [c.tag for c in root] != ['Result', 'ApplData']:
        raise ValueError('UNSUPPORTED_XML_ROOT')
    if _xml_fields(root[0]).get('Code') != '0':
        raise ValueError('API_ERROR')
    app = root[1]
    if not len(app) or app[0].tag != 'Date' or len(app[0]) or any(c.tag != 'LawNameListInfo' for c in app[1:]):
        raise ValueError('UNSUPPORTED_UPDATE_LIST')
    updated = _day(app[0].text, True)
    return [( _xml_fields(node), updated) for node in app[1:]]


def _row1(pair):
    row, updated = pair
    law = _number(row['LawNo']); lid = _id(row['LawId'])
    published = _day(row['PromulgationDate'], True)
    amendment_date = _day(row['AmendPromulgationDate'], True)
    amendment = row['AmendNo']; title = row['AmendName']
    if amendment:
        key = _number(amendment); name = _string(title); origin_id = None
        kind = 'AMENDMENT_REPORTED'
    else:
        if title or published != amendment_date or not row['LawUrl'].endswith('_000000000000000'):
            raise ValueError('AMENDMENT_IDENTITY_UNRESOLVED')
        key = law; name = _string(row['LawName']); origin_id = lid
        kind = 'BASE_LAW_REPORTED'
    state = row['EnforcementFlg']
    if state not in ('0', '1'):
        raise ValueError('UNKNOWN_ENFORCEMENT_FLAG')
    return dict(origin_number=key, origin_title=name, origin_id=origin_id,
                origin_promulgation=amendment_date, affected_number=law, affected_id=lid,
                affected_title=_string(row['LawName']), affected_promulgation=published,
                reported_date=_day(row['EnforcementDate'], True, True),
                comment=row['EnforcementComment'], reported_state=state,
                updated=updated, revision_id=None, kind=kind)


def _v2(raw):
    d = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique, parse_constant=_constant)
    if not isinstance(d, dict) or set(d) != {'law_info', 'revisions'} or not isinstance(d['law_info'], dict) or not isinstance(d['revisions'], list):
        raise ValueError('UNSUPPORTED_HISTORY')
    info = d['law_info']
    _id(info['law_id']); _number(info['law_num']); _day(info['promulgation_date'])
    return [(r, info) for r in d['revisions']]


def _row2(pair):
    row, info = pair
    law = _number(info['law_num']); lid = _id(info['law_id'])
    published = _day(info['promulgation_date'])
    amendment_date = _day(row['amendment_promulgate_date'])
    amendment = row['amendment_law_num']; title = row['amendment_law_title']
    if amendment:
        key = _number(amendment); name = _string(title); origin_id = _id(row['amendment_law_id'])
        kind = 'AMENDMENT_REPORTED'
    else:
        if row['amendment_type'] != '1' or row['mission'] != 'New' or title or row['amendment_law_id'] is not None or published != amendment_date:
            raise ValueError('AMENDMENT_IDENTITY_UNRESOLVED')
        key = law; name = _string(row['law_title']); origin_id = lid
        kind = 'BASE_LAW_REPORTED'
    state = row['current_revision_status']
    if state not in ('UnEnforced', 'CurrentEnforced', 'PreviousEnforced'):
        raise ValueError('UNKNOWN_REVISION_STATUS')
    revision = _string(row['law_revision_id'])
    if not revision.startswith(lid+'_'):
        raise ValueError('REVISION_ID_MISMATCH')
    comment = row['amendment_enforcement_comment']
    if comment is not None and not isinstance(comment, str):
        raise ValueError('INVALID_COMMENT')
    return dict(origin_number=key, origin_title=name, origin_id=origin_id,
                origin_promulgation=amendment_date, affected_number=law, affected_id=lid,
                affected_title=_string(row['law_title']), affected_promulgation=published,
                reported_date=_day(row['amendment_enforcement_date'], optional=True),
                scheduled_date=_day(row['amendment_scheduled_enforcement_date'], optional=True),
                comment=comment, reported_state=state, updated=_string(row['updated']),
                revision_id=revision, kind=kind)


def aggregate(raw, *, source_format):
    """Group a single response, not cross-source reconciliation. Retain raw rows."""
    result = dict(tool=VERSION, status='HOLD', human_approval_required=True,
                  comparison_allowed=False, notification_sent=False, rms_modified=False,
                  legal_link_confirmed=False, issues=[], groups=[], unresolved=[],
                  input_count=None, unique_count=None, duplicate_count=None, source_format=source_format,
                  source_sha256=None, response_state='REJECTED')
    if type(raw) is not bytes or not raw or len(raw)>MAX_BYTES:
        result['issues'].append('INPUT_MISSING_OR_INVALID'); return result
    result['source_sha256'] = hashlib.sha256(raw).hexdigest()
    try:
        if source_format == 'V1_UPDATES':
            pairs = _v1(raw); convert = _row1
        elif source_format == 'V2_HISTORY':
            pairs = _v2(raw); convert = _row2
        else:
            raise ValueError('UNSUPPORTED_FORMAT')
    except (ValueError, TypeError, KeyError, AttributeError, ET.ParseError, RecursionError):
        result['issues'].append('RESPONSE_INVALID_OR_API_ERROR'); return result
    result['input_count'] = len(pairs)
    result['response_state'] = 'EMPTY' if not pairs else 'PARSED'
    grouped = {}; seen = {}
    for pair in pairs:
        try:
            row = convert(pair)
            row['date_assessment'] = ('REQUIRES_INTERPRETATION' if row['comment'] else
                                      'REPORTED_ONLY' if row['reported_date'] else 'NOT_REPORTED')
            row['confirmed_effective_date'] = None
            row['raw_record'] = pair[0]
            fingerprint = json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False)
        except (ValueError, TypeError, KeyError, AttributeError):
            result['unresolved'].append({'raw_record': pair[0], 'reason':'ROW_INVALID_OR_IDENTITY_UNRESOLVED'})
            continue
        if fingerprint in seen:
            seen[fingerprint]['occurrences'] += 1
            continue
        row['occurrences'] = 1; seen[fingerprint] = row
        grouped.setdefault(row['origin_number'], []).append(row)
    result['unique_count'] = len(seen)
    result['duplicate_count'] = sum(r['occurrences']-1 for r in seen.values())
    for key, rows in sorted(grouped.items()):
        issues = []
        for field in ('origin_title','origin_promulgation','origin_id'):
            if len({r[field] for r in rows if r[field] is not None})>1:
                issues.append('CONFLICT_'+field.upper())
        revisions = {}
        for r in rows:
            if r['revision_id']:
                revisions.setdefault(r['revision_id'], []).append(r)
        if any(len(v)>1 for v in revisions.values()):
            issues.append('REVISION_CONFLICT')
        group = dict(origin_number=key, status='HOLD', issues=issues,
                     records=sorted(rows,key=lambda r:json.dumps(r,ensure_ascii=False,sort_keys=True)),
                     grouping_state='CONFLICT' if issues else 'CANDIDATE_ONLY')
        result['groups'].append(group)
    if result['unresolved'] or any(g['issues'] for g in result['groups']):
        result['issues'].append('UNRESOLVED_OR_CONFLICTING_RECORDS')
        result['response_state'] = 'PARTIAL_HOLD'
    result['unresolved'].sort(key=lambda r:json.dumps(r,ensure_ascii=False,sort_keys=True))
    return result
