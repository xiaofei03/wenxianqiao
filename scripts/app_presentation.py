"""Chinese display-only copy. Never changes worker states, authority, or retry policy."""
import math
import re
import time


from product_contract import STATE_LABELS, REASON_LABELS, STAGE_LABELS
DETAIL_ONLY = {'site_request','site_response'}


def library_task_label(task):
    """Specific progress is not the broad filter category (e.g. complete)."""
    if task.get('check_status') in ('queued','checking'):
        return '等待核对' if task['check_status']=='queued' else '正在核对'
    if task.get('pending_action') == 'zotero_service_unavailable':
        return '等待 Zotero 连接'
    if task.get('check_status')=='waiting' and task.get('pending_action'):
        return '等待自动核对'
    if task.get('delivery_missing'):
        return '全文需恢复'
    if task.get('pending_action') == 'checking':
        return '正在核对'
    if task.get('state') == 'complete' and task.get('pending_action'):
        return '需你处理'
    if task.get('state') == 'complete':
        delivery = '已保存' if task.get('mode') == 'local' else '已导入'
        if task.get('acceptance_reason') == 'request_acceptance_stopped':
            return delivery+'，已停止采纳'
        if task.get('acceptance') == 'review':
            return delivery+'，采纳需处理'
        if task.get('category') == 'acceptance' or task.get('acceptance') == 'pending':
            return delivery+'，待采纳'
        return '已完成'
    if task.get('site_status') == 'answered' and task.get('state') in ('waiting','awaiting_pdf'):
        return '已有应助，等待下载链接'
    if (task.get('state') == 'review' and task.get('reason') == 'no_verified_pdf'
            and task.get('requires_user_action') is False and not task.get('pending_action')):
        return '暂无已核验全文'
    return state_label(task.get('state') or task.get('category'))


def clean(value, limit=1200):
    text = ('' if value is None else str(value)).replace('\r',' ').replace('\n',' ')[:limit]
    return re.sub(r'https?://\S+', '[地址已隐藏]', text)


def state_label(value):
    text = str(value or '')
    return STATE_LABELS.get(text, text if re.search(r'[\u4e00-\u9fff]',text) else '待核对') if text else ''


def reason_label(value):
    text = clean(value)
    if not text:
        return ''
    if text in REASON_LABELS:
        return REASON_LABELS[text]
    if text in STATE_LABELS:
        return STATE_LABELS[text]
    for prefix,label in (
        ('detail_schema_changed:','求助详情字段无法确认，请查看技术明细。'),
        ('request_form_changed:','求助表单字段无法核实，尚未发帖。'),
        ('upload_destination_','上传地址未通过校验，未发送文件。'),
        ('site_http_','网站返回异常响应，请查看技术明细。')):
        if text.startswith(prefix):
            return label
    if re.search(r'[\u4e00-\u9fff]',text):
        return re.sub(r'\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b',
                      lambda m: STATE_LABELS.get(m[0],REASON_LABELS.get(m[0],'技术代码见明细')),text)
    return '处理结果需核对，请查看技术明细。'


def timestamp(facts):
    value = facts.get('at')
    if type(value) in (int,float) and math.isfinite(value):
        try:
            return time.strftime('%H:%M:%S',time.localtime(value))+' · '
        except (ValueError,OverflowError,OSError):
            pass
    return ''


def format_log(facts, detail=False):
    stage = str(facts.get('stage', ''))
    if detail:
        # Same safe protocol fields only; never dump a whole incoming object.
        keys = ('stage','request_id','doi','result','status','summary','reason','source','phase',
                'route','method','host','seconds','delay_seconds','http_status','response_code',
                'error_type','failure','errno','winerror')
        return timestamp(facts)+' · '.join(f'{k}={clean(facts[k])}' for k in keys if facts.get(k) is not None)
    if stage in DETAIL_ONLY:
        return None
    parts = [STAGE_LABELS.get(stage,'处理进度')]
    if facts.get('request_id'):
        parts.append(clean(facts['request_id'],80))
    for key in ('result','status'):
        if facts.get(key):
            value = state_label(facts[key])
            if value not in parts:
                parts.append(value)
    summary = facts.get('summary')
    if summary:
        parts.append(reason_label(summary))
    elif facts.get('reason'):
        parts.append(reason_label(facts['reason']))
    for key,title in (('seconds','耗时'),('delay_seconds','等待')):
        value = facts.get(key)
        if type(value) in (int,float) and math.isfinite(value) and value >= 0 and not (summary and key=='seconds'):
            parts.append(f'{title} {value:.1f} 秒')
    return timestamp(facts)+' · '.join(dict.fromkeys(parts))
