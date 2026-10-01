"""Chinese display-only copy. Never changes worker states, authority, or retry policy."""
import math
import re
import time


STATE_LABELS = {
    'booting':'引擎启动中', 'signed_out':'尚未登录', 'signing_in':'正在登录',
    'ready':'已就绪', 'running':'正在应助', 'recovering':'网络恢复中',
    'checking_uploads':'正在核实上传', 'stopping':'正在安全停止', 'stopped':'已停止',
    'completed':'本轮结束', 'needs_review':'需要核对', 'engine_exited':'后台已退出',
    'uploaded':'已上传', 'posting_uncertain':'上传待核实', 'submitted_unconfirmed':'提交待核实',
    'upload_destination_blocked':'上传地址待核对', 'upload_quarantined':'上传待核实',
    'superseded_unconfirmed':'他人已应助', 'rights_not_verified':'许可待核对',
    'file_license_not_confirmed':'文件许可未匹配', 'license_metadata_missing':'未找到许可信息',
    'license_conditional':'许可含附加条件', 'license_other_version':'许可版本不符',
    'license_terms_review':'出版商条款待核对', 'license_date_missing':'许可日期不完整',
    'license_not_effective':'许可尚未生效', 'license_metadata_invalid':'许可信息异常',
    'metadata_lookup_failed':'元数据查询失败', 'license_metadata_allowed':'元数据许可符合',
    'no_verified_pdf':'暂无合格 PDF', 'lookup_timeout':'检索超时', 'lookup_failed':'检索未完成',
    'skipped':'旧记录已跳过', 'skip_closed':'求助已关闭', 'skip_answered':'已有应助',
    'skip_inactive_unknown':'已非求助中', 'skip_supplement':'需要补充材料',
    'skip_version_request':'指定版本待核对', 'skip_note_review':'备注待核对',
    'skip_missing_info':'求助信息缺失', 'skip_own_request':'自己的求助',
    'skip_restricted':'禁止自动应助', 'skip_user_archived':'已归档',
    'run_deadline':'等待下轮', 'download_incomplete':'下载未完整',
    'detail_schema_review':'详情待核对', 'detail_page_deferred':'网站错页已隔离',
    'download_retry_exhausted':'下载重试已达上限', 'unsupported_resource':'非论文资源',
    'slow_lookup_pending':'等待慢速补查', 'request_no_longer_eligible':'求助状态已变化',
    'title_mismatch':'题名不一致', 'identity_or_size_needs_review':'文件需核验',
    'version_needs_review':'版本需核验', 'identity_mismatch':'论文身份不一致',
    'not_verified':'采纳尚未核实', 'accepted':'已采纳', 'pending':'等待审核',
    'not_accepted':'未采纳', 'rejected':'未通过', 'verified':'核验通过',
    'probably_correct':'仍需进一步核验', 'queued':'排队中', 'lookup':'检索中',
    'waiting':'等待全文', 'waiting_metadata':'等待元数据', 'metadata_only':'已入库，等待全文',
    'retrieving':'正在获取全文', 'importing':'正在导入', 'complete':'已完成',
    'closed':'求助已关闭', 'cancelled':'已停止', 'review':'需要核对',
    'free_miss':'准备求助', 'downloading':'正在下载', 'download':'下载全文',
    'download_complete':'下载完成', 'download_failed':'下载未完成',
    'rate_limited':'渠道限流，稍后重试', 'timeout':'请求超时',
    'browser_verification_required':'网站要求手动验证', 'authentication_required':'接口认证未通过',
}

