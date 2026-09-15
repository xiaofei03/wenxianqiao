"""Small allowlisted diagnostics; never persist URLs, headers or response bodies."""
import json
import os
import threading
from pathlib import Path

def summarize(events):
    sources = {}
    for e in events:
        name = str(e.get('source', 'unknown'))[:40]
        if name not in sources and len(sources) >= 10:
            continue
        row = sources.setdefault(name, dict(source=name, candidates=0, statuses=[], http=[]))
        if e.get('status') == 'candidates':
            row['candidates'] += int(e.get('count', 0))
        status = str(e.get('status', 'unknown'))[:60]
        if status not in row['statuses'] and len(row['statuses']) < 8:
            row['statuses'].append(status)
        code = e.get('http_status')
        if isinstance(code, int) and code not in row['http'] and len(row['http']) < 5:
            row['http'].append(code)
        if e.get('status') == 'validation':
            row['validation'] = str(e.get('reason') or e.get('result'))[:80]
        if name == 'core':
            if e.get('reason_code') in ('invalid_json','invalid_schema','identity_mismatch'):
                row['reason_code'] = e['reason_code']
            for key in ('returned_records','matched_records','original_candidates','api_fallbacks',
                        'invalid_record','disabled_record','doi_missing','doi_mismatch','title_missing','title_mismatch'):
                value = e.get(key)
                if type(value) is int and value >= 0:
                    row.setdefault('record_counts',{})[key] = min(value,100000)
        if isinstance(e.get('seconds'), (int,float)):
            row['seconds'] = round(row.get('seconds',0)+max(0,e['seconds']),3)
    promising = any(e.get('status') == 'parts_checkpoint' and e.get('completed', 0)>0 for e in events)
    promising |= any(e.get('status') == 'timeout' and e.get('phase') == 'pdf' for e in events)
    transient = any(e.get('status') in ('rate_limited','server_error','timeout','host_cooldown',
                    'shared_host_cooldown','shared_host_busy','shared_host_probe_busy','network_or_format_error',
                    'core_rate_deferred','core_quota_cooldown','core_query_in_progress') for e in events)
    return dict(channels=list(sources.values()), slow_eligible=promising, transient_failure=transient)

def describe(summary):
    labels={'core_rate_deferred':'CORE频率控制，稍后重查','core_quota_cooldown':'CORE配额冷却',
            'core_query_in_progress':'复用中的CORE查询尚未返回',
            'shared_host_probe_busy':'渠道恢复探测中'}
    return '; '.join('%s: 候选%s %s%s%s' % (r['source'],r['candidates'],
        ','.join(labels.get(s,s) for s in r['statuses']), ' HTTP '+','.join(map(str,r['http'])) if r['http'] else '',
        (' 核验:'+r['validation'] if r.get('validation') else '')+
        (' 原因:'+r['reason_code'] if r.get('reason_code') else ''))
        for r in summary.get('channels', []))[:1200]

class EvidenceEvents(list):
    def __init__(self, root):
        super().__init__()
        self.path = Path(root)/'lookup-summary.json'
        self.lock = threading.Lock()
        self.sealed = False
    def seal(self):
        with self.lock:
            self.sealed = True
    def append(self, value):
        with self.lock:
            if self.sealed:
                return
            super().append(value)
            try:
                tmp = self.path.with_suffix('.tmp')
                tmp.write_text(json.dumps(summarize(self)), encoding='utf-8')
                os.replace(tmp, self.path)
            except OSError:
                pass
    def extend(self, values):
        for value in values:
            self.append(value)
