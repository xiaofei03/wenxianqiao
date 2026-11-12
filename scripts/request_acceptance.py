"""Exact-file acceptance, after managed-PDF verification. No automatic re-POST.

Contract: AbleSci detail-page handler inspected 2026-09-12, /assist/file-handle
with _csrf, assist_file_id, note, type=accept. No ignore_alert or reject actions.
"""
import re
import assist_bot as bot
import personal_download as pd


def file_control(html, file_id):
    root = bot.Page(html).root
    rows = [n for n in root.all('li') if any(
        x.attrs.get('value') == file_id for x in n.all('input', 'assist-file-id'))]
    if len(rows) != 1:
        raise pd.DownloadError('request_acceptance_file_changed')
    row = rows[0]
    badges = [x.text().strip() for x in row.all('span', 'assistfile-badge')]
    buttons = [x for x in row.all('button', 'btn-handle-file')
               if x.attrs.get('data-type') == 'accept' and 'disabled' not in x.attrs]
    return badges == ['已采纳'], len(buttons) == 1 and badges == ['待审核']


def confirm(requests, task, file_id, digest):
    if not re.fullmatch(r'[A-Za-z0-9]{4,20}', file_id):
        raise pd.DownloadError('request_acceptance_file_changed')
    job = requests.load(task['doi'])
    if job.get('request_id') != task['request_id'] or file_id not in job.get('files', {}):
        raise pd.DownloadError('request_identity_mismatch')
    if job['files'][file_id].get('token_uncertain'):
        raise pd.DownloadError('request_token_uncertain')
    if task.get('mode')=='local' and job['files'][file_id].get('sha256')!=digest:
        raise pd.DownloadError('request_acceptance_file_changed')
    old = job.get('acceptance', {})
    if old and (old.get('file_id') != file_id or old.get('sha256') != digest):
        raise pd.DownloadError('request_acceptance_file_changed')
    html, item = requests.detail(task['request_id'], task['metadata'])
    accepted, can_accept = file_control(html, file_id)
    receipt = dict(file_id=file_id, sha256=digest, state='confirmed')
    if accepted and item.get('badge_text') == '已完结':
        job['acceptance'] = receipt
        requests.save(job)
        return 'confirmed'
    # A request may have committed even if POST reply or following GET was lost.
    if old.get('state') in ('confirming', 'confirmed'):
        raise pd.DownloadError('request_acceptance_uncertain')
    if old.get('state') == 'review':
        raise pd.DownloadError('request_acceptance_review')
    if not can_accept or item.get('badge_text') != '待确认':
        raise pd.DownloadError('request_acceptance_review')
    root = bot.Page(html).root
    tokens = [n.attrs.get('content') for n in root.all('meta') if n.attrs.get('name') == 'csrf-token']
    if len(tokens) != 1 or not tokens[0]:
        raise pd.DownloadError('request_schema_changed')
    requests.check_stop()
    job['acceptance'] = dict(receipt, state='confirming')
    requests.save(job)  # commit BEFORE POST; never store CSRF or response bodies
    try:
        response = requests.site.call('/assist/file-handle', {
            '_csrf': tokens[0], 'assist_file_id': file_id, 'type': 'accept', 'note': ''})
    except Exception:
        raise pd.DownloadError('request_acceptance_uncertain') from None
    if response.get('code') != 0:
        job['acceptance']['state'] = 'review'
        requests.save(job)
        raise pd.DownloadError('request_acceptance_review')
    html, item = requests.detail(task['request_id'], task['metadata'])
    accepted, _ = file_control(html, file_id)
    if not accepted or item.get('badge_text') != '已完结':
        raise pd.DownloadError('request_acceptance_uncertain')
    job['acceptance'] = receipt
    requests.save(job)
    return 'confirmed'