REASON_LABELS = {
    'control_eof':'界面与后台的通信意外断开，已安全停止；请重新打开软件。',
    'control_read_failed':'后台通信读取失败，已记录错误码并安全停止。',
    'control_truncated':'后台收到不完整指令，已安全停止。',
    'ui_stop':'已按停止按钮结束本轮，可再次启动。',
    'ui_close':'正在按关闭请求退出。',
    'signal_SIGTERM':'系统终止了后台；请查看本机诊断日志。',
    'signal_SIGINT':'后台收到系统中断；请查看本机诊断日志。',
    'run_interrupted':'本轮被中断，未确认的上传不会自动重发。',
    'stop':'请求结束本轮。', 'shutdown':'请求安全退出。',
    'saved_login_expired':'保存的会话已过期，请重新登录。',
    'contact_email_required':'请先配置联系邮箱。',
    'login_or_verification_required':'登录未通过；如需验证码，请在网站手动完成。',
    'worker_busy':'任务正在处理，请到安全节点后再试。',
    'request_login_required':'请先登录科研通。',
    'request_budget_exceeded':'本篇预算不足，未追加付费。',
    'crossref_has_no_license_records':'未查到许可记录，不代表没有许可。',
    'no_explicit_vor_license':'许可未明确适用于正式发表版本。',
    'publisher_or_unrecognized_terms':'出版商条款尚未通过分享许可核验。',
    'unrecognized_cc_terms':'许可条款超出自动核验范围。',
    'effective_date_incomplete':'许可生效日期不完整。',
    'license_starts_in_future':'许可尚未到生效日期。',
    'license_records_invalid':'许可记录格式异常。',
    'metadata_identity_or_source':'元数据来源或论文标识未通过核验。',
    'license_url_invalid':'许可链接格式异常。',
    'pdf_missing_matching_license':'PDF 内未找到与元数据匹配的许可声明。',
    'effective_vor_license':'正式发表版本的许可已生效。',
    'cc_by_nc':'许可含非商业使用条件，需核对用途。',
    'cc_by_nd':'许可含禁止演绎条件，需核对用途。',
    'cc_by_nc_sa':'许可含非商业及相同方式共享条件，需核对用途。',
    'cc_by_nc_nd':'许可含非商业及禁止演绎条件，需核对用途。',
    'new':'新求助', 'old':'历史求助', 'saved':'保留任务',
    'fast_retry':'优先复核', 'slow_retry':'慢速补查', 'requested':'已停止本轮。',
    'duration_complete':'已达到本轮运行时长。', 'upload_cap_reached':'已达到本轮上传次数上限。',
    'login_required':'登录已失效，请重新登录。', 'credentials_required':'请填写账号和密码。',
    'login_credentials_rejected':'网站未接受账号密码，请在网页核实。',
    'login_verification_required':'网站要求验证，请在网页手动完成。',
    'login_rate_limited':'登录请求被限流，请稍后再试。',
    'login_account_restricted':'网站提示账号受限，请到网页核实。',
    'login_form_expired':'登录表单已过期，请重新登录。',
    'login_form_unrecognized':'登录表单无法识别，尚未提交密码。',
    'login_rejected_unknown':'网站未接受登录，具体原因尚未确认。',
    'login_not_confirmed':'登录回执未完成核实，请检查网页状态。',
    'unexpected_redirect':'网站跳转未通过校验，已停止跟随。',
    'site_wrong_detail_page':'网站返回错页，当前页面不可用于上传。',
    'site_timeout':'网站读取超时。', 'site_transport_error':'网站网络连接中断。',
    'network_unavailable_after_bounded_retries':'多次读取仍失败，请检查网络后重试。',
    'browser_verification_required':'网站要求手动验证，程序不会绕过。',
    'upload_checks_complete':'上传状态核对完成，没有重传文件。',
    'upload_checks_pending':'部分上传待核实，已保留记录，不会重复上传。',
    'previous_run_unconfirmed':'上轮上传结果尚未确认，保留记录供核对。',
    'upload_result_uncertain':'上传回执未确认，不会自动重传。',
    'upload_rejected_needs_review':'上传未获确认，请核对原求助。',
    'upload_host_not_approved':'上传地址未获准，未发送文件。',
    'invalid_doi':'请输入有效 DOI 或 doi.org 链接。',
    'invalid_download_directory':'保存目录不可用，请重新选择文件夹。',
    'request_form_changed':'求助表单无法核实，尚未发帖。',
    'request_metadata_failed':'论文身份无法核实，尚未发帖。',
    'request_insufficient_points':'积分不足，尚未发帖。',
    'request_minimum_reward_required':'网站要求提高悬赏，尚未发帖。',
    'request_post_uncertain':'发帖回执待核实，不会重复发帖。',
    'request_token_uncertain':'下载或扣分回执待核实，不会再次付费。',
    'request_closed_without_pdf':'原求助已关闭且缺少全文，不会自动重发。',
    'request_schema_changed':'求助页面无法确认，请核对原帖。',
    'request_download_schema_changed':'下载页面无法确认，尚未取得 PDF。',
    'request_status_unconfirmed':'原帖状态暂未确认，稍后继续核对。',
    'request_status_recheck':'正在重新核对原帖状态。',
    'request_transfer_failed':'文件传输未完成，可稍后重试。',
    'request_transfer_timeout':'文件传输超时，可稍后重试。',
    'request_file_size_mismatch':'文件大小不符，未标记下载成功。',
    'request_identity_mismatch':'原帖论文身份不符，未下载。',
    'request_multiple_files_review':'原帖有多个文件，请先核对。',
    'request_history_incomplete':'求助历史未核对完整，未发新帖。',
    'request_pending_acceptance':'网站要求先核实此前应助文件。',
    'request_acceptance_uncertain':'采纳回执待核实，不重复提交。',
    'request_acceptance_file_changed':'原帖文件与已导入附件无法对应，请手动核实。',
    'request_acceptance_review':'采纳条件未满足，请核实原帖；已导入附件保留。',
    'download_identity_failed':'文件身份或完整性未通过核验，没有导入。',
    'download_filesystem_error':'保存失败，请检查磁盘空间和目录权限。',
    'task_queue_failed':'任务队列暂不可读，稍后再试。',
    'task_not_found':'未找到该任务，请刷新列表。',
    'batch_doi_invalid':'请输入 1–30 个有效 DOI。',
    'zotero_connection_failed':'无法连接 Zotero，请启动 Zotero 并检查本地接口。',
    'zotero_api_required':'请在 Zotero 中启用本地 API。',
    'zotero_collection_required':'请先选择 Zotero 分类。',
    'zotero_collection_changed':'Zotero 分类已变化，请刷新后重选。',
    'zotero_attachment_conflict':'附件核验不符，没有导入。',
    'zotero_item_changed':'原 Zotero 条目已变化，请核对。',
    'zotero_import_pending':'导入结果待确认，文件已保留，不重复导入。',
    'zotero_duplicates_review':'发现同 DOI 的重复条目，请先核对。',
}

