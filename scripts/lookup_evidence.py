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
                    'core_rate_deferred','core_quota_cooldown','core_query_in_progress','query_in_progress') for e in events)
    return dict(channels=list(sources.values()), slow_eligible=promising, transient_failure=transient)

def brief(summary):
    """Actionable normal log; retain raw channel evidence in network details.

    Empty/duplicate candidates, auth rejection and protected PDF hosts are
    different outcomes. A configured key is never proof of authentication.
    """
    names={'openalex':'OpenAlex','unpaywall':'Unpaywall','semantic_scholar':'Semantic Scholar',
           'core':'CORE','publisher':'出版商','publisher_metadata':'出版商页面',
           'elsevier_api':'Elsevier','pmc_cloud':'PMC'}
    buckets={}
    for row in summary.get('channels',[]):
        statuses=set(row.get('statuses',[])); codes=set(row.get('http',[]))
        if 'authentication_required' in statuses or 401 in codes:
            label='认证被拒，请核对登录或接口授权'
        elif 'rate_limited' in statuses or 429 in codes:
            label='触发限流，已延后该渠道请求'
        elif statuses & {'core_quota_cooldown','shared_host_cooldown','host_cooldown'}:
            label='渠道暂时冷却，其他渠道继续'
        elif statuses & {'browser_verification_required','challenge_host_skipped'}:
            label='下载站点要求浏览器验证，未绕过'
        elif 'access_denied' in statuses or 403 in codes:
            label='访问被拒，未据此判断密钥失效'
        elif statuses & {'invalid_metadata_or_identity','checksum_mismatch'} or row.get('validation') not in (None,'verified','probably_correct'):
            label='身份或文件核验未通过，已拒绝'
        elif statuses & {'timeout','server_error','network_or_format_error','tls_record_error','tls_certificate_error','tls_handshake_error'}:
            label='网络或服务异常，本次未取得全文'
        elif statuses & {'shared_host_busy','shared_host_probe_busy','core_rate_deferred','query_in_progress','core_query_in_progress'}:
            label='正在按额度排队或合并查询'
        elif row.get('validation') == 'probably_correct':
            label='文件仍需进一步核验，不能直接应助'
        elif row.get('validation') == 'verified':
            label='PDF 已通过获取阶段核验'
        elif row.get('candidates',0):
            label='提供全文地址（重复地址只处理一次）'
        elif 'candidates' in statuses:
            label='本次记录未提供全文地址'
        elif 'not_found' in statuses:
            label='未收录此文献'
        elif 'not_configured' in statuses:
            continue
        elif 'invalid_configuration' in statuses:
            label='配置格式不正确，请检查'
        else:
            continue
        name=names.get(row.get('source'),'其他渠道')
        group=buckets.setdefault(label,[])
        if name not in group: group.append(name)
    return '；'.join('、'.join(names)+'：'+label for label,names in buckets.items())[:520]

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