STAGE_LABELS = {
    'engine_started':'后台已启动', 'control_failure':'后台通信中断', 'stop_requested':'收到停止请求',
    'site_request':'请求网站', 'site_response':'网站响应', 'pdf_lookup':'检索全文',
    'pdf_result':'文件核验', 'item_finished':'处理结束', 'upload_acknowledged':'上传已确认',
    'candidate_started':'开始处理', 'site_access_rejected':'网站访问被拒',
    'site_redirect_blocked':'网站跳转被阻止', 'login_rejected':'登录未通过',
    'storage_upload':'上传文件', 'network_backoff':'等待网络恢复',
    'read_server_retry':'重试网站读取', 'read_context_retry':'重新读取网站页面',
    'read_timeout_retry':'读取超时重试', 'upload_destination_blocked':'上传地址校验未通过',
    'storage_response_uncertain':'上传回执待确认', 'upload_readback':'核对上传结果',
    'upload_readback_failed':'上传核对未完成', 'upload_quarantined':'保留待核实记录，继续其他论文',
    'worker_state':'运行状态', 'detail_parse_failed':'详情解析未通过',
    'detail_isolated':'隔离异常详情，继续其他论文', 'detail_health_confirmed':'账号正常，仅隔离异常详情',
    'detail_wrong_page':'网站返回错页', 'detail_page_retry':'安排错页重查',
    'detail_page_recovered':'求助页面已恢复', 'detail_deferred':'错页已隔离，继续其他论文',
    'detail_readback_deferred':'暂缓回读，保留上传记录', 'verified_pdf_reused':'复用已核验 PDF',
    'detail_fast_retry':'优先复核已取得全文的任务', 'reconcile_started':'开始核对上传',
    'reconcile_finished':'上传核对结束', 'account_confirmed':'账号已核实',
    'authenticated':'登录已核实', 'metadata_lookup':'查询论文资料', 'source_lookup':'检索全文来源',
    'lookup_cache_hit':'复用近期检索结果', 'download':'下载全文',
}
DETAIL_ONLY = {'site_request','site_response'}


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
                'error_type','errno','winerror')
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
