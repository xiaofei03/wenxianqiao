import AppKit
import SwiftUI
import Combine

func workspaceLabel(_ key:String,_ fallback:String)->String {
    (ProductContract.data["labels"] as? [String:String])?[key] ?? fallback
}

enum AppVersion {
    static func makeLabel(_ info:[String:Any]) -> String {
        guard let version=info["CFBundleShortVersionString"] as? String, !version.isEmpty else { return "开发版本" }
        if let build=info["CFBundleVersion"] as? String, !build.isEmpty { return "v\(version) · 构建 \(build)" }
        return "v\(version)"
    }
    static let label="v\(ProductContract.release["product_version"]!) · 引擎 \(ProductContract.release["engine_version"]!)"
}

enum VaultIO {
    // Keep file restoration off AppKit's main thread.
    static let queue=DispatchQueue(label:"org.ablescihelper.vault",qos:.userInitiated)
    static func load(_ reader:@escaping ()->Data?,completion:@escaping (Data?)->Void) {
        queue.async {
            let data=reader()
            DispatchQueue.main.async { completion(data) }
        }
    }
}

enum Theme {
    // Shared warm palette. Semantic colors resolve from the effective appearance.
    static func oklch(_ l: Double, _ c: Double, _ h: Double) -> Color {
        let a = c * cos(h * .pi / 180), b = c * sin(h * .pi / 180)
        let x = pow(l + 0.3963377774*a + 0.2158037573*b, 3)
        let y = pow(l - 0.1055613458*a - 0.0638541728*b, 3)
        let z = pow(l - 0.0894841775*a - 1.291485548*b, 3)
        func gamma(_ v: Double) -> Double { v <= 0.0031308 ? 12.92*v : 1.055*pow(v, 1/2.4)-0.055 }
        return Color(.sRGB, red: gamma(4.0767416621*x-3.3077115913*y+0.2309699292*z),
                     green: gamma(-1.2684380046*x+2.6097574011*y-0.3413193965*z),
                     blue: gamma(-0.0041960863*x-0.7034186147*y+1.707614701*z))
    }
    static let accent = ProductContract.color("accent")
    // Warm fill and interactive text are distinct roles: orange is never text on a pale control.
    static let accentInk = ProductContract.color("accent_ink")
    static let actionInk = ProductContract.color("active_ink")
    static let accentHover = ProductContract.color("accent_hover")
    static let accentPressed = ProductContract.color("accent_pressed")
    static let disabledInk = ProductContract.color("disabled_ink")
    static let disabledSurface = ProductContract.color("disabled_surface")
    static let divider = ProductContract.color("divider")
    static let subtle = ProductContract.color("subtle")
    static let canvas = ProductContract.color("canvas")
    static let sidebar = ProductContract.color("side")
    static let sideInk = ProductContract.color("side_ink")
    static let sideMuted = ProductContract.color("side_muted")
    static let sideSelection = ProductContract.color("side_selection")
    static let sideSelectedInk = ProductContract.color("side_selected_ink")
    static let muted = Color.primary.opacity(0.72)
    static let warning = Color(nsColor:.systemOrange)
}

struct WarmPrimaryButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var isEnabled
    @State private var hovering = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .fontWeight(.semibold)
            .foregroundStyle(isEnabled ? Theme.accentInk : Theme.disabledInk)
            .padding(.horizontal,14)
            .frame(minHeight:30)
            .background(RoundedRectangle(cornerRadius:6).fill(
                isEnabled ? (configuration.isPressed ? Theme.accentPressed : hovering ? Theme.accentHover : Theme.accent)
                          : Theme.disabledSurface))
            .overlay(RoundedRectangle(cornerRadius:6).stroke(isEnabled ? Theme.accent : Theme.divider,lineWidth:1))
            .contentShape(RoundedRectangle(cornerRadius:6))
            .onHover { hovering = $0 }
    }
}

struct WarmSegmentButtonStyle: ButtonStyle {
    let selected: Bool
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .fontWeight(selected ? .semibold : .regular)
            .foregroundStyle(isEnabled ? (selected ? Theme.accentInk : Theme.actionInk) : Theme.disabledInk)
            .padding(.horizontal,12)
            .frame(maxWidth:.infinity,minHeight:30)
            .background(RoundedRectangle(cornerRadius:6).fill(
                isEnabled ? (selected ? Theme.accent : Theme.subtle) : Theme.disabledSurface))
            .overlay(RoundedRectangle(cornerRadius:6).stroke(Theme.divider,lineWidth:1))
            .contentShape(RoundedRectangle(cornerRadius:6))
    }
}

enum BrandArtwork {
    static let image: NSImage = {
        guard let url=Bundle.main.url(forResource:"BookBridgeWarm",withExtension:"png"),
              let image=NSImage(contentsOf:url) else {
            fatalError("安装包缺少文献桥图标，请重新安装完整软件")
        }
        return image
    }()
}

struct Job: Identifiable {
    let id: String
    let title: String
    let doi: String
    let state: String
    let acceptance: String
    var reason = ""
}

struct LogLine: Identifiable {
    let id = UUID()
    let time: Date
    let text: String
    var detailOnly = false
    var technicalText: String? = nil
}

func stateLabel(_ value: String) -> String {
    if let label=ProductContract.state(value) { return label }
    return legacyStateLabel(value)
}

private func legacyStateLabel(_ value: String) -> String {
    ["booting":"正在启动引擎", "signed_out":"尚未登录", "signing_in":"正在登录",
     "ready":"已就绪", "running":"正在应助", "recovering":"网络恢复中", "checking_uploads":"正在核实上传",
     "stopping":"正在安全停止", "stopped":"已停止", "completed":"本轮已完成",
     "needs_review":"需要处理", "engine_exited":"引擎已退出", "uploaded":"已上传",
     "posting_uncertain":"上传结果待核实", "submitted_unconfirmed":"提交待核实",
     "upload_destination_blocked":"上传地址未通过校验，未发送 PDF",
     "upload_quarantined":"已跳过，待核实", "superseded_unconfirmed":"他人已应助",
     "rights_not_verified":"旧记录缺少许可原因", "file_license_not_confirmed":"PDF许可未匹配",
     "license_metadata_missing":"未找到许可信息", "license_conditional":"许可有附加条件",
     "license_other_version":"许可版本不符", "license_terms_review":"出版商条款待核对",
     "license_date_missing":"许可日期不完整", "license_not_effective":"许可尚未生效",
     "license_metadata_invalid":"许可信息异常", "metadata_lookup_failed":"文献元数据查询失败",
     "license_metadata_allowed":"元数据许可符合",
     "no_verified_pdf":"暂无合格 PDF", "lookup_timeout":"查找超时", "lookup_failed":"查找失败",
     "skipped":"已跳过（旧记录）", "skip_closed":"求助已关闭", "skip_answered":"已有应助",
     "skip_inactive_unknown":"已非求助中（状态未细分）", "skip_supplement":"需要补充材料",
     "skip_version_request":"指定版本待核对", "skip_note_review":"备注待核对",
     "skip_missing_info":"求助信息缺失", "skip_own_request":"自己的求助", "skip_restricted":"禁止自动应助",
     "run_deadline":"等待下轮", "download_incomplete":"部分下载，等待重试",
     "detail_schema_review":"详情异常，待核对",
     "detail_page_deferred":"网站错页，已隔离",
     "download_retry_exhausted":"下载重试已达上限",
     "unsupported_resource":"非论文资源",
     "slow_lookup_pending":"等待慢速补查",
     "request_no_longer_eligible":"求助已变化", "title_mismatch":"题名不一致",
     "identity_or_size_needs_review":"文件需核验", "version_needs_review":"版本需核验"] [value] ?? "待核对"
}

func licenseReasonLabel(_ value: String) -> String {
    if value.hasPrefix("detail_schema_changed:request_id:0") {
        let suffix = value.contains("已核对3次") ? "已核对3次，请人工检查。" :
            value.contains("5分钟后") ? "已隔离，5分钟后可重新核对。" : "请查看详情诊断。"
        return "本次页面未返回可确认的求助编号。" + suffix
    }
    return ["crossref_has_no_license_records":"Crossref没有返回许可记录，不代表该论文没有许可。",
     "no_explicit_vor_license":"许可记录未明确适用于期刊正式版。",
     "publisher_or_unrecognized_terms":"仅发现出版商或其他条款，尚未确认适用于本次自动分享。",
     "unrecognized_cc_terms":"检测到CC条款，但不在当前自动核验支持范围内。",
     "effective_date_incomplete":"许可生效日期缺失或不完整，不能判定当前生效。",
     "license_starts_in_future":"记录的许可生效日期尚未到达。",
     "license_records_invalid":"返回的许可记录格式异常。",
     "metadata_identity_or_source":"元数据来源或论文标识未通过校验。",
     "license_url_invalid":"许可链接格式异常。",
     "pdf_missing_matching_license":"PDF中没有找到与元数据相匹配的许可声明。",
     "cc_by_nc":"CC BY-NC含非商业使用条件；需核对本次用途。",
     "cc_by_nd":"CC BY-ND含禁止演绎条件；当前程序未自动审核此条件。",
     "cc_by_nc_sa":"CC BY-NC-SA含非商业及相同方式共享条件；需核对。",
     "cc_by_nc_nd":"CC BY-NC-ND含非商业及禁止演绎条件；需核对。"] [value] ?? value
}

func logValue(_ key: String, _ value: Any) -> String {
    if ["seconds","delay_seconds","metadata_seconds"].contains(key), let seconds=value as? Double {
        let label = key == "delay_seconds" ? "等待" : key == "metadata_seconds" ? "元数据" : "耗时"
        return String(format:"%@ %.2f 秒",label,seconds)
    }
    if ["result","status"].contains(key) { return stateLabel("\(value)") }
    if key == "reason" { return licenseReasonLabel("\(value)") }
    return "\(value)"
}

func reasonLabel(_ value: String) -> String {
    if let label=ProductContract.reason(value) { return label }
    if value.hasPrefix("request_form_changed:") {
        let field=String(value.dropFirst("request_form_changed:".count))
        let label=["form":"求助表单","action":"提交地址","csrf":"会话校验字段","balance":"余额字段","close_date":"截止日期"][field] ?? "表单字段"
        return "发帖准备失败：无法核实\(label)。本次尚未发帖或扣分；重新核对会先重查免费全文。"
    }
    if value.hasPrefix("detail_schema_changed:") {
        return "求助详情字段无法确认，请查看技术明细。"
    }
    let taskReasons = [
        "batch_balance_required":"批量科研通求助要求现有积分大于 1000。已发布任务仍会继续跟踪。",
        "batch_doi_invalid":"请输入 1–30 个有效 DOI，每行一个。重复 DOI 会自动合并。",
        "batch_budget_invalid":"整批预算请输入 10–10000 的整数。",
        "task_destination_conflict":"该 DOI 已有任务且目标不同，请先核对已有分类；不会重复建条目。",
        "task_queue_full":"等待任务过多，请先处理或取消现有任务。",
        "task_queue_failed":"任务队列暂时无法读取，将在一分钟后再检查；应助功能不受此错误中止。",
        "zotero_extension_required":"请先在 Zotero 安装文献桥连接器，然后刷新分类。长期补附件需要此扩展。",
        "zotero_item_changed":"Zotero 文库或原条目已变化，请核对；不会另建重复条目。",
        "zotero_attachment_conflict":"附件路径或内容核验不符，没有导入。",
        "mcp_not_enabled":"请先在文献桥中开启 AI 连接。",
        "zotero_metadata_extension_update":"请安装新版文献桥 Zotero 连接器，以补全文献资料；现有 PDF 不受影响。",
        "zotero_locator_conflict":"文章编号或页码存在冲突，已保留现有信息，请在 Zotero 中核对。",
        "request_settings_exceeded":"提交超出求助工作台的悬赏或预算上限，请检查求助设置。",
        "request_settings_required":"请先检查求助设置，再开启 AI 连接。",
        "request_paid_disabled":"求助工作台已关闭科研通求助，仅允许免费检索。",
        "request_resource_not_article":"该 DOI 对应数据集或其他非论文资源，未发起正文求助。"]
    if let message=taskReasons[value] { return message }
    let zoteroReasons = [
        "zotero_connection_failed":"无法连接 Zotero。请打开桌面版，并在设置中允许本机应用通信与本地 API。若已下载，临时 PDF 保留供重试。",
        "zotero_api_required":"请在 Zotero 设置中启用本地 API，然后刷新分类。",
        "zotero_collection_required":"请先连接 Zotero 并选择一个分类。",
        "zotero_collection_changed":"Zotero 分类已变化或无法确认，请刷新并重新选择。",
        "zotero_select_personal_library":"请先在 Zotero 中选中“我的文库”或其分类，再重试。暂不支持群组文库。",
        "zotero_duplicates_review":"Zotero 已有多个相同 DOI 条目，请先合并或核对。临时 PDF 已保留。",
        "zotero_existing_needs_review":"Zotero 已有同 DOI 条目，但缺合格附件或不在所选分类。请在 Zotero 中补附件或归类后重试；不会创建重复条目。",
        "zotero_import_pending":"导入结果尚待确认，临时 PDF 已保留。请检查 Zotero；重试会先核对，不会盲目重复导入。",
        "zotero_recovery_full":"待恢复文件已超过 256 MB，请先处理未完成导入。",
        "zotero_library_too_large":"分类或条目数量超出本次读取上限，请先缩小范围。"]
    if let message=zoteroReasons[value] { return message }
    switch value {
    case "invalid_doi": return "请输入有效 DOI，例如 10.1234/example，或粘贴 doi.org 链接。"
    case "invalid_download_directory": return "保存目录不存在或不可写，请重新选择文件夹。"
    case "no_verified_pdf": return "当前渠道没有取得可核验的全文；可能需要机构授权，或来源暂不可用。未保存 PDF。"
    case "lookup_failed": return "检索未完成，可能是元数据或网络请求失败。请检查 DOI 和网络后重试。"
    case "lookup_timeout": return "本次检索达到 90 秒上限，已停止。可以稍后重试或调整渠道配置。"
    case "download_cancelled": return "已停止本次下载或等待。已发布的求助保留在网站，不会自动撤帖或退分。"
    case "invalid_request_options": return "请检查悬赏、积分上限及等待分钟数；上限须不小于悬赏。"
    case "request_login_required": return "请先在主窗口登录科研通，再启用求助。"
    case "request_wait_expired": return "本次等待已到时。原帖保留；再次开始会检查原帖，不重复发布。"
    case "request_pending_acceptance": return "网站要求先处理此前文件；已核验并导入 Zotero 的原帖会自动确认，其余需手动核实。"
    case "request_acceptance_uncertain": return "网站确认回执不明，稍后只核对原帖，不重复提交。"
    case "request_acceptance_file_changed": return "无法对应原帖文件与已导入附件，请在网站手动核实。"
    case "request_acceptance_review": return "网站确认条件未满足，请查看原帖；PDF 已导入，不会重复下载。"
    case "request_acceptance_stopped": return "已停止自动确认，已导入的 PDF 保留。"
    case "request_budget_exceeded": return "本篇累计预留积分将超出上限。请明确调整上限，或关闭高速下载后继续。"
    case "request_insufficient_points": return "当前积分不足，未发帖。请检查网站积分余额。"
    case "request_precheck_review": return "网站预检查未通过，可能要求更高悬赏或确认重复求助。未发帖；请到网站查看要求。"
    case "request_minimum_reward_required": return "网站要求提高悬赏，尚未发帖。请调整积分，或勾选允许按最低要求提高悬赏。"
    case "request_post_uncertain": return "发帖回执未确认。已保留积分预留；再次开始只核对历史，不会自动重发。"
    case "request_token_uncertain": return "下载令牌或扣分回执未确认。请在科研通核实，该文件不会自动再次付费。"
    case "request_closed_without_pdf": return "原帖已结束且没有可下载文件。不会自动重新发帖。"
    case "request_status_unconfirmed": return "暂时无法确认原帖状态，稍后自动重查；不会重新发帖。"
    case "request_status_recheck": return "正在重新核对旧版标记为关闭的原帖。"
    case "request_multiple_files_review": return "原帖有多个附件，请先到科研通确认要下载的文件。"
    case "request_identity_mismatch", "request_duplicate_review": return "求助身份不一致或存在多个同名帖子，请先在科研通核实。"
    case "request_history_incomplete": return "未能完整核对求助历史，未发帖，避免重复求助。"
    case "request_fast_price_changed": return "高速下载计费说明已变化，未请求高速下载。请核实新规则。"
    case "request_schema_changed": return "求助页面解析失败，未能确认当前阶段。请查看任务日志；这不代表已发帖或已下载。"
    case "request_download_schema_changed", "request_download_redirect_blocked": return "原帖下载页面或地址未通过校验，尚未取得 PDF。重试将核对原帖，不重新发帖。"
    case "request_transfer_failed", "request_transfer_timeout", "request_file_size_mismatch": return "文件传输失败、超时或字节数不符，未保存为成功文件。原帖保留，可再次尝试。"
    case "request_metadata_failed": return "无法核实 DOI 和题名，未发帖。"
    case "download_identity_failed": return "文件未通过论文身份或完整性核验，没有保存到目标文件夹。"
    case "download_filesystem_error", "save_failed_partial_retained": return "保存失败，请检查磁盘空间与目录权限。若产生 .partial 文件，会保留以便恢复；不会覆盖已有 PDF。"
    case "save_name_conflict": return "目标目录同名文件过多，请选择其他目录。"
    case "requested": return "已按你的要求停止。"
    case "upload_cap_reached": return "已达到本轮上传次数上限。"
    case "duration_complete": return "已达到本轮运行时间。"
    case "worker_busy": return "上一项操作尚未结束，请等待。"
    case "credentials_required": return "请先填写账号和密码并登录。"
    case "login_required": return "网站要求重新登录，当前会话已失效。"
    case "login_credentials_rejected": return "网站提示账号或密码校验未通过。请在科研通网页核实，不会自动反复尝试。"
    case "login_verification_required": return "网站要求验证码或安全验证。请先在科研通网页手动完成，再返回尝试登录。"
    case "login_rate_limited": return "网站限制了请求频率。请稍后再试，不会自动重复登录。"
    case "login_account_restricted": return "网站提示账号受限，请在科研通网页核实账号状态。"
    case "login_form_expired": return "网站提示登录表单已过期。请稍后重新点击登录，以获取新表单。"
    case "login_form_unrecognized": return "无法识别网站登录表单，尚未提交密码。请检查网页验证或页面变化。"
    case "login_rejected_unknown", "login_or_verification_required": return "网站未接受登录，但未识别到具体原因。业务码已记入日志；这不代表密码错误。"
    case "login_not_confirmed": return "网站返回登录成功，但尚未核实账号会话。请在科研通网页检查登录状态。"
    case "unexpected_redirect": return "网站返回未识别的跳转，已停止跟随。不是密码错误的判定，请查看日志中的请求阶段。"
    case "browser_verification_required", "challenge_or_oversize_response": return "网站要求验证或响应异常。已停止，不会绕过验证。"
    case "uncertain_upload_requires_manual_review", "upload_interrupted_needs_review", "upload_result_uncertain":
        return "上传结果仍待确认。请点击“\(workspaceLabel("upload_reconcile","核对上传结果"))”查询网站，程序不会重传文件。"
    case "upload_checks_complete": return "上传状态核对完成。没有重传文件，也没有启动新的应助任务。"
    case "upload_host_not_approved", "upload_destination_host_not_approved": return "网站返回的上传域名尚未获准，未发送 PDF。请查看日志中的域名，确认适配后再继续；不是密码错误。"
    case "upload_destination_https_required": return "上传地址不是 HTTPS，未发送 PDF；不会降级到明文上传。"
    case "upload_destination_port_not_approved", "upload_destination_url_credentials_or_parameters", "upload_destination_invalid_url": return "上传地址格式未通过安全校验，未发送 PDF。诊断已记录，不会盲目重传。"
    case "upload_destination_dns_failed": return "上传服务器域名解析失败，未发送 PDF。请检查网络后核查该任务。"
    case "upload_destination_nonpublic_address": return "上传地址解析到非公网地址，已阻止发送 PDF。请检查网络或代理的 DNS 配置。"
    case "upload_checks_pending": return "仍有上传结果待确认；已隔离这些论文，不会重传，不影响处理其他论文。"
    case "hours_must_be_between_zero_and_168", "upload_cap_must_be_1_to_10000": return "请检查时长和上传上限：时长最多 10080 分钟，上传上限为 1–10000 次。"
    case "saved_login_expired", "logged_in_account_id_not_confirmed": return "登录已失效或无法验证，请重新登录科研通。"
    case "contact_email_required": return "无法启动：请先填写并应用联系邮箱，两个 API key 可选填。"
    case "another_runner_owns_this_work_directory": return "该账号已有另一个运行实例，请先关闭它。"
    case "network_unavailable_after_bounded_retries": return "网络连续失败，有限重试已用尽。请检查网络后重新启动。"
    case "site_http_503", "site_http_502", "site_http_504": return "科研通服务器暂时不可用，正在按有限退避策略处理。"
    case "site_http_403": return "网站拒绝当前访问。请确认账号和访问权限，不会自动绕过。"
    case "site_timeout", "site_transport_error": return "连接超时或网络不可用。请检查网络。"
    case "site_rate_limited", "site_http_429": return "网站提示访问频繁，已暂停本轮。请稍后再试，不会连续重试或绕过限制。"
    case "site_wrong_detail_page": return "网站连续返回了期刊页面，而非求助详情；两次短程重取仍未恢复，已暂停。不是编号或密码错误，不会据此上传。"
    case "page_schema_changed": return "页面结构未通过核验，已暂停。不是密码错误，请查看解析日志。"
    case "detail_schema_repeated": return "连续3条求助详情解析异常，可能存在较大页面变化，已暂停本轮；请检查解析日志。"
    case "engine_missing": return "安装包缺少后台引擎，请重新安装完整应用。"
    case "protocol_error": return "引擎通信异常，已要求停止。请重启应用。"
    default: return "处理结果需核对，请查看技术明细。"
    }
}

final class AppModel: ObservableObject {
    @Published var titleQuery = ""
    @Published var titleSearching = false
    @Published var titleResults: [[String:String]] = []
    @Published var titleSearchMessage = ""
    @Published var titleResultsExpanded = false
    private var titleRequestID = ""
    @Published var state = "booting"
    @Published var celebrationSerial = 0
    private var celebrationGate=UploadCelebrationGate()
    @Published var account = ""
    @Published var loggedIn = false
    @Published var currentPoints: Int? = nil
    @Published var pendingPoints: Int? = nil
    @Published var pointsTimes: [String:Date] = [:]
    @Published var pointsFailures: Set<String> = []
    @Published var rememberLogin = false
    private var restoreAttempted = false
    private var restoringSession = false
    private var credentialFallbackPending = false
    private var credentialFallbackAttempted = false
    private var pendingCredentials: [String:String]?
    private var rememberedCredentials: [String:String]?
    private var isPersonal = false
    @Published var message = ""
    @Published var lastRunStatus: String?
    @Published var lastRunReason = ""
    @Published var jobs: [Job] = []
    @Published var logs: [LogLine] = []
    @Published var counts: [String:Int] = [:]
    @Published var username = ""
    @Published var password = ""
    @Published var minutesText = String(ProductContract.integer("help_minutes"))
    @Published var uploadLimitText = String(ProductContract.integer("upload_cap"))
    @Published var runAttempts = 0
    @Published var showingRequest = false
    @Published var autoCheckin = ProductContract.flag("auto_checkin")
    @Published var checkinStatus = ""
    @Published var checkinMessage = "登录后检查；每天北京时间 08:00 自动检查"
    @Published var contactEmail = ""
    @Published var openAlex = ""
    @Published var elsevier = ""
    @Published var coreAPI = ""
    @Published var semanticScholarAPI = ""
    @Published var rememberProviders = false
    @Published var providerError = ""
    var providerRestorePending = false
    var saveProviderData: (Data) -> Bool = ProviderVault.save
    var clearProviderData: () -> Bool = ProviderVault.clear
    var testCommandObserver: (([String:Any])->Void)?
    @Published var started: Date?
    @Published var stopped: Date?
    @Published var showSettings = false
    @Published var showInvitation = false
    @Published var invitationActive = false
    @Published var invitationMessage = "正在核验本机授权…"
    @Published var invitationCode = ""
    @Published var invitationAdminToken = ""
    @Published var invitationDays = "30"
    @Published var invitationLabel = ""
    @Published var generatedInvitation = ""
    @Published var invitationEntries: [[String:Any]] = []
    private var pendingInvitationList = false
    @Published private(set) var allowUnverifiedSharing = false
    @Published var showSharingWarning = false
    private var sharingConfirmationPending = false
    @Published var terminating = false
    @Published var downloadDOI = ""
    @Published var downloadDirectory = FileManager.default.urls(for:.downloadsDirectory,in:.userDomainMask)[0].path
    @Published var downloadPath = ""
    @Published var downloadTitle = ""
    @Published var destinationMode = ProductContract.defaults["destination"] as! String
    @Published var zoteroTargets: [[String:String]] = []
    @Published var zoteroTarget = ""
    @Published var zoteroStatus = "请打开 Zotero 后连接"
    @Published var zoteroConnecting = false
    @Published var zoteroFallbackAvailable = false
    @Published var zoteroResult = ""
    @Published var zoteroRecoveryPath = ""
    @Published var zoteroAppPath = ""
    @Published var downloadPhase = "输入 DOI，选择文献去向，然后开始检索。"
    @Published var enableRequest = ProductContract.flag("request_enabled")
    @Published var libraryJobs: [[String:Any]] = []
    @Published var libraryTaskCache: [String:[String:Any]] = [:]
    @Published var libraryFilter = "current"
    @Published var libraryCounts: [String:Int] = [:]
    @Published var libraryOverview: [String:Int] = [:]
    @Published var followupPaused = false
    @Published var observationPending = false
    @Published var autoResumeEnabled = false
    var libraryViewOwner = ""
    @Published var libraryPage = 0
    @Published var libraryFilteredTotal = 0
    @Published var librarySubmitting = false
    @Published var batchCap = String(ProductContract.integer("batch_cap"))
    @Published var aiEnabled = ProductContract.flag("ai_enabled")
    var aiPreferred = CommandLine.arguments.contains("--self-test") ? true :
        (UserDefaults.standard.object(forKey:"aiConnectionPreferred") as? Bool ?? true)
    @Published var requestReward = String(ProductContract.integer("reward"))
    @Published var requestCap = String(ProductContract.integer("per_paper_cap"))
    @Published var requestWait = String(ProductContract.integer("retry_minutes"))
    @Published var requestFast = ProductContract.flag("fast_download")
    @Published var requestAutoReward = ProductContract.flag("auto_reward")
    @Published var requestID = ""
    @Published var requestReserved = 0
    @Published var requestHandoff = false
    weak var providerPeer: AppModel?
    private var process: Process?
    private var input: Pipe?
    private var output: Pipe?
    private var errors: Pipe?
    private let readQueue = DispatchQueue(label: "org.ablescihelper.pipe-reader")
    private let writeQueue = DispatchQueue(label: "org.ablescihelper.pipe-writer")
    var pendingLibraryView: (filter:String,page:Int)?
    private var buffer = Data()
    private var seenHello = false
    let dataRoot: URL

    init(launch: Bool = true, personal: Bool = false) {
        isPersonal=personal
        if !personal, !CommandLine.arguments.contains("--self-test"),
           let stored=InvitationAdminVault.load(), let token=String(data:stored,encoding:.utf8) {
            invitationAdminToken=token
        }
        if !CommandLine.arguments.contains("--self-test") { rememberLogin=UserDefaults.standard.bool(forKey:"rememberLogin") }
        let standard = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("AbleSci Helper", isDirectory: true)
        if CommandLine.arguments.contains("--self-test"), let root = ProcessInfo.processInfo.environment["HELPER_TEST_DIR"] {
            dataRoot = URL(fileURLWithPath: root, isDirectory: true).appendingPathComponent(personal ? "personal" : "engine")
        } else { dataRoot = personal ? standard.appendingPathComponent("Personal Downloads",isDirectory:true) : standard }
        aiEnabled=aiPreferred
        if !CommandLine.arguments.contains("--self-test") { restorePreferences() }
        if launch { startEngine() }
    }
    var preferencesKey:String { isPersonal ? "desktopRequestPreferences" : "desktopHelpPreferences" }
    func restorePreferences() {
        let saved=UserDefaults.standard.dictionary(forKey:preferencesKey) ?? [:]
        for (key,path) in [("minutes",\AppModel.minutesText),("upload_cap",\AppModel.uploadLimitText),
                           ("reward",\AppModel.requestReward),("point_cap",\AppModel.requestCap),
                           ("batch_cap",\AppModel.batchCap),("wait_minutes",\AppModel.requestWait)] {
            if let value=saved[key] as? String { self[keyPath:path]=value }
        }
        if let value=saved["auto_checkin"] as? Bool { autoCheckin=value }
        if let value=saved["fast"] as? Bool { requestFast=value }
        if let value=saved["auto_reward"] as? Bool { requestAutoReward=value }
        if let value=saved["enable_request"] as? Bool { enableRequest=value }
        if let value=saved["destination"] as? String { downloadDirectory=value }
        // Never restore the session-only upload permission or silently select a Zotero target.
    }
    func savePreferences() {
        guard !CommandLine.arguments.contains("--self-test") else { return }
        var saved=UserDefaults.standard.dictionary(forKey:preferencesKey) ?? [:]
        saved.merge(["minutes":minutesText,"upload_cap":uploadLimitText,"auto_checkin":autoCheckin,
                     "reward":requestReward,"point_cap":requestCap,"batch_cap":batchCap,
                     "wait_minutes":requestWait,"fast":requestFast,"auto_reward":requestAutoReward,
                     "enable_request":enableRequest,"destination":downloadDirectory]) { _,new in new }
        UserDefaults.standard.set(saved,forKey:preferencesKey)
    }
    var busy: Bool { requestHandoff || ["booting","signing_in","running","recovering","checking_uploads","stopping","downloading"].contains(state) }
    var canConfigure: Bool { !busy && providerPeer?.busy != true && state != "engine_exited" }
    var emailValid: Bool { contactEmail.trimmingCharacters(in:.whitespacesAndNewlines).range(of:"^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$",options:.regularExpression) != nil }
    var canDownload: Bool { !busy && !zoteroConnecting && state != "engine_exited" && !downloadDOI.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty && (destinationMode == "local" ? !downloadDirectory.isEmpty : zoteroTargets.contains { $0["id"] == zoteroTarget }) }
    var inputError: String? {
        guard let minutes=Double(minutesText.trimmingCharacters(in:.whitespacesAndNewlines)),
              minutes.isFinite, minutes > 0, minutes <= 10080 else { return "时长请输入大于 0、至多 10080 的分钟数。" }
        guard let cap=Int(uploadLimitText.trimmingCharacters(in:.whitespacesAndNewlines)),
              (1...10000).contains(cap) else { return "上传上限请输入 1–10000 的整数。" }
        return nil
    }
    var canReconcile: Bool { loggedIn && !busy && state != "engine_exited" }
    var canStart: Bool { canReconcile && inputError == nil }
    var canLogin: Bool { !busy && state != "engine_exited" && !username.trimmingCharacters(in: .whitespaces).isEmpty && !password.isEmpty }
    var runActive: Bool { ["running","recovering","checking_uploads","stopping"].contains(state) }
    var engineRunning: Bool { process?.isRunning == true }

    func startEngine() {
        guard process == nil || process?.isRunning == false else { return }
        guard let resources = Bundle.main.resourceURL else { state="needs_review"; message=reasonLabel("engine_missing"); return }
        let executable = resources.appendingPathComponent("engine/helper-engine")
        guard FileManager.default.isExecutableFile(atPath: executable.path) else {
            state="needs_review"; message=reasonLabel("engine_missing"); return
        }
        do {
            try FileManager.default.createDirectory(at: dataRoot, withIntermediateDirectories: true,
                                                   attributes: [.posixPermissions: 0o700])
            let p = Process(), incoming = Pipe(), outgoing = Pipe(), errorPipe = Pipe()
            p.executableURL = executable
            p.arguments = ["--data-dir", dataRoot.path]
            var env = ProcessInfo.processInfo.environment
            for key in ["ABLESCI_USERNAME","ABLESCI_PASSWORD","PYTHONPATH","PYTHONHOME"] { env.removeValue(forKey:key) }
            env["WENXIANQIAO_LICENSE_DIR"] = (isPersonal ? dataRoot.deletingLastPathComponent() : dataRoot).path
            p.environment = env
            p.standardInput = incoming; p.standardOutput = outgoing; p.standardError = errorPipe
            input=incoming; output=outgoing; errors=errorPipe; process=p
            seenHello=false; buffer=Data(); state="booting"
            outgoing.fileHandleForReading.readabilityHandler = { [weak self] h in
                let data=h.availableData
                if data.isEmpty { h.readabilityHandler=nil; return }
                self?.readQueue.async { [weak self] in self?.consume(data) }
            }
            // Never display raw dependency traceback: it may contain response data.
            errorPipe.fileHandleForReading.readabilityHandler = { h in if h.availableData.isEmpty { h.readabilityHandler=nil } }
            p.terminationHandler = { [weak self] p in
                DispatchQueue.main.async {
                    guard let self else { return }
                    self.output?.fileHandleForReading.readabilityHandler=nil
                    self.errors?.fileHandleForReading.readabilityHandler=nil
                    self.loggedIn=false; self.password=""
                    self.state="engine_exited"; self.zoteroConnecting=false
                    self.appendLog("后台引擎已退出，退出码 \(p.terminationStatus)")
                    if self.terminating { NSApp.terminate(nil) }
                    else { self.message="后台已停止。重启应用可重新登录；未确认上传不会自动重传。" }
                }
            }
            try p.run()
            DispatchQueue.main.asyncAfter(deadline:.now()+15) { [weak self] in
                guard let self, !self.seenHello, self.process?.isRunning == true else { return }
                self.message="引擎启动超时，已要求停止。请重启应用。"
                self.send(["action":"shutdown"])
            }
        } catch { state="needs_review"; message="无法启动引擎，请检查安装包和应用数据目录权限。" }
    }
    private func consume(_ data: Data) {
        guard !data.isEmpty else { return }
        buffer.append(data)
        while let newline=buffer.firstIndex(of:10) {
            let line=buffer[..<newline]; buffer.removeSubrange(...newline)
            guard line.count <= 262144, let object=try? JSONSerialization.jsonObject(with:Data(line)) as? [String:Any] else {
                DispatchQueue.main.async { [weak self] in self?.protocolError() }; return
            }
            DispatchQueue.main.async { [weak self] in self?.receive(object) }
        }
        if buffer.count > 262144 { buffer=Data(); DispatchQueue.main.async { [weak self] in self?.protocolError() } }
    }
    private func protocolError() { message=reasonLabel("protocol_error"); stop() }
    func receive(_ object: [String:Any]) {
        if object["scope"] as? String == "request", !isPersonal {
            var routed=object; routed.removeValue(forKey:"scope")
            providerPeer?.receive(routed)
            return
        }
        switch object["type"] as? String {
        case "invitation_status":
            invitationActive=object["active"] as? Bool ?? false
            invitationMessage=invitationActive ? "本机已激活；授权定期在线核验。" : reasonLabel(object["reason"] as? String ?? "invitation_required")
            if invitationActive && !isPersonal { providerPeer?.send(["action":"invitation_status"]) }
        case "invitation_admin":
            if let reason=object["reason"] as? String {
                invitationMessage=reasonLabel(reason)
            } else if let code=object["code"] as? String {
                generatedInvitation=code
                invitationMessage="邀请码已生成，仅此处显示一次；请安全发送给指定同学。"
                if let data=invitationAdminToken.data(using:.utf8) { _=InvitationAdminVault.save(data) }
                pendingInvitationList=true
            } else if let entries=object["invitations"] as? [[String:Any]] {
                invitationEntries=entries
                invitationMessage="已刷新邀请码列表。"
                if let data=invitationAdminToken.data(using:.utf8) { _=InvitationAdminVault.save(data) }
            } else if object["revoked"] as? Bool == true {
                invitationMessage="邀请码已撤销；已激活设备在下次在线核验时停止使用。"
                pendingInvitationList=true
            }
        case "title_results":
            guard object["request_id"] as? String == titleRequestID else { return }
            titleSearching=false
            if let error=object["error"] as? String {
                titleSearchMessage = error == "invalid_title_query" ? "请输入 3–300 字的论文题名。" : error == "title_search_busy" ? "题名检索正在处理或冷却中，请稍后再试。" : "题名检索未完成，请稍后重试；下载队列不受影响。"
                return
            }
            titleResults=object["results"] as? [[String:String]] ?? []
            let providers=object["providers"] as? [[String:Any]] ?? []
            let unavailable=providers.filter { $0["status"] as? String != "ok" }.count
            titleSearchMessage = titleResults.isEmpty ? "未找到含 DOI 的结果。可尝试缩短题名，或直接输入 DOI。" : "找到 \(titleResults.count) 篇；请核对作者、年份与版本后添加。"
            if unavailable > 0 { titleSearchMessage += " \(unavailable) 个来源暂未完成。" }
            titleResultsExpanded=true
        case "library_failure":
            let stage=object["stage"] as? String ?? "unknown"
            let phase=["retrieving":"免费检索","free_miss":"求助准备","waiting":"跟踪与下载","awaiting_pdf":"补充全文","importing":"保存与导入"][stage] ?? stage
            let doi=(object["task_id"] as? String ?? "").prefix(8)
            appendLog("任务 \(doi) · \(phase) · " + reasonLabel(object["reason"] as? String ?? "unknown"))
        case "library_tasks":
            if let pending=pendingLibraryView {
                guard object["filter"] as? String == pending.filter else { return }
                pendingLibraryView=nil
            }
            libraryJobs=object["tasks"] as? [[String:Any]] ?? []
            for row in libraryJobs { if let id=row["id"] as? String { libraryTaskCache[id]=row } }
            libraryFilter=object["filter"] as? String ?? "current"
            libraryCounts=object["counts"] as? [String:Int] ?? ["all":libraryJobs.count]
            let overview=object["overview"] as? [String:Any] ?? [:]
            libraryOverview=Dictionary(uniqueKeysWithValues:["current","history","needs_action","paused_tasks"].compactMap { key in
                (overview[key] as? Int).map { (key,$0) }
            })
            followupPaused=object["followup_paused"] as? Bool ?? false
            observationPending=object["observation_pending"] as? Bool ?? false
            autoResumeEnabled=object["auto_resume_enabled"] as? Bool ?? !observationPending
            libraryPage=object["page"] as? Int ?? 0
            libraryFilteredTotal=object["filtered_total"] as? Int ?? libraryJobs.count
        case "library_check_result":
            if let row=object["task"] as? [String:Any], let id=row["id"] as? String, !id.isEmpty {
                libraryTaskCache[id]=row
                libraryJobs=libraryJobs.map { $0["id"] as? String == id ? row : $0 }
            }
        case "library_command_result":
            if object["action"] as? String == "library_reconcile" {
                if let error=object["error"] as? String {
                    clearPendingReconcile(taskIDs:object["task_ids"] as? [String]); message=reasonLabel(error)
                } else if let skipped=object["skipped"] as? [String], !skipped.isEmpty {
                    clearPendingReconcile(taskIDs:skipped)
                }
            }
        case "library_submitted":
            librarySubmitting=false; zoteroFallbackAvailable=false
            message=Self.submissionSummary(object)
            downloadPhase=message
        case "library_error":
            librarySubmitting=false
            clearPendingReconcile()
            let reason=object["reason"] as? String ?? "unknown"
            zoteroFallbackAvailable=reason == "zotero_extension_required"
            message=reasonLabel(reason)
        case "mcp_configured":
            aiEnabled=object["enabled"] as? Bool ?? false
        case "request_handoff":
            requestHandoff=object["paused"] as? Bool ?? false
            appendLog(requestHandoff ? "应助暂停：账号交由求助使用，保留原队列及限额。" : "求助已交还账号；应助仅在原期限和剩余额度内继续。")
        case "hello":
            if object["protocol"] as? Int != 1 { protocolError(); return }
            seenHello=true
            if !isPersonal, aiPreferred, let source=providerPeer { aiEnabled=true; configureAI(from:source) }
            appendLog("本地引擎已连接，无需 AI 或浏览器标签页")
        case "state":
            let next=object["state"] as? String ?? "needs_review"
            if object["account"] as? String != account {
                libraryTaskCache=[:]; providerPeer?.libraryTaskCache=[:]
            }
            if object["account"] as? String != account || object["logged_in"] as? Bool != true {
                currentPoints=nil; pendingPoints=nil; pointsTimes=[:]; pointsFailures=[]
            }
            state=next; loggedIn=object["logged_in"] as? Bool ?? false
            let outcome=object["last_run"] as? [String:Any]
            lastRunStatus=outcome?["state"] as? String
            lastRunReason=(outcome?["reason"] as? String).map(reasonLabel) ?? ""
            account=object["account"] as? String ?? ""
            celebrationGate.observeAccount(account)
            if let reason=object["reason"] as? String { message=reasonLabel(reason); appendLog(message) }
            else if next != "stopping" { message="" }
            if ["request_minimum_reward_required","request_budget_exceeded","request_insufficient_points"].contains(object["reason"] as? String ?? ""), downloadPhase.hasPrefix("网站最低悬赏") {
                message=downloadPhase + " " + message
            }
            if let seconds=outcome?["elapsed_seconds"] as? Int, let started {
                stopped=started.addingTimeInterval(TimeInterval(seconds))
            } else if stopped == nil && ["stopped","completed","needs_review"].contains(next) { stopped=Date() }
            if next == "signed_out" { started=nil; stopped=nil }
            if next == "ready" {
                if !isPersonal, loggedIn, aiPreferred, let source=providerPeer { aiEnabled=true; configureAI(from:source) }
                appendLog("账号已确认：\(account)")
                restoringSession=false
                if let credentials=pendingCredentials { rememberedCredentials=credentials; pendingCredentials=nil }
            } else if next == "needs_review" {
                pendingCredentials=nil
                if restoringSession, ["saved_login_expired","login_required"].contains(object["reason"] as? String ?? "") {
                    credentialFallbackPending=true
                }
                restoringSession=false
            }
            if next == "signed_out", !restoreAttempted, !isPersonal, rememberLogin, !CommandLine.arguments.contains("--self-test") {
                restoreAttempted=true
                message="正在恢复本机保存的登录…"
                VaultIO.load(SessionVault.load) { [weak self] data in
                    guard let self, !self.terminating, self.rememberLogin, self.state == "signed_out", !self.busy else { return }
                    if let data { self.restoreLogin(data) }
                    else { self.message="请登录一次并勾选记住登录；以后从本机恢复，不再访问钥匙串。" }
                    self.applyRestoredProvidersIfIdle()
                }
            }
        case "idle":
            if pendingInvitationList {
                pendingInvitationList=false
                listInvitations()
            }
            if credentialFallbackPending {
                credentialFallbackPending=false
                retrySavedCredentials()
            }
            applyRestoredProvidersIfIdle()
        case "session_expired":
            message="科研通登录已失效，请重新登录。"; appendLog(message)
            loggedIn=false; currentPoints=nil; pendingPoints=nil
        case "saved_session":
            if rememberLogin, !isPersonal, !CommandLine.arguments.contains("--self-test"),
               let session=object["session"] {
                var record:[String:Any] = ["version":1,"session":session]
                if let credentials=rememberedCredentials { record["credentials"]=credentials }
                if let data=try? JSONSerialization.data(withJSONObject:record), !SessionVault.save(data) {
                    message="本机登录保存失败；本次仍可使用，请检查本机文件权限。"
                }
            }
        case "points":
            guard loggedIn, let field=object["field"] as? String, ["current","pending"].contains(field) else { return }
            if object["ok"] as? Bool == true, let value=object["value"] as? Int, value >= 0 {
                if field == "current" { currentPoints=value } else { pendingPoints=value }
                pointsTimes[field]=Date(); pointsFailures.remove(field)
            } else { pointsFailures.insert(field) }
        case "snapshot":
            celebrationGate.observeSnapshot(object["jobs"] as? [[String:Any]] ?? [])
            counts=object["counts"] as? [String:Int] ?? [:]
            runAttempts=object["run_attempts"] as? Int ?? 0
            jobs=(object["jobs"] as? [[String:Any]] ?? []).prefix(100).compactMap { row in
                guard let id=row["id"] as? String else { return nil }
                return Job(id:id, title:row["title"] as? String ?? "", doi:row["doi"] as? String ?? "",
                           state:row["state"] as? String ?? "", acceptance:row["acceptance"] as? String ?? "not_verified",
                           reason:row["reason"] as? String ?? "")
            }
        case "log":
            guard let event=object["event"] as? [String:Any] else { return }
            if !isPersonal, celebrationGate.confirmed(event) { celebrationSerial += 1 }
            if let technical=object["technical_text"] as? String {
                let display=object["display_text"] as? String
                logs.append(LogLine(time:Date(),text:display ?? technical,detailOnly:display == nil,technicalText:technical))
                if logs.count > 300 { logs.removeFirst(logs.count-300) }
                return
            }
            let stage=event["stage"] as? String ?? event["status"] as? String ?? "event"
            let labels=["site_request":"请求网站", "site_response":"网站响应", "pdf_lookup":"查找全文",
                        "pdf_result":"文件核验", "item_finished":"条目处理结束", "upload_acknowledged":"上传已确认",
                        "candidate_started":"开始处理", "site_access_rejected":"网站访问被拒",
                        "storage_upload":"上传文件", "network_backoff":"等待网络恢复", "read_server_retry":"重试临时读取故障",
                        "upload_destination_blocked":"上传地址校验失败，未发送 PDF",
                        "storage_response_uncertain":"上传回执异常", "upload_readback":"上传结果核对", "upload_readback_failed":"上传核对未完成",
                        "upload_quarantined":"已隔离该篇，继续处理其他论文",
                        "worker_state":"运行状态", "publisher_performance":"出版社获取统计",
                        "detail_parse_failed":"详情解析未通过", "detail_isolated":"已隔离单篇，继续其他文献",
                        "detail_health_confirmed":"已核实账号正常，仅隔离该条异常详情",
                        "detail_wrong_page":"网站返回期刊错页", "detail_page_retry":"3秒后重新读取当前求助",
                        "detail_page_recovered":"已恢复正确求助页面，继续处理",
                        "detail_deferred":"已隔离错页，继续其他论文", "detail_readback_deferred":"回读暂缓，保留上传记录",
                        "verified_pdf_reused":"复用本轮已核验 PDF",
                        "detail_fast_retry":"合格 PDF 优先复核",
                        "read_timeout_retry":"重试读取超时", "reconcile_started":"核对应助状态", "reconcile_finished":"核对结束"]
            var parts=[labels[stage] ?? stage]
            let summary=event["summary"] as? String ?? ""
            for key in ["request_id","doi","route","host","result","status","seconds","delay_seconds","http_status","response_code","reason"] {
                if !summary.isEmpty && ["reason","seconds"].contains(key) { continue }
                if let value=event[key] { parts.append(logValue(key,value)) }
            }
            if !summary.isEmpty { parts.append(summary) }
            appendLog(parts.joined(separator:" · "), detailOnly:["site_request","site_response"].contains(stage))
            if !summary.isEmpty, let raw=event["reason"] as? String, !raw.isEmpty {
                appendLog("技术明细 · \(event["request_id"] as? String ?? "") · \(raw)", detailOnly:true)
            }
        case "error":
            zoteroConnecting=false
            message=reasonLabel(object["reason"] as? String ?? "unknown"); appendLog(message)
            if isPersonal && state == "downloading" { state="download_failed" }
        case "checkin":
            let status=object["status"] as? String ?? ""
            checkinStatus=status
            checkinMessage=["checking":"正在检查今日签到…", "checked_in":"今日签到成功", "already_checked_in":"今日已签到，无需重复", "enabled":"已开启，等待检查签到", "disabled":"自动签到已关闭", "uncertain":"签到回执未确认，今日不会重复提交", "page_review":"无法确认签到页面，请手动检查", "state_review":"签到记录异常，请检查后再操作", "network_or_login_review":"签到检查失败，请检查登录或网络", "day_changed":"检查时日期已变化，下次调度重新检查"][status] ?? status
            if let points=object["points"] as? Int { checkinMessage += "，获得 \(points) 积分" }
            appendLog(checkinMessage)
        case "zotero_targets":
            zoteroConnecting=false
            zoteroTargets=object["targets"] as? [[String:String]] ?? []
            if !zoteroTargets.contains(where: { $0["id"] == zoteroTarget }) { zoteroTarget="" }
            if let reason=object["reason"] as? String { zoteroStatus=reasonLabel(reason) }
            else { zoteroStatus="已连接 Zotero \(object["version"] as? String ?? "") · \(zoteroTargets.count) 个分类" }
        case "download_progress":
            let phase=object["phase"] as? String ?? ""
            if phase == "importing_zotero" { downloadPhase="正在导入 Zotero 并核验附件…"; appendLog(downloadPhase); return }
            if phase == "zotero_recovery" { zoteroRecoveryPath=object["path"] as? String ?? ""; return }
            if phase == "zotero_cleanup" { downloadPhase="Zotero 附件已核实，清理本次临时文件…"; appendLog(downloadPhase); return }
            if phase == "minimum_reward_required" {
                downloadPhase="网站最低悬赏 \(object["minimum"] as? Int ?? 0) 分；含费用累计需要 \(object["required_total"] as? Int ?? 0) 分，上限 \(object["point_cap"] as? Int ?? 0) 分。"
                appendLog(downloadPhase); return
            }
            if phase == "reward_adjusted" {
                downloadPhase="已按授权将悬赏从 \(object["previous"] as? Int ?? 0) 分调整为 \(object["reward"] as? Int ?? 0) 分，再次预检查通过。"
                appendLog(downloadPhase); return
            }
            downloadPhase=["finding_pdf":"正在检索并尝试下载全文…","validating_pdf":"正在核验 DOI、题名与 PDF 完整性…","saving_pdf":"核验通过，正在保存…", "free_sources_exhausted":"免费渠道未取得全文，开始科研通补缺…", "checking_existing_requests":"正在核对已有求助，避免重复发帖…", "posting_request":"正在发布求助…", "waiting_for_file":"正在等待他人应助，目标每3秒检查；网络异常时退避…", "requesting_download":"已发现附件，正在申请下载…", "receiving_pdf":"正在接收 PDF…"][phase] ?? phase
            if let id=object["request_id"] as? String { requestID=id }
            if let reserved=object["reserved"] as? Int { requestReserved=reserved }
            if let remaining=object["remaining"] as? Int { downloadPhase += " 剩余 \(remaining) 秒" }
            if let percent=object["percent"] as? Int { downloadPhase += " \(percent)%" }
            appendLog(downloadPhase)
        case "personal_result":
            downloadPath=object["path"] as? String ?? ""
            downloadTitle=object["title"] as? String ?? ""
            zoteroResult=object["zotero_item"] as? String ?? ""
            let reused=object["reused"] as? Bool ?? false
            let pages=object["pages"] as? Int ?? 0
            let seconds=object["seconds"] as? Double ?? 0
            downloadPhase=String(format:"%@ · %d 页 · %.2f 秒", reused ? "已有相同文件，未重复保存" : "已保存并核验",pages,seconds)
            if !zoteroResult.isEmpty { downloadPhase="已导入 Zotero 并核验 PDF · \(pages) 页" }
            if object["cleanup_pending"] as? Bool == true { downloadPhase += " · 临时文件清理未完成" }
            if object["validation"] as? String == "probably_correct" { downloadPhase += " · 身份较可信，建议复核" }
            appendLog(downloadPhase)
        case "configured":
            message=rememberProviders ? "渠道配置已应用，并保存在本机。" : "渠道配置已应用，仅用于本次会话。"
            showSettings=false
        default: break
        }
    }
    func appendLog(_ text: String, detailOnly: Bool = false) {
        logs.append(LogLine(time:Date(), text:String(text.prefix(1200)), detailOnly:detailOnly))
        if logs.count > 300 { logs.removeFirst(logs.count-300) }
    }
    func send(_ object: [String:Any]) {
        if CommandLine.arguments.contains("--self-test") { testCommandObserver?(object) }
        guard process?.isRunning == true, let input else { return }
        guard var data=try? JSONSerialization.data(withJSONObject:object) else { return }
        data.append(10)
        let payload=data
        writeQueue.async { [weak self] in
            do { try input.fileHandleForWriting.write(contentsOf:payload) }
            catch { DispatchQueue.main.async {
                guard let self else { return }
                self.message="引擎通信已断开，请重启应用。"; self.state="engine_exited"; self.loggedIn=false
                self.clearPendingReconcile(); self.providerPeer?.clearPendingReconcile()
            } }
        }
    }
    func reconcileLibrary(taskIDs:[String]?=nil,observeOnly:Bool=false) {
        let display=isPersonal ? self : (providerPeer ?? self)
        guard engineRunning || CommandLine.arguments.contains("--self-test") else {
            display.message="后台未连接，请重新打开软件后自动继续核对。"; return
        }
        let requested=taskIDs.map{Set($0)}
        let selected=display.libraryJobs.filter { requested == nil || requested!.contains($0["id"] as? String ?? "") }
        if !selected.isEmpty && selected.allSatisfy({TaskCardPresentation.checking($0)}) { return }
        display.libraryJobs=display.libraryJobs.map { row in
            guard requested == nil || requested!.contains(row["id"] as? String ?? "") else { return row }
            var pending=row; pending["check_status"]="queued"; pending["ui_reconcile_pending"]=true
            return pending
        }
        for row in display.libraryJobs { if let id=row["id"] as? String { display.libraryTaskCache[id]=row } }
        var command:[String:Any]=["action":"library_reconcile","observe_only":observeOnly]
        if let taskIDs { command["task_ids"]=taskIDs }
        send(command)
    }
    func clearPendingReconcile(taskIDs:[String]?=nil) {
        let requested=taskIDs.map{Set($0)}
        libraryJobs=libraryJobs.map { row in
            guard row["ui_reconcile_pending"] as? Bool == true,
                  requested == nil || requested!.contains(row["id"] as? String ?? "") else { return row }
            var cleared=row; cleared.removeValue(forKey:"ui_reconcile_pending"); cleared.removeValue(forKey:"check_status")
            return cleared
        }
        for (id,row) in libraryTaskCache where row["ui_reconcile_pending"] as? Bool == true && (requested == nil || requested!.contains(id)) {
            var cleared=row; cleared.removeValue(forKey:"ui_reconcile_pending"); cleared.removeValue(forKey:"check_status")
            libraryTaskCache[id]=cleared
        }
    }
    func login() {
        guard invitationActive else { showInvitation=true; return }
        guard canLogin else { return }
        restoreAttempted=true; restoringSession=false; credentialFallbackPending=false
        pendingCredentials=rememberLogin ? ["username":username.trimmingCharacters(in:.whitespacesAndNewlines),"password":password] : nil
        state="signing_in"; message=""
        send(["action":"login","username":username,"password":password,"auto_checkin":autoCheckin,"remember_login":rememberLogin]); password=""
    }
    func activateInvitation() {
        guard !invitationCode.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty else {
            invitationMessage=reasonLabel("invitation_invalid_input"); return
        }
        send(["action":"invitation_activate","code":invitationCode.trimmingCharacters(in:.whitespacesAndNewlines)])
        invitationCode=""
        invitationMessage="正在在线激活…"
    }
    func createInvitation() {
        guard let days=Int(invitationDays), (1...365).contains(days), invitationAdminToken.count >= 32 else {
            invitationMessage="请填写管理员密钥和 1–365 天有效期。"; return
        }
        generatedInvitation=""
        send(["action":"invitation_create","admin_token":invitationAdminToken,"days":days,"label":invitationLabel])
        invitationMessage="正在生成邀请码…"
    }
    func listInvitations() {
        guard invitationAdminToken.count >= 32 else { invitationMessage="请先填写管理员密钥。"; return }
        send(["action":"invitation_list","admin_token":invitationAdminToken])
    }
    func revokeInvitation(_ identifier:String) {
        guard invitationAdminToken.count >= 32 else { invitationMessage="请先填写管理员密钥。"; return }
        send(["action":"invitation_revoke","admin_token":invitationAdminToken,"id":identifier])
    }
    func restoreLogin(_ data:Data) {
        guard let record=try? JSONSerialization.jsonObject(with:data) as? [String:Any], record["version"] as? Int == 1 else {
            message="保存的登录无法读取，请重新登录。"; return
        }
        rememberedCredentials=nil
        if let credentials=record["credentials"] as? [String:String],
           let user=credentials["username"], !user.isEmpty, user.count <= 320,
           let pass=credentials["password"], !pass.isEmpty, pass.count <= 1024 {
            rememberedCredentials=credentials; username=user
        }
        if let session=record["session"] as? [[String:Any]], !session.isEmpty {
            restoringSession=true; state="signing_in"
            var command:[String:Any] = ["action":"login","session":session,"remember_login":true,"auto_checkin":autoCheckin]
            if let credentials=rememberedCredentials {
                command["recovery_username"]=credentials["username"]
                command["recovery_password"]=credentials["password"]
            }
            send(command)
        } else { retrySavedCredentials() }
    }
    func retrySavedCredentials() {
        guard rememberLogin, !isPersonal, !terminating, !credentialFallbackAttempted,
              let credentials=rememberedCredentials else {
            message="登录已失效，请重新登录。"; return
        }
        credentialFallbackAttempted=true; state="signing_in"
        message="会话已失效，正在用本机保存的账号密码尝试登录一次…"
        send(["action":"login","username":credentials["username"] ?? "","password":credentials["password"] ?? "",
              "remember_login":true,"auto_checkin":autoCheckin])
    }
    func start() {
        guard invitationActive else { showInvitation=true; return }
        guard requireEmail() else { return }
        guard canStart, let minutes=Double(minutesText.trimmingCharacters(in:.whitespacesAndNewlines)),
              let cap=Int(uploadLimitText.trimmingCharacters(in:.whitespacesAndNewlines)) else { return }
        state="running"; started=Date(); stopped=nil; message=""; runAttempts=0
        // Clicking Start authorizes only this bounded run; login never starts uploads.
        var command:[String:Any] = ["action":"start","hours":minutes/60,"max_uploads":cap,"allow_upload":true,"require_contact_email":true,"unverified_sharing":allowUnverifiedSharing]
        if rememberLogin, let credentials=rememberedCredentials,
           let user=credentials["username"], let pass=credentials["password"], !user.isEmpty, !pass.isEmpty {
            // Private engine pipe only; the worker removes both fields before logging.
            command["recovery_username"]=user
            command["recovery_password"]=pass
        }
        send(command)
    }
    func requestSharingChange(_ enabled: Bool) {
        guard !busy else { return }
        if enabled { sharingConfirmationPending=true; showSharingWarning=true }
        else { allowUnverifiedSharing=false; sharingConfirmationPending=false; showSharingWarning=false }
    }
    func confirmSharingRisk() {
        guard !busy, sharingConfirmationPending else { return }
        allowUnverifiedSharing=true; sharingConfirmationPending=false; showSharingWarning=false
    }
    func cancelSharingRisk() { sharingConfirmationPending=false; showSharingWarning=false }
    func stop() {
        state="stopping"; message="正在结束网络请求并保存状态。上传中的操作不会被盲目重试。"
        send(["action":"stop"])
    }
    func shutdown() {
        terminating=true
        state="stopping"; message="正在安全结束后台，完成后会自动关闭窗口。"
        send(["action":"shutdown"])
    }
    func configure() {
        guard canConfigure else { return }
        guard emailValid else { message="请先填写有效的联系邮箱，API key 可不填。"; return }
        contactEmail=contactEmail.trimmingCharacters(in:.whitespacesAndNewlines)
        providerError=""
        openAlex=openAlex.trimmingCharacters(in:.whitespacesAndNewlines)
        elsevier=elsevier.trimmingCharacters(in:.whitespacesAndNewlines)
        coreAPI=coreAPI.trimmingCharacters(in:.whitespacesAndNewlines)
        semanticScholarAPI=semanticScholarAPI.trimmingCharacters(in:.whitespacesAndNewlines)
        guard [openAlex,elsevier,coreAPI,semanticScholarAPI].allSatisfy({ $0.count <= 2048 && !$0.contains("\n") && !$0.contains("\r") }) else {
            providerError="API key 格式无效，请检查后重试。"; return
        }
        let command=providerCommand
        if rememberProviders {
            guard let data=try? JSONSerialization.data(withJSONObject:command), saveProviderData(data) else {
                providerError="本机配置保存失败，请检查文件权限，或取消记住配置。"; return
            }
        } else if !clearProviderData() {
            providerError="未能移除已保存配置，请检查本机文件权限后重试。"; return
        }
        if !CommandLine.arguments.contains("--self-test") { UserDefaults.standard.set(rememberProviders,forKey:"rememberProviders") }
        providerPeer?.contactEmail=contactEmail; providerPeer?.openAlex=openAlex; providerPeer?.elsevier=elsevier
        providerPeer?.coreAPI=coreAPI
        providerPeer?.semanticScholarAPI=semanticScholarAPI
        providerPeer?.rememberProviders=rememberProviders
        send(command)
        providerPeer?.send(command)
    }
    var providerCommand: [String:String] {
        ["action":"configure","SCANSCI_EMAIL":contactEmail,"OPENALEX_API_KEY":openAlex,"ELSEVIER_API_KEY":elsevier,"CORE_API_KEY":coreAPI,"SEMANTIC_SCHOLAR_API_KEY":semanticScholarAPI]
    }
    func applyRestoredProvidersIfIdle() {
        if seenHello && providerRestorePending && !busy &&
           (state == "ready" || (state == "signed_out" && (isPersonal || !rememberLogin || restoreAttempted))) {
            providerRestorePending=false; send(providerCommand)
        }
    }
    func restoreProviders(_ data: Data) -> Bool {
        guard let values=try? JSONSerialization.jsonObject(with:data) as? [String:String],
              let email=values["SCANSCI_EMAIL"],
              email.range(of:"^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$",options:.regularExpression) != nil,
              values.values.allSatisfy({ $0.count <= 2048 && !$0.contains("\n") && !$0.contains("\r") }) else { return false }
        contactEmail=email; openAlex=values["OPENALEX_API_KEY"] ?? ""; elsevier=values["ELSEVIER_API_KEY"] ?? ""
        coreAPI=values["CORE_API_KEY"] ?? ""
        semanticScholarAPI=values["SEMANTIC_SCHOLAR_API_KEY"] ?? ""
        rememberProviders=true; providerRestorePending=true
        return true
    }
    func download() {
        guard destinationMode == "zotero" || requireEmail() else { return }
        guard canDownload else { return }
        downloadPath=""; downloadTitle=""; zoteroResult=""; zoteroRecoveryPath=""; message=""; downloadPhase="正在准备检索…"; state="downloading"
        send(["action":"personal_download","doi":downloadDOI,"destination":downloadDirectory,"require_contact_email":true,
              "destination_mode":destinationMode,"zotero_target":zoteroTarget,"zotero_collection":zoteroCollectionKey])
    }
    var zoteroCollectionKey: String { zoteroTargets.first { $0["id"] == zoteroTarget }?["key"] ?? "" }
    func connectZotero() {
        if CommandLine.arguments.contains("--self-test") { return }
        guard !busy && !zoteroConnecting && engineRunning else { return }
        zoteroAppPath=NSWorkspace.shared.urlForApplication(withBundleIdentifier:"org.zotero.zotero")?.path ?? ""
        zoteroConnecting=true; zoteroStatus="正在连接 Zotero…"
        send(["action":"zotero_probe"])
    }
    func openZotero() {
        guard let url=NSWorkspace.shared.urlForApplication(withBundleIdentifier:"org.zotero.zotero") else {
            zoteroStatus="未找到 Zotero，请先安装桌面版。"; return
        }
        NSWorkspace.shared.openApplication(at:url, configuration:NSWorkspace.OpenConfiguration()) { _, _ in
            DispatchQueue.main.asyncAfter(deadline:.now()+2) { self.connectZotero() }
        }
    }
    func requestDownload(from source: AppModel) {
        guard source.destinationMode == "zotero" || requireEmail() else { return }
        guard (!busy || ["running","recovering"].contains(state)), loggedIn, let reward=Int(source.requestReward),
              let cap=Int(source.requestCap), let wait=Double(source.requestWait) else { return }
        source.downloadPath=""; source.downloadTitle=""; source.zoteroResult=""; source.zoteroRecoveryPath=""; source.requestID=""; source.requestReserved=0
        source.message=""; source.downloadPhase="等待账号安全交接…"; source.state="downloading"
        send(["action":"queue_request","doi":source.downloadDOI,"destination":source.downloadDirectory,
              "destination_mode":source.destinationMode,"zotero_target":source.zoteroTarget,"zotero_collection":source.zoteroCollectionKey,
              "enable_request":true,"reward":reward,"point_cap":cap,"wait_minutes":wait,"fast":source.requestFast,"auto_reward":source.requestAutoReward,"require_contact_email":true])
    }
    func submitLibrary(from source:AppModel) {
        guard (source.destinationMode == "zotero" || requireEmail()), let reward=Int(source.requestReward), let cap=Int(source.requestCap),
              let total=Int(source.batchCap), let wait=Double(source.requestWait) else { return }
        source.librarySubmitting=true; source.message=""; source.zoteroFallbackAvailable=false
        send(["action":"library_submit","dois":source.downloadDOI,"destination":source.downloadDirectory,
              "destination_mode":source.destinationMode,"zotero_collection":source.zoteroCollectionKey,
              "enable_request":source.enableRequest,"reward":reward,"point_cap":cap,"batch_cap":source.doiCount > 1 ? total : cap,
              "wait_minutes":wait,"fast":source.requestFast,"auto_reward":source.requestAutoReward])
    }
    static func submissionSummary(_ object:[String:Any])->String {
        let count=(object["task_ids"] as? [String] ?? []).count
        var parts=[ProductContract.label("batch_submitted").replacingOccurrences(of:"{count}",with:String(count))]
        for rejected in (object["rejected_inputs"] as? [[String:Any]] ?? []).prefix(100) {
            guard let number=rejected["number"] as? Int, number > 0 else { continue }
            let reason=reasonLabel(rejected["reason"] as? String ?? "batch_input_invalid")
            parts.append(ProductContract.label("batch_rejected")
                .replacingOccurrences(of:"{number}",with:String(number))
                .replacingOccurrences(of:"{reason}",with:reason))
        }
        return parts.joined(separator:"\n")
    }
    func chooseLocalDownloadFallback() {
        guard zoteroFallbackAvailable, !busy, !librarySubmitting else { return }
        destinationMode="local"; zoteroFallbackAvailable=false
        message=ProductContract.label("local_fallback_notice")
        downloadPhase=message
    }
    static func normalizedDOI(_ value:String)->String {
        value.trimmingCharacters(in:.whitespacesAndNewlines).lowercased()
            .replacingOccurrences(of:"^https?://(?:dx\\.)?doi\\.org/",with:"",options:.regularExpression)
    }
    var doiTokens: Set<String> { Set(downloadDOI.components(separatedBy:CharacterSet.whitespacesAndNewlines.union(CharacterSet(charactersIn:",;，；"))).filter { !$0.isEmpty }.map(Self.normalizedDOI)) }
    var doiCount: Int { doiTokens.count }
    func searchTitles() {
        let query=titleQuery.trimmingCharacters(in:.whitespacesAndNewlines)
        guard !titleSearching, (3...300).contains(query.count), state != "engine_exited" else { return }
        titleSearching=true; titleRequestID=UUID().uuidString
        titleResults=[]; titleSearchMessage="正在检索题名，不影响已排队的下载…"
        titleResultsExpanded=true
        let ident=titleRequestID
        // The account engine owns the shared host quotas for library downloads.
        (isPersonal ? (providerPeer ?? self) : self).send(["action":"title_search","request_id":ident,"query":query])
        DispatchQueue.main.asyncAfter(deadline:.now()+14) { [weak self] in
            guard let self, self.titleRequestID == ident, self.titleSearching else { return }
            self.titleSearching=false; self.titleRequestID=""
            self.titleSearchMessage="题名检索超时，已结束本次等待。可重试；下载队列不受影响。"
        }
    }
    func addTitleDOI(_ doi:String) {
        let value=Self.normalizedDOI(doi)
        guard value.range(of:"^10\\.\\d{4,9}/\\S+$",options:.regularExpression) != nil else { return }
        if doiTokens.contains(value) { titleSearchMessage="该 DOI 已在输入框中。"; return }
        guard doiCount < 30, !librarySubmitting else { titleSearchMessage="本批最多 30 篇；请先提交当前 DOI。"; return }
        downloadDOI += (downloadDOI.isEmpty || downloadDOI.hasSuffix("\n") ? "" : "\n") + value
        titleSearchMessage="已添加到 DOI 框；可继续搜索，最后点击“加入检索队列”。"
    }
    func configureAI(from source:AppModel) {
        if !aiEnabled { send(["action":"mcp_config","enabled":false]); return }
        guard let reward=Int(source.requestReward), let cap=Int(source.requestCap),
              let total=Int(source.batchCap), let wait=Double(source.requestWait),
              10 <= reward, reward <= cap, cap <= 120, (10...10000).contains(total),
              wait.isFinite, wait > 0, wait <= 1440 else {
            aiEnabled=false; send(["action":"mcp_config","enabled":false])
            source.message="求助设置无效，AI 连接已关闭；修正后可重新开启。"; return
        }
        send(["action":"mcp_config","enabled":true,"request_settings":[
            "enable_request":source.enableRequest,"reward":reward,"point_cap":cap,"batch_cap":total,
            "wait_minutes":wait,"fast":source.requestFast,"auto_reward":source.requestAutoReward]])
    }
    func showZoteroExtension() {
        if let file=Bundle.main.resourceURL?.appendingPathComponent("wenxianqiao-zotero.xpi") {
            NSWorkspace.shared.activateFileViewerSelecting([file])
        }
    }
    func copyMCPCommand() {
        guard let executable=Bundle.main.resourceURL?.appendingPathComponent("engine/helper-engine").path else { return }
        let config:[String:Any] = ["mcpServers":["wenxianqiao":["command":executable,"args":["mcp",dataRoot.appendingPathComponent("control.sock").path]]]]
        if let data=try? JSONSerialization.data(withJSONObject:config,options:[.prettyPrinted,.sortedKeys]), let text=String(data:data,encoding:.utf8) {
            NSPasteboard.general.clearContents(); NSPasteboard.general.setString(text,forType:.string)
        }
    }
    func chooseDownloadDirectory() {
        let panel=NSOpenPanel()
        panel.canChooseDirectories=true; panel.canChooseFiles=false; panel.allowsMultipleSelection=false
        panel.canCreateDirectories=true; panel.prompt="选择保存目录"
        panel.directoryURL=URL(fileURLWithPath:downloadDirectory)
        if panel.runModal() == .OK, let url=panel.url { downloadDirectory=url.path }
    }
    func reconcile() { reconcile(requestID:nil) }
    func reconcile(requestID:String?) {
        guard canReconcile else { return }
        if let requestID, requestID.range(of:"^[A-Za-z0-9]{1,40}$",options:.regularExpression) == nil {
            message="无法核对：求助编号无效。"; return
        }
        state="checking_uploads"; message="只查询网站记录，不上传文件。"
        var command:[String:Any]=["action":"reconcile"]
        if let requestID { command["request_id"]=requestID }
        send(command)
    }
    func requireEmail() -> Bool {
        if emailValid { return true }
        message="无法启动：请先配置联系邮箱，两个 API key 可选填。"
        showSettings=true; return false
    }
    func rememberChanged() {
        if CommandLine.arguments.contains("--self-test") { return }
        UserDefaults.standard.set(rememberLogin,forKey:"rememberLogin")
        if rememberLogin && loggedIn { send(["action":"save_session"]) }
        if !rememberLogin {
            pendingCredentials=nil; rememberedCredentials=nil; credentialFallbackPending=false
            if !SessionVault.clear() { message="本机已保存登录未能清除，请检查文件权限。" }
        }
    }
    func logout() {
        restoreAttempted=true; rememberLogin=false; rememberChanged()
        send(["action":"logout"])
    }
}

// Measure content before allocating spare height: account rows/errors may change
// at runtime. No fixed bottom spacer or scrolling sidebar is needed.
struct SidebarColumn: Layout {
    var gap: CGFloat
    // Synthetic self-tests only. Never collect account content or user screenshots.
    static var testFrames: [CGRect] = []
    static var testBounds: CGRect = .zero
    static func spacing(height:CGFloat,content:CGFloat,count:Int,minimum:CGFloat)->CGFloat {
        max(0,max(minimum,(height-content)/CGFloat(max(1,count-1))))
    }
    func sizeThatFits(proposal:ProposedViewSize,subviews:Subviews,cache:inout ()) -> CGSize {
        let width=proposal.width ?? 268
        let content=subviews.reduce(CGFloat.zero) { $0 + $1.sizeThatFits(ProposedViewSize(width:width,height:nil)).height }
        return CGSize(width:width,height:max(proposal.height ?? 0,content+gap*CGFloat(max(0,subviews.count-1))))
    }
    func placeSubviews(in bounds:CGRect,proposal:ProposedViewSize,subviews:Subviews,cache:inout ()) {
        let sizes=subviews.map { $0.sizeThatFits(ProposedViewSize(width:bounds.width,height:nil)) }
        let spacing=Self.spacing(height:bounds.height,content:sizes.reduce(0) { $0+$1.height },count:subviews.count,minimum:gap)
        var y=bounds.minY
        var frames: [CGRect] = []
        for (view,size) in zip(subviews,sizes) {
            view.place(at:CGPoint(x:bounds.minX,y:y),anchor:.topLeading,
                       proposal:ProposedViewSize(width:bounds.width,height:size.height))
            frames.append(CGRect(x:bounds.minX,y:y,width:bounds.width,height:size.height))
            y += size.height+spacing
        }
        if CommandLine.arguments.contains("--self-test") {
            Self.testFrames=frames; Self.testBounds=bounds
        }
    }
}

// One measured four-column grid is shared by both workbenches. A missing
// primary action still owns its cell, so later columns never drift sideways.
struct TaskColumnsLayout: Layout {
    let identifier:String
    var header=false
    static var testFrames:[String:[CGRect]]=[:]
    static var specification:[String:Any] {
        (ProductContract.data["layout"] as! [String:Any])["task_columns"] as! [String:Any]
    }
    static func number(_ key:String)->CGFloat { CGFloat((specification[key] as! NSNumber).doubleValue) }
    static func label(_ key:String)->String { specification[key] as! String }
    static var gap:CGFloat { number("gap") }
    static var lineLimit:Int { specification["title_line_limit"] as! Int }
    static func widths(_ total:CGFloat)->[CGFloat] {
        let fixed=[number("status_width"),number("action_width"),number("details_width")]
        return [max(0,total-fixed.reduce(0,+)-3*gap)]+fixed
    }
    func sizeThatFits(proposal:ProposedViewSize,subviews:Subviews,cache:inout ())->CGSize {
        let width=proposal.width ?? 700
        let sizes=zip(subviews,Self.widths(width)).map { view,cell in
            view.sizeThatFits(ProposedViewSize(width:cell,height:nil))
        }
        return CGSize(width:width,height:max(header ? 28 : Self.number("row_min_height"),
            (sizes.map(\.height).max() ?? 0)+(header ? 4 : 16)))
    }
    func placeSubviews(in bounds:CGRect,proposal:ProposedViewSize,subviews:Subviews,cache:inout ()) {
        var x=bounds.minX
        var frames:[CGRect]=[]
        for (view,width) in zip(subviews,Self.widths(bounds.width)) {
            let size=view.sizeThatFits(ProposedViewSize(width:width,height:nil))
            let frame=CGRect(x:x,y:bounds.midY-size.height/2,width:width,height:size.height)
            view.place(at:frame.origin,anchor:.topLeading,proposal:ProposedViewSize(width:width,height:size.height))
            frames.append(frame)
            x += width+Self.gap
        }
        if CommandLine.arguments.contains("--self-test") { Self.testFrames[identifier]=frames }
    }
}

struct TaskColumnsHeader:View {
    let identifier:String
    var body:some View {
        TaskColumnsLayout(identifier:identifier,header:true) {
            Text(TaskColumnsLayout.label("title_label")).frame(maxWidth:.infinity,alignment:.leading)
            Text(TaskColumnsLayout.label("status_label")).frame(maxWidth:.infinity,alignment:.leading)
            Text(TaskColumnsLayout.label("action_label")).frame(maxWidth:.infinity,alignment:.leading)
            Text(TaskColumnsLayout.label("details_label")).frame(maxWidth:.infinity,alignment:.leading)
        }.font(.system(size:12,weight:.medium)).foregroundStyle(Theme.muted)
        .accessibilityIdentifier(identifier)
    }
}

struct ContentView: View {
    @ObservedObject var model: AppModel
    @ObservedObject var personalModel: AppModel
    @AppStorage("appearanceMode") private var appearanceMode="system"
    var appearance: ColorScheme? {
        let value=ProcessInfo.processInfo.environment["HELPER_TEST_THEME"] ?? appearanceMode
        return value == "dark" ? .dark : value == "light" ? .light : nil
    }
    @State private var logExpanded=ProcessInfo.processInfo.environment["HELPER_TEST_SCENE"]?.hasPrefix("logs-") == true
    @AppStorage("sidebarVisible") private var sidebarVisible=true
    @AppStorage("sidebarWidth") private var sidebarWidth=268.0
    @AppStorage("runtimeLogHeight") private var logHeight=180.0
    @State private var sidebarDragStart: Double?
    @State private var logDragStart: Double?
    @State private var showDetails=false
    @State private var followLogs=true
    @State private var searchText=""
    @State private var selectedHelpJob:Job?
    var sidebarShown: Bool {
        if let scene=ProcessInfo.processInfo.environment["HELPER_TEST_SCENE"] { return !scene.hasPrefix("sidebar-hidden") }
        return sidebarVisible
    }
    var effectiveSidebarWidth: Double { ProcessInfo.processInfo.environment["HELPER_TEST_SCENE"] == "sidebar-wide" ? 400 : sidebarWidth }
    var filteredJobs: [Job] {
        let query=searchText.trimmingCharacters(in:.whitespacesAndNewlines)
        return query.isEmpty ? model.jobs : model.jobs.filter { ($0.title+" "+$0.doi+" "+$0.id).localizedCaseInsensitiveContains(query) }
    }
    var visibleLogs: [LogLine] { showDetails ? model.logs : model.logs.filter { !$0.detailOnly } }
    var body: some View {
        GeometryReader { geometry in
        HStack(spacing:0) {
            if sidebarShown {
                sidebar.frame(width:LayoutBounds.sidebar(effectiveSidebarWidth,total:geometry.size.width))
                Rectangle().fill(Theme.muted.opacity(0.15)).frame(width:6).contentShape(Rectangle())
                    .help("拖动调整侧边栏宽度")
                    .onHover { hovering in (hovering ? NSCursor.resizeLeftRight : NSCursor.arrow).set() }
                    .accessibilityLabel("侧边栏宽度").accessibilityIdentifier("sidebar-resizer")
                    .accessibilityAdjustableAction { direction in
                        sidebarWidth=LayoutBounds.sidebar(sidebarWidth + (direction == .increment ? 20 : -20),total:geometry.size.width)
                    }
                    .gesture(DragGesture(minimumDistance:0,coordinateSpace:.global).onChanged { value in
                        if sidebarDragStart == nil { sidebarDragStart=LayoutBounds.sidebar(sidebarWidth,total:geometry.size.width) }
                        sidebarWidth=LayoutBounds.sidebar(sidebarDragStart! + value.translation.width,total:geometry.size.width)
                    }.onEnded { _ in sidebarDragStart=nil })
            }
            VStack(spacing:0) {
            if !sidebarShown {
                workspaceControls.padding(.horizontal,24).padding(.vertical,12)
                Divider()
            }
            if model.showingRequest {
                PersonalDownloadView(model:personalModel,accountModel:model,embedded:true)
                    .frame(maxWidth:.infinity,maxHeight:.infinity)
            } else {
            VStack(alignment:.leading, spacing:0) {
                header.padding(24)
                HStack {
                    Text("处理记录").font(.headline)
                    Spacer()
                    Text("累计已上传 \(model.counts["uploaded", default:0]) · 本轮尝试 \(model.runAttempts)").font(.callout).foregroundStyle(Theme.muted)
                }.padding(.horizontal,24).padding(.bottom,12)
                TextField("搜索最近 100 条记录：题名、DOI 或编号",text:$searchText)
                    .textFieldStyle(.roundedBorder).accessibilityIdentifier("record-search")
                    .padding(.horizontal,24).padding(.bottom,12)
                ZStack {
                if model.jobs.isEmpty {
                    VStack(spacing:12) {
                        Image(systemName:"doc.text.magnifyingglass").font(.system(size:32)).foregroundStyle(.secondary)
                        Text("还没有处理记录").font(.headline)
                        Text("登录后启动一轮任务。核验文献身份与完整性，\n按本轮许可设置决定是否上传。")
                            .multilineTextAlignment(.center).foregroundStyle(Theme.muted)
                    }.frame(maxWidth:.infinity,maxHeight:.infinity)
                } else {
                    ScrollView {
                        LazyVStack(alignment:.leading,spacing:0) {
                            TaskColumnsHeader(identifier:"help-columns-header")
                            Divider()
                            ForEach(filteredJobs) { job in
                                TaskColumnsLayout(identifier:"help-columns-"+job.id) {
                                    Text(job.title.isEmpty ? job.id : job.title).font(.callout.weight(.semibold))
                                        .lineLimit(TaskColumnsLayout.lineLimit).frame(maxWidth:.infinity,alignment:.leading).help(job.title)
                                    Text(job.state == "ready" ? "待上传" : stateLabel(job.state)).font(.callout)
                                        .lineLimit(2).frame(maxWidth:.infinity,alignment:.leading)
                                    Group {
                                        if ["posting_uncertain","submitted_unconfirmed","upload_quarantined"].contains(job.state) {
                                            Button { model.reconcile(requestID:job.id) } label: {
                                                Text(workspaceLabel("upload_reconcile","核对上传结果")).frame(maxWidth:.infinity)
                                            }.disabled(!model.canReconcile)
                                        } else if let url=URL(string:"https://www.ablesci.com/assist/detail?id=\(job.id)") {
                                            Link("查看求助",destination:url)
                                        } else { Color.clear.frame(height:1) }
                                    }.frame(maxWidth:.infinity,alignment:.leading)
                                    Button { selectedHelpJob=job } label: {
                                        Text(workspaceLabel("task_details","查看详情")).frame(maxWidth:.infinity)
                                    }
                                }.accessibilityIdentifier("help-columns-"+job.id)
                                Divider()
                            }
                        }.padding(.horizontal,24)
                    }.accessibilityIdentifier("jobs-table")
                }
                }.frame(maxWidth:.infinity,maxHeight:.infinity)
                .overlay { UploadConfettiView(serial:model.celebrationSerial) }
                .clipped()
                Divider()
                if logExpanded {
                    Capsule().fill(Theme.muted.opacity(0.45)).frame(width:32,height:3)
                        .frame(maxWidth:.infinity).frame(height:9).contentShape(Rectangle())
                        .help("拖动上边缘调整日志高度")
                        .onHover { hovering in (hovering ? NSCursor.resizeUpDown : NSCursor.arrow).set() }
                        .accessibilityLabel("实时日志高度").accessibilityIdentifier("log-resizer")
                        .accessibilityAdjustableAction { direction in
                            logHeight=LayoutBounds.log(logHeight + (direction == .increment ? 20 : -20),total:geometry.size.height)
                        }
                        .gesture(DragGesture(minimumDistance:0,coordinateSpace:.global).onChanged { value in
                            if logDragStart == nil { logDragStart=LayoutBounds.log(logHeight,total:geometry.size.height) }
                            logHeight=LayoutBounds.log(logDragStart! - value.translation.height,total:geometry.size.height)
                        }.onEnded { _ in logDragStart=nil })
                }
                DisclosureGroup(isExpanded:$logExpanded) {
                    HStack(spacing:20) {
                        Toggle("网络明细",isOn:$showDetails)
                        Toggle("自动跟随",isOn:$followLogs)
                        Spacer()
                        Text("最近 300 条").foregroundStyle(Theme.muted)
                    }.toggleStyle(.checkbox).font(.system(size:12)).padding(.top,8)
                    ScrollViewReader { reader in
                        ScrollView {
                            LazyVStack(alignment:.leading,spacing:10) {
                                ForEach(visibleLogs) { line in
                                    HStack(alignment:.top,spacing:10) {
                                        Text(line.time,style:.time).font(.system(size:12,design:.monospaced)).foregroundStyle(Theme.muted).frame(width:78,alignment:.leading)
                                        Text(showDetails ? line.technicalText ?? line.text : line.text).textSelection(.enabled).frame(maxWidth:.infinity,alignment:.leading)
                                    }.font(.system(size:13)).id(line.id)
                                }
                            }.padding(.vertical,8)
                        }.frame(height:LayoutBounds.log(ProcessInfo.processInfo.environment["HELPER_TEST_SCENE"] == "logs-tall" ? 420 : logHeight,total:geometry.size.height))
                        .onChange(of:visibleLogs.last?.id) { _, id in if followLogs, let id { reader.scrollTo(id,anchor:.bottom) } }
                    }
                } label: { Text("实时日志").font(.headline) }
                .padding(16).accessibilityIdentifier("runtime-log")
            }.frame(minWidth:550)
            }
            }
        }
        }
        .frame(minWidth:ProductContract.minimum[0],minHeight:ProductContract.minimum[1])
        .background(Theme.canvas).tint(Theme.actionInk)
        .onChange(of:[model.minutesText,model.uploadLimitText,String(model.autoCheckin)]) { _,_ in model.savePreferences() }
        .preferredColorScheme(appearance)
        .sheet(isPresented:$model.showSettings) { ProviderSettingsView(model:model) }
        .sheet(isPresented:$model.showInvitation) { InvitationView(model:model) }
        .sheet(item:$selectedHelpJob) { job in HelpTaskDetails(job:job,model:model) }
        .alert("允许上传未核查许可文件？",isPresented:$model.showSharingWarning) {
            Button("取消",role:.cancel) { model.cancelSharingRisk() }
            Button("我已了解并承担风险，开启") { model.confirmSharingRisk() }
        } message: {
            Text("开启后，程序将跳过分享许可查询，可能上传尚未确认获得分享授权的PDF。能够下载不代表可以再次分享。请自行确认分享行为符合适用许可和平台要求，并承担相应责任与风险。\n\n仍核验文献身份、完整性与可读性；身份无法确认时不上传。此设置仅在当前会话有效，重启后恢复关闭。")
        }
    }
    func pointsRow(_ title:String,value:Int?,field:String) -> some View {
        HStack {
            Text(title); Spacer()
            Text(value.map(String.init) ?? "暂未获取").monospacedDigit()
            if model.pointsFailures.contains(field) { Image(systemName:"exclamationmark.circle").help("更新失败；已有数字为上次读取值。") }
        }.help(model.pointsTimes[field].map { "上次更新：" + $0.formatted(date:.omitted,time:.standard) } ?? "等待网站数据；无法核实不会填0。")
    }
    var sidebar: some View {
        GeometryReader { geometry in
            let rowGap: CGFloat = geometry.size.height >= 900 ? 16 : geometry.size.height >= 800 ? 12 : 10
            SidebarColumn(gap:8) {
                HStack(spacing:10) {
                    Image(nsImage:BrandArtwork.image).resizable().interpolation(.high).scaledToFit()
                        .frame(width:40,height:40).accessibilityHidden(true)
                    Text("文献桥").font(.title3.bold())
                    Spacer(minLength:8)
                    sidebarToggle
                }.padding(.top,6)
                Divider()
                VStack(alignment:.leading,spacing:rowGap) {
                    Text("科研通账号").font(.headline)
                    if model.loggedIn {
                        Label(model.account,systemImage:"person.crop.circle.badge.checkmark")
                        VStack(spacing:8) {
                            pointsRow("现有积分",value:model.currentPoints,field:"current")
                            if model.pendingPoints != nil && !model.pointsFailures.contains("pending") {
                                pointsRow("待审核积分",value:model.pendingPoints,field:"pending")
                                    .help("待审核奖励不保证到账。")
                                HStack { Text("预计总积分"); Spacer(); Text(model.currentPoints.flatMap { a in model.pendingPoints.map { String(a+$0) } } ?? "暂未获取").monospacedDigit() }
                            }
                        }.font(.callout)
                    } else {
                        TextField("邮箱或用户名",text:$model.username,prompt:Text("邮箱或用户名").foregroundStyle(Theme.muted)).textContentType(.username)
                            .accessibilityLabel("科研通账号").accessibilityIdentifier("username")
                        SecureField("密码",text:$model.password,prompt:Text("密码").foregroundStyle(Theme.muted)).textContentType(.password)
                            .accessibilityIdentifier("password").onSubmit { model.login() }
                        Button(action:model.login) {
                            HStack { if model.state == "signing_in" { ProgressView().controlSize(.small) }; Text("登录科研通") }
                                .frame(maxWidth:.infinity)
                        }.buttonStyle(WarmPrimaryButtonStyle())
                            .disabled(!model.canLogin).accessibilityIdentifier("login-button")
                    }
                    HStack {
                        if model.loggedIn || model.state == "reconnect_wait" { Button("退出登录",action:model.logout).tint(.primary).disabled(model.busy) }
                        Spacer(minLength:4)
                        Toggle("记住登录",isOn:$model.rememberLogin).disabled(model.busy)
                        .onChange(of:model.rememberLogin) { _,_ in model.rememberChanged() }
                        .help("在本机保存账号、密码和会话，不使用钥匙串。会话失效时尝试登录一次；取消勾选或退出登录会清除。本机加密密钥也在本机，同一账户下的程序仍可能读取。")
                    }
                }.textFieldStyle(.roundedBorder)
                Divider()
                VStack(alignment:.leading,spacing:rowGap) {
                    HStack {
                        Toggle("自动签到",isOn:$model.autoCheckin)
                        .onChange(of:model.autoCheckin) { _, value in model.send(["action":"auto_checkin","enabled":value]) }
                        .accessibilityIdentifier("auto-checkin")
                        Spacer()
                        if !model.checkinStatus.isEmpty {
                            Image(systemName:["checked_in","already_checked_in"].contains(model.checkinStatus) ? "checkmark.circle.fill" : model.checkinStatus == "checking" ? "clock" : "info.circle")
                                .foregroundStyle(Theme.muted).accessibilityLabel(model.checkinMessage)
                        }
                    }.help(model.checkinMessage + "。每日北京时间08:00检查；保持运行和登录，唤醒后补查。")
                    Text("本轮任务").font(.headline).padding(.top,6)
                    Toggle("允许上传未核查许可文件",isOn:Binding(
                        get:{model.allowUnverifiedSharing},set:{model.requestSharingChange($0)}))
                        .font(.callout).disabled(model.busy)
                        .accessibilityIdentifier("unverified-sharing-toggle")
                    HStack {
                        Text("运行时长")
                        AdjustableNumberControl(text:$model.minutesText,label:"运行时长，分钟",identifier:"duration-input",maximum:10080,fallback:Double(ProductContract.integer("help_minutes")),integer:false)
                        Text("分钟").foregroundStyle(Theme.muted)
                    }.textFieldStyle(.roundedBorder).disabled(model.busy)
                    HStack {
                        Text("上传上限")
                        AdjustableNumberControl(text:$model.uploadLimitText,label:"最多新增上传次数",identifier:"upload-limit-input",maximum:10000,fallback:Double(ProductContract.integer("upload_cap")),integer:true)
                        Text("次　").foregroundStyle(Theme.muted)
                    }.textFieldStyle(.roundedBorder).disabled(model.busy)
                    if let error=model.inputError {
                        Label(error,systemImage:"exclamationmark.circle").font(.caption)
                            .fixedSize(horizontal:false,vertical:true)
                    }
                    if model.runActive || model.state == "signing_in" {
                        Button(action:model.stop) { Label("安全停止",systemImage:"stop.fill").frame(maxWidth:.infinity) }
                            .buttonStyle(.bordered).disabled(model.state == "stopping").accessibilityIdentifier("stop-button")
                    } else {
                        Button(action:model.start) { Label("启动应助",systemImage:"play.fill").frame(maxWidth:.infinity) }
                            .buttonStyle(WarmPrimaryButtonStyle())
                            .disabled(!model.canStart).accessibilityIdentifier("start-button")
                            .help("点击即授权按填写的时长和次数自动上传；结果不明也占次数。")
                    }
                }
                Divider()
                VStack(alignment:.leading,spacing:rowGap) {
                if model.loggedIn {
                    Button(workspaceLabel("upload_reconcile","核对上传结果"),action:model.reconcile).tint(.primary)
                        .disabled(model.busy).accessibilityIdentifier("reconcile-button")
                }
                navigationButton("应助工作台",icon:"arrow.up.doc",request:false)
                    .accessibilityIdentifier("help-workbench-button")
                navigationButton("求助工作台",icon:"arrow.down.doc",request:true)
                    .accessibilityIdentifier("personal-download-button")
                }
                Divider()
                VStack(alignment:.leading,spacing:rowGap) {
                HStack(spacing:6) {
                    Button { model.showSettings=true } label: {
                        Label(ProductContract.label("provider_settings"),systemImage:"slider.horizontal.3")
                            .frame(maxWidth:.infinity,alignment:.leading).padding(.vertical,4)
                    }.tint(.primary).disabled(!model.canConfigure)
                        .accessibilityIdentifier("configure-button")
                    Button(model.invitationActive ? "已激活" : "邀请码") { model.showInvitation=true }
                        .tint(Theme.actionInk)
                        .accessibilityIdentifier("invitation-button")
                }
                Picker("外观",selection:$appearanceMode) {
                    Text("跟随系统").tag("system")
                    Text("浅色").tag("light")
                    Text("深色").tag("dark")
                }.pickerStyle(.menu).accessibilityIdentifier("appearance-picker")
                }
                Text(AppVersion.label).font(.caption).foregroundStyle(Theme.sideMuted)
                    .textSelection(.enabled)
                    .help("当前运行的安装版本；此标识不代表已联网检查更新。")
                    .accessibilityIdentifier("app-version")
            }.padding(16)
        .frame(maxHeight:.infinity,alignment:.top)
        .foregroundStyle(Theme.sideInk)
        .background(Theme.sidebar)
        }
    }
    func navigationButton(_ title:String, icon:String, request:Bool) -> some View {
        Button { model.showingRequest=request } label: {
            HStack {
                Label(title,systemImage:icon)
                Spacer()
                if model.showingRequest == request { Image(systemName:"checkmark").font(.caption.bold()) }
            }.frame(maxWidth:.infinity,alignment:.leading).padding(.horizontal,10).padding(.vertical,8)
                .background(model.showingRequest == request ? Theme.sideSelection : Color.clear)
                .cornerRadius(6)
        }.buttonStyle(.plain)
            .foregroundStyle(model.showingRequest == request ? Theme.sideSelectedInk : Theme.sideInk)
            .fontWeight(model.showingRequest == request ? .semibold : .regular)
            .accessibilityValue(model.showingRequest == request ? "当前工作台" : "")
            .keyboardShortcut(request ? "2" : "1",modifiers:.command)
    }
    var header: some View {
        let finished = ["ready","stopped","completed","needs_review"].contains(model.state) ? model.lastRunStatus : nil
        let detail = finished != nil ? model.lastRunReason :
            (["needs_review","engine_exited","recovering"].contains(model.state) ? model.message : "")
        return HStack(alignment:.top,spacing:24) {
            Text("应助工作台").font(.system(size:26,weight:.semibold)).fixedSize()
            Spacer(minLength:0)
            VStack(alignment:.trailing,spacing:8) {
                HStack(spacing:12) {
                    Label(stateLabel(finished ?? (model.state == "ready" ? "help_idle" : model.state)),systemImage:model.runActive ? "circle.dotted" : "circle.fill")
                        .font(.callout).fixedSize().accessibilityIdentifier("engine-state")
                    if let start=model.started {
                        TimelineView(.periodic(from:.now,by:1)) { context in
                            let duration=max(0,Int((model.stopped ?? context.date).timeIntervalSince(start)))
                            Text(String(format:"%02d:%02d:%02d", duration/3600, duration/60%60, duration%60))
                                .font(.system(.callout,design:.monospaced)).foregroundStyle(Theme.muted)
                                .help("本轮经过时间").accessibilityLabel("本轮经过时间")
                        }
                    }
                }
                if !detail.isEmpty {
                    HStack(alignment:.top,spacing:6) {
                        Image(systemName:model.state == "needs_review" ? "exclamationmark.triangle" : "info.circle")
                        Text(detail).multilineTextAlignment(.trailing).textSelection(.enabled)
                    }.font(.callout).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal:false,vertical:true)
                        .accessibilityIdentifier("status-message")
                }
            }.frame(maxWidth:440,alignment:.trailing).padding(.top,4)
        }
    }
    var sidebarToggle: some View {
            Button { sidebarVisible.toggle() } label: {
                Image(systemName:"sidebar.left").frame(width:28,height:28).contentShape(Rectangle())
            }
                .buttonStyle(.plain)
                .help(sidebarShown ? "收起侧边栏" : "展开侧边栏")
                .accessibilityLabel(sidebarShown ? "收起侧边栏" : "展开侧边栏")
                .accessibilityIdentifier("sidebar-toggle").keyboardShortcut("s",modifiers:[.command,.control])
    }
    var workspaceControls: some View {
        Group {
            if !sidebarShown {
              HStack(spacing:12) {
                sidebarToggle
                workspaceTab("应助工作台",icon:"arrow.up.doc",request:false)
                workspaceTab("求助工作台",icon:"arrow.down.doc",request:true)
                Spacer(minLength:12)
                Button { model.showSettings=true } label: { Label("配置渠道",systemImage:"slider.horizontal.3") }
                    .disabled(!model.canConfigure).accessibilityIdentifier("workspace-providers")
              }.accessibilityIdentifier("expanded-workspace-navigation")
            }
        }
    }
    func workspaceTab(_ title:String,icon:String,request:Bool) -> some View {
        Button { model.showingRequest=request } label: {
            Label(title,systemImage:icon).font(.callout.weight(model.showingRequest == request ? .semibold : .regular))
                .padding(.horizontal,12).padding(.vertical,8)
                .background(model.showingRequest == request ? Theme.accent.opacity(0.12) : Color.clear)
                .cornerRadius(6)
        }.buttonStyle(.plain).foregroundStyle(model.showingRequest == request ? Theme.actionInk : Color.primary)
            .accessibilityValue(model.showingRequest == request ? "当前工作台" : "")
            .accessibilityIdentifier(request ? "workspace-request" : "workspace-help")
            .keyboardShortcut(request ? "2" : "1",modifiers:.command)
    }
}

enum LayoutBounds {
    static func sidebar(_ value:Double,total:Double)->Double { min(max(240,value),min(400,max(240,total-556))) }
    static func log(_ value:Double,total:Double)->Double { min(max(80,value),max(80,min(420,total-440))) }
}

enum NumberAdjustment {
    static func adjusted(_ value:String, direction:Int, maximum:Double, fallback:Double, integer:Bool)->String {
        let parsed=Double(value.trimmingCharacters(in:.whitespacesAndNewlines))
        let valid=parsed.map { $0.isFinite && $0>0 && $0<=maximum && (!integer || $0.rounded()==$0) } ?? false
        let current=valid ? parsed! : fallback
        let next=min(maximum,current+Double(direction))
        // Directly entered positive fractional minutes remain valid. A minus
        // operation never turns a valid value into zero or changes a running job.
        let result=next>0 ? next : current
        return result.rounded()==result ? String(Int(result)) : String(format:"%g",result)
    }
}

struct NumberEntry: NSViewRepresentable {
    @Binding var text:String
    let label:String
    let identifier:String
    let maximum:Double
    let fallback:Double
    let integer:Bool
    @Environment(\.isEnabled) private var enabled
    func makeCoordinator()->Coordinator { Coordinator(self) }
    func makeNSView(context:Context)->NSTextField {
        let field=NSTextField(string:text)
        field.delegate=context.coordinator; field.bezelStyle = .roundedBezel
        field.font=NSFont.systemFont(ofSize:13); field.setAccessibilityLabel(label)
        field.setAccessibilityIdentifier(identifier)
        field.setContentHuggingPriority(.defaultLow,for:.horizontal)
        field.setContentCompressionResistancePriority(.defaultLow,for:.horizontal)
        return field
    }
    func updateNSView(_ field:NSTextField,context:Context) {
        context.coordinator.parent=self; field.isEnabled=enabled
        if field.stringValue != text { field.stringValue=text }
    }
    final class Coordinator:NSObject,NSTextFieldDelegate {
        var parent:NumberEntry
        init(_ parent:NumberEntry) { self.parent=parent }
        func controlTextDidChange(_ notification:Notification) {
            if let field=notification.object as? NSTextField { parent.text=field.stringValue }
        }
        func control(_ control:NSControl,textView:NSTextView,doCommandBy commandSelector:Selector)->Bool {
            let direction:Int
            if commandSelector == #selector(NSResponder.moveUp(_:)) { direction=1 }
            else if commandSelector == #selector(NSResponder.moveDown(_:)) { direction = -1 }
            else { return false }
            guard control.isEnabled else { return false }
            let value=NumberAdjustment.adjusted(parent.text,direction:direction,maximum:parent.maximum,fallback:parent.fallback,integer:parent.integer)
            parent.text=value; (control as? NSTextField)?.stringValue=value; textView.string=value
            return true
        }
    }
}

struct AdjustableNumberControl:View {
    @Binding var text:String
    let label:String
    let identifier:String
    let maximum:Double
    let fallback:Double
    let integer:Bool
    var height:CGFloat { CGFloat(ProductContract.tokens["control_height"] as? Double ?? 30) }
    func adjust(_ direction:Int) { text=NumberAdjustment.adjusted(text,direction:direction,maximum:maximum,fallback:fallback,integer:integer) }
    func button(_ direction:Int)->some View {
        let title=ProductContract.label(direction<0 ? "number_decrease" : "number_increase")
        return Button { adjust(direction) } label: {
            Text(direction<0 ? "−" : "+").font(.system(size:16,weight:.medium))
                .frame(width:28,height:height)
                .background(ProductContract.color("subtle"))
                .clipShape(RoundedRectangle(cornerRadius:CGFloat(ProductContract.tokens["corner_radius"] as? Double ?? 6)))
                .contentShape(Rectangle())
        }.buttonStyle(.plain).help(title+label)
            .accessibilityLabel(title+label).accessibilityIdentifier(identifier+(direction<0 ? "-decrease" : "-increase"))
    }
    var body:some View {
        HStack(spacing:4) {
            button(-1)
            NumberEntry(text:$text,label:label,identifier:identifier,maximum:maximum,fallback:fallback,integer:integer)
                .frame(minWidth:40).frame(height:height)
            button(1)
        }
    }
}

struct ProviderSettingsView: View {
    @ObservedObject var model: AppModel
    @State private var email = ""
    @State private var openAlex = ""
    @State private var elsevier = ""
    @State private var coreAPI = ""
    @State private var semanticScholarAPI = ""
    @State private var remember = false
    @State private var details = false
    var body: some View {
        VStack(alignment:.leading,spacing:18) {
            Text("免费渠道配置").font(.title2.bold())
            Text("联系邮箱必填，四个 API key 选填。配置在两个工作台共用。")
                .foregroundStyle(Theme.muted).fixedSize(horizontal:false,vertical:true)
            Form {
                TextField("联系邮箱（必填）",text:$email)
                SecureField("OpenAlex API key（选填）",text:$openAlex)
                SecureField("Elsevier API key（选填）",text:$elsevier)
                SecureField("CORE API key（选填）",text:$coreAPI).accessibilityIdentifier("core-api-key")
                SecureField("Semantic Scholar API key（选填）",text:$semanticScholarAPI).accessibilityIdentifier("semantic-scholar-api-key")
            }.textFieldStyle(.roundedBorder)
            Toggle("记住配置",isOn:$remember).accessibilityIdentifier("remember-providers")
            DisclosureGroup("配置详情",isExpanded:$details) {
                VStack(alignment:.leading,spacing:8) {
                    Text("CORE 补充仓储全文；查询与频率由后台管理。")
                    Link("Semantic Scholar 数据来源",destination:URL(string:"https://www.semanticscholar.org/product/api")!)
                    Text("配置仅存本机并自动恢复；取消记住并应用后清除。本机账户内的其他程序可能读取。")
                    Text("API访问权限不代表分享授权。分享许可在本轮任务中设置。")
                }.font(.callout).foregroundStyle(Theme.muted).fixedSize(horizontal:false,vertical:true)
            }
            if email.trimmingCharacters(in:.whitespacesAndNewlines).range(of:"^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$",options:.regularExpression) == nil { Text("请填写有效的联系邮箱后应用，才能启动应助或求助。")
                .font(.caption).foregroundStyle(.red) }
            if !model.providerError.isEmpty { Text(model.providerError).foregroundStyle(.red).font(.caption) }
            HStack { Spacer(); Button("取消") { model.showSettings=false }
                Button(remember ? "保存并应用" : "应用配置") {
                    model.contactEmail=email; model.openAlex=openAlex; model.elsevier=elsevier; model.rememberProviders=remember
                    model.coreAPI=coreAPI
                    model.semanticScholarAPI=semanticScholarAPI
                    model.configure()
                }.buttonStyle(WarmPrimaryButtonStyle())
                    .disabled(!model.canConfigure || email.trimmingCharacters(in:.whitespacesAndNewlines).range(of:"^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$",options:.regularExpression) == nil) }
        }.padding(28).frame(width:480)
        .onAppear { email=model.contactEmail; openAlex=model.openAlex; elsevier=model.elsevier; coreAPI=model.coreAPI; semanticScholarAPI=model.semanticScholarAPI; remember=model.rememberProviders }
    }
}

struct InvitationView: View {
    @ObservedObject var model: AppModel
    @State private var revokeID: String?
    var body: some View {
        VStack(alignment:.leading,spacing:14) {
            HStack {
                Text("邀请码与授权").font(.title2.bold())
                Spacer()
                Button("关闭") { model.showInvitation=false }
            }
            Label(model.invitationMessage,systemImage:model.invitationActive ? "checkmark.shield" : "key.horizontal")
                .foregroundStyle(model.invitationActive ? ProductContract.color("success_ink") : Theme.muted)
                .fixedSize(horizontal:false,vertical:true)
            HStack {
                TextField("输入同学发给你的邀请码",text:$model.invitationCode)
                    .textFieldStyle(.roundedBorder).accessibilityIdentifier("invitation-code")
                Button("激活本机") { model.activateInvitation() }
                    .buttonStyle(WarmPrimaryButtonStyle())
            }
            Button("立即重新核验") { model.send(["action":"invitation_status"]) }
                .font(.caption)
            Divider()
            Text("管理员发码").font(.headline)
            Text("管理员密钥只保存在本机加密存储，不随安装包分发；普通用户不需要填写。每个邀请码只绑定一台安装，且可以撤销。")
                .font(.caption).foregroundStyle(Theme.muted)
            SecureField("管理员密钥",text:$model.invitationAdminToken)
                .textFieldStyle(.roundedBorder).accessibilityIdentifier("invitation-admin-token")
            HStack {
                TextField("备注（选填）",text:$model.invitationLabel)
                    .textFieldStyle(.roundedBorder)
                TextField("有效天数",text:$model.invitationDays)
                    .textFieldStyle(.roundedBorder).frame(width:90)
                Button("生成邀请码") { model.createInvitation() }.buttonStyle(WarmPrimaryButtonStyle())
            }
            if !model.generatedInvitation.isEmpty {
                HStack {
                    Text(model.generatedInvitation).textSelection(.enabled).font(.system(.body,design:.monospaced))
                    Spacer()
                    Button("复制") { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(model.generatedInvitation,forType:.string) }
                }.padding(10).background(ProductContract.color("subtle")).cornerRadius(6)
            }
            HStack {
                Text("已生成的邀请码").font(.headline)
                Spacer()
                Button("刷新") { model.listInvitations() }
            }
            ScrollView {
                LazyVStack(alignment:.leading,spacing:8) {
                    ForEach(model.invitationEntries.indices,id:\.self) { index in
                        let row=model.invitationEntries[index]
                        let identifier=row["id"] as? String ?? ""
                        HStack {
                            VStack(alignment:.leading,spacing:3) {
                                Text((row["label"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "未命名邀请码")
                                let expired=(row["expires_at"] as? Double) ?? Double(row["expires_at"] as? Int ?? 0)
                                Text("到期：\(Date(timeIntervalSince1970:expired).formatted(date:.abbreviated,time:.omitted)) · \(row["revoked_at"] is NSNull ? (row["installation_id"] is NSNull ? "未使用" : "已激活") : "已撤销")")
                                    .font(.caption).foregroundStyle(Theme.muted)
                            }
                            Spacer()
                            if row["revoked_at"] is NSNull {
                                Button("撤销") { revokeID=identifier }.tint(.red)
                            }
                        }.padding(8).background(ProductContract.color("subtle")).cornerRadius(6)
                    }
                }
            }.frame(maxHeight:200)
            Button("忘记本机管理员密钥") {
                _=InvitationAdminVault.clear(); model.invitationAdminToken=""; model.invitationEntries=[]
            }.font(.caption)
        }.padding(24).frame(width:610)
        .alert("撤销这个邀请码？",isPresented:Binding(get:{revokeID != nil},set:{if !$0 { revokeID=nil }})) {
            Button("取消",role:.cancel) { revokeID=nil }
            Button("撤销",role:.destructive) { if let id=revokeID { model.revokeInvitation(id) }; revokeID=nil }
        } message: { Text("已激活的设备将在下次在线核验时停止使用。") }
    }
}

struct PersonalDownloadView: View {
    @ObservedObject var model: AppModel
    @ObservedObject var accountModel: AppModel
    var embedded = false
    var navigation: AnyView = AnyView(EmptyView())
    @State private var advanced=ProcessInfo.processInfo.environment["HELPER_TEST_SCENE"] == "library-options"
    @State private var resultExpanded=false
    var active: AppModel { model }
    var requestValid: Bool {
        guard let reward=Int(model.requestReward), let cap=Int(model.requestCap),
              let wait=Double(model.requestWait) else { return false }
        return reward >= 10 && cap >= reward + (model.requestFast ? 2 : 0) && cap <= 120 && wait.isFinite && wait > 0 && wait <= 1440
    }
    var canBegin: Bool { model.canDownload && !model.librarySubmitting && (1...30).contains(model.doiCount) && requestValid &&
        (model.doiCount == 1 || (Int(model.batchCap).map { (10...10000).contains($0) } ?? false)) &&
        (model.destinationMode == "zotero" || !model.enableRequest || (accountModel.loggedIn && (!accountModel.busy || ["running","recovering"].contains(accountModel.state)) &&
         (model.doiCount == 1 || (accountModel.currentPoints ?? 0) > 1000))) }
    func begin() { if canBegin { accountModel.submitLibrary(from:model) } }
    var body: some View {
        GeometryReader { geometry in
        VStack(alignment:.leading,spacing:14) {
            HStack {
                navigation
                Text("求助工作台").font(.system(size:24,weight:.semibold))
                Spacer()
                Toggle("AI 连接",isOn:Binding(get:{accountModel.aiEnabled},set:{ value in
                    accountModel.aiPreferred=value
                    UserDefaults.standard.set(value,forKey:"aiConnectionPreferred")
                    accountModel.aiEnabled=value; accountModel.configureAI(from:model)
                })).toggleStyle(.switch).controlSize(.small).fixedSize()
                    .accessibilityIdentifier("ai-connection-toggle")
                    .help("默认开启本机 MCP，关闭偏好会保留。客户端需先配置连接并指定分类；共用求助预算，不开放公网端口。")
                Button(action:accountModel.copyMCPCommand) { Image(systemName:"doc.on.doc") }
                    .accessibilityLabel("复制本地 MCP 配置").help("复制本地 MCP 配置")
            }
            Divider()
            ScrollView {
                VStack(alignment:.leading,spacing:16) {
                    titleSearch
                    if geometry.size.width >= 700 {
                        HStack(alignment:.top,spacing:20) {
                            doiInput.frame(maxWidth:.infinity)
                            destination.frame(maxWidth:.infinity)
                        }
                    } else {
                        doiInput
                        destination
                    }
                    requestSettings
                }.padding(.trailing,4)
            }.frame(height:min(advanced || model.titleResultsExpanded ? 350 : (geometry.size.width >= 700 ? 205 : 315),max(180,geometry.size.height-310)))
                .accessibilityIdentifier("request-form")
            HStack {
                Toggle("启用科研通求助",isOn:$model.enableRequest)
                    .disabled(model.busy || accountModel.state == "downloading" || accountModel.state == "stopping")
                    .accessibilityIdentifier("enable-request")
                Spacer()
                Button(advanced ? "收起设置" : "求助设置") { advanced.toggle() }.accessibilityIdentifier("request-options-toggle")
            }
            HStack(alignment:.center) {
                VStack(alignment:.leading,spacing:3) {
                    if model.enableRequest {
                        Text("悬赏 \(model.requestReward) · 单篇上限 \(model.requestCap)" + (model.doiCount > 1 || accountModel.aiEnabled ? " · 整批上限 \(model.batchCap) 分" : " 分"))
                            .font(.callout).fixedSize(horizontal:false,vertical:true)
                    } else { Text("仅免费渠道，不发帖、不消耗积分。").font(.callout).foregroundStyle(Theme.muted) }
                }
                Spacer(minLength:8)
                if active.state == "downloading" || active.state == "stopping" {
                    Button("停止本次任务") {
                        if model.enableRequest { accountModel.send(["action":"stop_request"]) } else { model.stop() }
                    }.disabled(active.state != "downloading")
                } else {
                    Button(model.librarySubmitting ? "正在加入…" : "加入检索队列",action:begin)
                        .buttonStyle(WarmPrimaryButtonStyle())
                        .disabled(!canBegin).accessibilityIdentifier("personal-download-start")
                        .help("按显示的目标与预算检索；缺少全文时按本次授权求助，核验后保存并确认对应原帖。")
                }
            }
            if model.destinationMode == "local" && model.enableRequest && !accountModel.loggedIn { Text("请先登录科研通，或关闭科研通求助。").font(.caption).foregroundStyle(.red) }
            if model.destinationMode == "local" && model.enableRequest && model.doiCount > 1 && (accountModel.currentPoints ?? 0) <= 1000 {
                Text("批量科研通求助需现有积分大于1000；免费检索不受此限制。").font(.caption).foregroundStyle(.red)
            }
            if !requestValid { Text("请展开求助设置，检查悬赏、预算上限与等待时间。").font(.caption).foregroundStyle(.red) }
            if model.doiCount > 30 { Text("本次最多加入30篇，请分批输入。").font(.caption).foregroundStyle(.red) }
            Divider()
            LibraryQueueView(model:model, accountModel:accountModel).frame(maxHeight:.infinity,alignment:.top)
            if !active.message.isEmpty && (active.state == "needs_review" || active.state == "engine_exited" || active.zoteroFallbackAvailable) {
                Text(active.message).font(.callout).lineLimit(3).textSelection(.enabled).help(active.message)
            }
            DisclosureGroup("下载结果与任务日志",isExpanded:$resultExpanded) {
                ScrollView { downloadResults }.frame(height:100)
            }
        }.padding(20)
        }
        .background(Color(nsColor:.windowBackgroundColor)).tint(Theme.actionInk)
        .onChange(of:[model.requestReward,model.requestCap,model.batchCap,model.requestWait,
                      String(model.enableRequest),String(model.requestFast),String(model.requestAutoReward)]) { _,_ in
            model.savePreferences()
            if accountModel.aiEnabled { accountModel.configureAI(from:model) }
        }
        .sheet(isPresented:$model.showSettings) { ProviderSettingsView(model:model) }
    }
    var doiInput: some View {
            VStack(alignment:.leading,spacing:8) {
                HStack { Text("论文 DOI").font(.headline); Spacer(); Text("\(model.doiCount) / 30 篇").font(.callout).foregroundStyle(Theme.muted) }
                ZStack(alignment:.topLeading) {
                    TextEditor(text:$model.downloadDOI).font(.system(size:13,design:.monospaced))
                        .accessibilityLabel(ProductContract.label("request_input_help")).accessibilityIdentifier("personal-doi-input").disabled(model.librarySubmitting)
                    if model.downloadDOI.isEmpty {
                        Text(ProductContract.label("request_input_help")).font(.system(size:13)).foregroundStyle(Theme.muted)
                            .padding(.horizontal,5).padding(.top,8).allowsHitTesting(false)
                    }
                }.frame(height:76).padding(6).overlay(RoundedRectangle(cornerRadius:6).stroke(Theme.muted.opacity(0.3)))
            }
    }
    var titleSearch: some View {
        VStack(alignment:.leading,spacing:6) {
            HStack {
                TextField("按论文题名查找 DOI",text:$model.titleQuery)
                    .textFieldStyle(.roundedBorder).onSubmit { model.searchTitles() }
                    .accessibilityIdentifier("title-search-input")
                Button(model.titleSearching ? "检索中…" : "搜索题名",action:model.searchTitles)
                    .disabled(model.titleSearching || !(3...300).contains(model.titleQuery.trimmingCharacters(in:.whitespacesAndNewlines).count))
                    .accessibilityIdentifier("title-search-button")
            }
            if !model.titleSearchMessage.isEmpty {
                DisclosureGroup(isExpanded:$model.titleResultsExpanded) {
                    if !model.titleResults.isEmpty {
                        ScrollView {
                            LazyVStack(alignment:.leading,spacing:10) {
                                ForEach(model.titleResults,id:\.self) { paper in
                                    HStack(alignment:.top,spacing:12) {
                                        VStack(alignment:.leading,spacing:3) {
                                            Text(paper["title"] ?? "").font(.callout.weight(.medium)).lineLimit(2).help(paper["title"] ?? "")
                                            Text([paper["authors"],paper["year"],paper["journal"],paper["kind"],paper["source"]].compactMap{$0}.filter{!$0.isEmpty}.joined(separator:" · "))
                                                .font(.caption).foregroundStyle(Theme.muted).lineLimit(2)
                                            Text(paper["doi"] ?? "").font(.caption.monospaced()).textSelection(.enabled)
                                        }.frame(maxWidth:.infinity,alignment:.leading)
                                        Button(model.doiTokens.contains(paper["doi"] ?? "") ? "已添加" : "添加 DOI") { model.addTitleDOI(paper["doi"] ?? "") }
                                            .disabled(model.librarySubmitting || model.doiCount >= 30 || model.doiTokens.contains(paper["doi"] ?? ""))
                                    }
                                    Divider()
                                }
                            }.padding(8)
                        }.frame(height:140).background(Theme.muted.opacity(0.04))
                    }
                } label: { Text(model.titleSearchMessage).font(.caption).foregroundStyle(Theme.muted).lineLimit(2) }
            }
        }
    }
    var destination: some View {
            VStack(alignment:.leading,spacing:8) {
                Text("文献去向").font(.headline)
                HStack(spacing:4) {
                    Button("保存到本地") { model.destinationMode="local" }
                        .buttonStyle(WarmSegmentButtonStyle(selected:model.destinationMode == "local"))
                        .accessibilityIdentifier("destination-local")
                        .accessibilityValue(model.destinationMode == "local" ? "已选择" : "未选择")
                    Button("导入 Zotero") { model.destinationMode="zotero" }
                        .buttonStyle(WarmSegmentButtonStyle(selected:model.destinationMode == "zotero"))
                        .accessibilityIdentifier("destination-zotero")
                        .accessibilityValue(model.destinationMode == "zotero" ? "已选择" : "未选择")
                }.frame(width:300).disabled(active.busy || model.zoteroConnecting)
                    .accessibilityIdentifier("destination-mode")
                    .onAppear { if model.destinationMode == "zotero" && model.zoteroTargets.isEmpty { model.connectZotero() } }
                    .onChange(of:model.destinationMode) { _, mode in if mode == "zotero" { model.connectZotero() } }
                if model.destinationMode == "local" {
                HStack {
                    TextField("绝对路径",text:$model.downloadDirectory).textFieldStyle(.roundedBorder)
                        .accessibilityIdentifier("personal-directory-input")
                        .help("支持中文路径；已有文件不会被覆盖。")
                    Button("选择文件夹…",action:model.chooseDownloadDirectory)
                }.disabled(active.busy)
                } else {
                    HStack {
                        Text(model.zoteroStatus).font(.callout).textSelection(.enabled).help(model.zoteroAppPath)
                        Spacer()
                        Menu("连接帮助") {
                            Button("打开 Zotero",action:model.openZotero)
                            Button("显示 Zotero 连接器安装文件…",action:accountModel.showZoteroExtension)
                        }.fixedSize()
                        Button("刷新分类",action:model.connectZotero)
                    }.disabled(active.busy || model.zoteroConnecting)
                    Picker("我的文库分类",selection:$model.zoteroTarget) {
                        Text("请选择分类").tag("")
                        ForEach(model.zoteroTargets, id: \.self) { target in
                            Text(target["name"] ?? "").tag(target["id"] ?? "")
                        }
                    }.disabled(active.busy || model.zoteroConnecting).accessibilityIdentifier("zotero-collection")
                    if model.zoteroFallbackAvailable {
                        Button(ProductContract.label("local_fallback_action"),action:model.chooseLocalDownloadFallback)
                            .disabled(active.busy || model.librarySubmitting)
                            .accessibilityIdentifier("zotero-local-fallback")
                    }
                }
            }
    }
    var requestSettings: some View {
            VStack(alignment:.leading,spacing:12) {
                if model.enableRequest {
                    if advanced {
                    HStack(alignment:.top,spacing:16) {
                        VStack(alignment:.leading) { Text("悬赏积分"); TextField("10",text:$model.requestReward).accessibilityIdentifier("request-reward") }
                        VStack(alignment:.leading) { Text("本篇累计上限（≤120）"); TextField("120",text:$model.requestCap).accessibilityIdentifier("request-cap") }
                        VStack(alignment:.leading) { Text("等待分钟"); TextField("5",text:$model.requestWait).accessibilityIdentifier("request-wait") }
                    }.textFieldStyle(.roundedBorder).disabled(active.busy)
                    if model.doiCount > 1 || accountModel.aiEnabled {
                        HStack { Text("整批累计上限"); TextField("200",text:$model.batchCap).textFieldStyle(.roundedBorder).frame(width:100); Text("积分") }
                        if (accountModel.currentPoints ?? 0) <= 1000 {
                            Text("批量科研通求助需现有积分大于 1000；可关闭求助，仅检索免费渠道。").font(.callout).foregroundStyle(.red)
                        }
                    }
                    Toggle("优先高速下载（最多额外 2 积分，计入本篇上限）",isOn:$model.requestFast).disabled(active.busy)
                    Toggle("允许按网站最低要求提高悬赏（不超过本篇累计上限）",isOn:$model.requestAutoReward)
                        .disabled(active.busy).accessibilityIdentifier("auto-request-reward")
                    if !requestValid { Text("悬赏至少10分；单篇上限最多120分，并需覆盖悬赏及高速下载预留2分。等待时间须大于0、不超过1440分钟。").font(.caption).foregroundStyle(.red) }
                    }
                }
            }
    }
    var downloadResults: some View {
            VStack(alignment:.leading,spacing:10) {
                HStack(spacing:10) {
                    if active.state == "downloading" { ProgressView().controlSize(.small) }
                    Text(active.message.isEmpty ? active.downloadPhase : active.message)
                        .fixedSize(horizontal:false,vertical:true).textSelection(.enabled)
                }
                if model.enableRequest && !active.requestID.isEmpty {
                    HStack {
                        Link("查看原帖 \(active.requestID)",destination:URL(string:"https://www.ablesci.com/assist/detail?id=\(active.requestID)")!)
                        Text("累计预留 \(active.requestReserved) 分（非实际扣分回执）").font(.caption).foregroundStyle(Theme.muted)
                    }
                }
                if !active.downloadPath.isEmpty {
                    Text(active.downloadTitle).font(.headline).textSelection(.enabled)
                    Text(active.downloadPath).font(.callout).foregroundStyle(Theme.muted).textSelection(.enabled)
                    Button("在 Finder 中显示") {
                        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath:active.downloadPath)])
                    }
                    if !active.zoteroResult.isEmpty {
                        Link("在 Zotero 中查看",destination:URL(string:"zotero://select/library/items/\(active.zoteroResult)")!)
                    }
                }
                if !active.zoteroRecoveryPath.isEmpty {
                    Button("查看待恢复 PDF") { NSWorkspace.shared.open(URL(fileURLWithPath:active.zoteroRecoveryPath)) }
                }
                if !active.logs.isEmpty {
                    VStack(alignment:.leading,spacing:6) {
                        ForEach(Array(active.logs.suffix(8))) { line in
                            Text(line.text).font(.system(size:12)).textSelection(.enabled)
                        }
                    }.frame(maxWidth:.infinity,alignment:.leading)
                }
            }.frame(maxWidth:.infinity,alignment:.leading)
    }
}

// Native single-line selection avoids SwiftUI SelectionOverlay invalidating
// intrinsic metrics inside the live scrolling task list on macOS 26.
struct SelectableDOILine: NSViewRepresentable {
    let text: String
    func makeNSView(context: Context) -> NSTextField {
        let view=NSTextField(labelWithString:text)
        view.isSelectable=true
        view.font=NSFont.monospacedSystemFont(ofSize:12,weight:.regular)
        view.textColor=NSColor.secondaryLabelColor
        view.lineBreakMode = .byTruncatingMiddle
        view.maximumNumberOfLines=1
        view.setContentHuggingPriority(.defaultLow,for:.horizontal)
        view.setContentCompressionResistancePriority(.defaultLow,for:.horizontal)
        view.setAccessibilityLabel("论文 DOI")
        return view
    }
    func updateNSView(_ view: NSTextField, context: Context) {
        if view.stringValue != text { view.stringValue=text }
    }
}

struct LibraryRowIdentity: Identifiable {
    let data: [String:Any]
    var id: String { data["id"] as? String ?? "" }
}

enum HelpUploadPresentation {
    static func requesterReview(state:String,acceptance:String)->String? {
        // Upload acknowledgement and the requester's review are separate facts.
        // Unknown uploads have no review section; only explicit accepted evidence
        // can be shown as accepted. This changes no worker state or write policy.
        guard state == "uploaded" else { return nil }
        switch acceptance {
        case "pending": return workspaceLabel("help_review_pending","等待求助者审核")
        case "accepted","not_accepted","rejected": return stateLabel(acceptance)
        default: return workspaceLabel("help_review_unknown","尚未核实")
        }
    }
}

struct HelpTaskDetails: View {
    let job:Job
    @ObservedObject var model:AppModel
    @Environment(\.dismiss) private var dismiss
    var latestJob:Job { model.jobs.first(where:{$0.id==job.id}) ?? job }
    var body:some View {
        let job=latestJob
        return VStack(alignment:.leading,spacing:16) {
            HStack { Text(workspaceLabel("task_details","查看详情")).font(.title2.bold()); Spacer(); Button("关闭") { dismiss() }.keyboardShortcut(.cancelAction) }
            Text(job.title.isEmpty ? job.id : job.title).font(.headline).textSelection(.enabled)
            LabeledContent("当前状态",value:stateLabel(job.state))
            HStack {
                Text("DOI"); Text(job.doi).textSelection(.enabled); Spacer()
                Button(workspaceLabel("copy_doi","复制 DOI")) {
                    NSPasteboard.general.clearContents(); NSPasteboard.general.setString(job.doi,forType:.string)
                }
            }
            if !job.reason.isEmpty { Text(licenseReasonLabel(job.reason)).textSelection(.enabled) }
            if let review=HelpUploadPresentation.requesterReview(state:job.state,acceptance:job.acceptance) {
                LabeledContent(workspaceLabel("help_review_label","对方审核"),value:review)
            }
            if let url=URL(string:"https://www.ablesci.com/assist/detail?id=\(job.id)") { Link("查看原求助",destination:url) }
            if ["posting_uncertain","submitted_unconfirmed","upload_quarantined","upload_inactive_unconfirmed"].contains(job.state) {
                Button(workspaceLabel("upload_reconcile","核对上传结果")) { model.reconcile(requestID:job.id) }.disabled(!model.canReconcile)
            }
            Spacer()
        }.padding(24).frame(width:600,height:420).accessibilityIdentifier("help-task-details")
    }
}

enum TaskCardPresentation {
    static func currentReason(_ job:[String:Any])->String {
        ["pending_action","acceptance_reason","reason"].compactMap { job[$0] as? String }.first { !$0.isEmpty } ?? ""
    }
    static func requiresUserAction(_ job:[String:Any])->Bool {
        if let explicit=job["requires_user_action"] as? Bool { return explicit }
        if ["queued","checking","waiting"].contains(job["check_status"] as? String ?? "") || job["pending_action"] as? String == "checking" { return false }
        let reason=currentReason(job)
        return reason.hasPrefix("zotero_") || ["browser_verification_required","verification_required","request_browser_download_required",
            "request_identity_mismatch","request_duplicate_review","request_external_cost_unknown","request_acceptance_file_changed",
            "request_budget_exceeded","request_insufficient_points","invalid_download_directory","download_filesystem_error",
            "confirm_request","request_settings_required"].contains(reason)
    }
    static func repeatedHumanFailure(_ rows:[[String:Any]])->(String,Int)? {
        let reasons=rows.compactMap { row -> String? in
            guard requiresUserAction(row) else { return nil }
            let reason=currentReason(row)
            return reason.isEmpty ? nil : reason
        }
        return Dictionary(grouping:reasons,by:{$0}).map{($0.key,$0.value.count)}.filter{$0.1>1}.sorted{$0.1>$1.1}.first
    }
    static func checking(_ job:[String:Any])->Bool {
        ["queued","checking"].contains(job["check_status"] as? String ?? "") || job["pending_action"] as? String == "checking"
    }
    static func checkLabel(_ job:[String:Any])->String {
        job["check_status"] as? String == "queued" ? "等待核对" : "正在核对"
    }
    static func status(_ job:[String:Any])->String {
        if checking(job) { return checkLabel(job) }
        if job["check_status"] as? String == "waiting", let pending=job["pending_action"] as? String, !pending.isEmpty { return "等待自动核对" }
        if let value=job["display_state"] as? String, !value.isEmpty { return value }
        let state=job["state"] as? String ?? ""
        if state == "complete" {
            if job["tracking_acceptance"] as? Bool == true { return "已导入，待采纳" }
            if job["acceptance"] as? String == "pending" { return "已保存，待确认" }
            if job["acceptance"] as? String == "review" { return "已保存，需确认应助" }
            return "已完成"
        }
        return ["queued":"等待检索","retrieving":"检索中","waiting":"等待全文","awaiting_pdf":"等待全文",
                "review":"需你处理","cancelled":"已停止跟踪","closed":"已关闭","importing":"保存中"] [state] ?? "正在跟进"
    }
    static func archiveable(_ job:[String:Any])->Bool { job["can_archive"] as? Bool == true }
    static func archived(_ job:[String:Any])->Bool { (job["archived_at"] as? Double ?? 0) > 0 }
    static func time(_ value:Any?)->String {
        guard let seconds=value as? Double, seconds > 0 else { return "未记录" }
        let formatter=DateFormatter(); formatter.dateStyle = .medium; formatter.timeStyle = .short
        return formatter.string(from:Date(timeIntervalSince1970:seconds))
    }
}

struct LibraryTaskDetails: View {
    let initialJob:[String:Any]
    @ObservedObject var model:AppModel
    @ObservedObject var accountModel:AppModel
    @Environment(\.dismiss) private var dismiss
    var id:String { initialJob["id"] as? String ?? "" }
    var job:[String:Any] { model.libraryTaskCache[id] ?? model.libraryJobs.first { $0["id"] as? String == id } ?? initialJob }
    func command(_ action:String) { accountModel.send(["action":action,"task_ids":[id]]) }
    var body:some View {
        VStack(alignment:.leading,spacing:16) {
            HStack { Text(workspaceLabel("task_details","查看详情")).font(.title2.bold()); Spacer(); Button("关闭") { dismiss() }.keyboardShortcut(.cancelAction) }
            ScrollView {
                VStack(alignment:.leading,spacing:14) {
                    Text(job["title"] as? String ?? job["doi"] as? String ?? "").font(.headline).textSelection(.enabled)
                    LabeledContent("当前状态",value:TaskCardPresentation.status(job))
                    HStack(alignment:.top) {
                        Text("DOI").frame(width:90,alignment:.leading)
                        Text(job["doi"] as? String ?? "").textSelection(.enabled).frame(maxWidth:.infinity,alignment:.leading)
                        Button(workspaceLabel("copy_doi","复制 DOI")) {
                            NSPasteboard.general.clearContents(); NSPasteboard.general.setString(job["doi"] as? String ?? "",forType:.string)
                        }.accessibilityIdentifier("task-copy-doi")
                    }
                    if let path=job["path"] as? String ?? job["destination"] as? String, !path.isEmpty {
                        LabeledContent("保存位置") { Text(path).textSelection(.enabled) }
                        Button("在 Finder 中查看") {
                            let url=URL(fileURLWithPath:path)
                            if FileManager.default.fileExists(atPath:path) { NSWorkspace.shared.activateFileViewerSelecting([url]) }
                            else { NSWorkspace.shared.open(url.deletingLastPathComponent()) }
                        }
                    }
                    if let key=job["collection"] as? String, !key.isEmpty, job["mode"] as? String == "zotero" { LabeledContent("Zotero 分类",value:key) }
                    if let ident=job["request_id"] as? String, let url=URL(string:"https://www.ablesci.com/assist/detail?id=\(ident)") {
                        Link("查看原求助",destination:url)
                    }
                    if let key=job["item_key"] as? String, let url=URL(string:"zotero://select/library/items/\(key)") { Link("查看 Zotero 条目",destination:url) }
                    Divider()
                    LabeledContent("最近核对",value:TaskCardPresentation.time(job["last_checked_at"]))
                    if job["check_completed_at"] != nil { LabeledContent("核对完成",value:TaskCardPresentation.time(job["check_completed_at"])) }
                    if let result=job["check_result_reason"] as? String, !result.isEmpty {
                        LabeledContent("核对结果") { Text(reasonLabel(result)).textSelection(.enabled) }
                    }
                    LabeledContent("最近尝试",value:TaskCardPresentation.time(job["last_attempt_at"]))
                    if let version=job["attempt_version"] as? String, !version.isEmpty { LabeledContent("尝试版本",value:version) }
                    if let amount=job["reserved"] as? Int { LabeledContent("累计预留",value:"\(amount) 积分") }
                    if let error=job["last_error"] as? [String:Any], let reason=error["reason"] as? String, !reason.isEmpty {
                        VStack(alignment:.leading,spacing:5) {
                            Text("上次尝试").font(.headline)
                            Text(reasonLabel(reason)).textSelection(.enabled)
                            Text([TaskCardPresentation.time(error["at"]),error["version"] as? String].compactMap{$0}.joined(separator:" · ")).foregroundStyle(Theme.muted)
                        }
                    } else if let reason=job["reason"] as? String, !reason.isEmpty {
                        LabeledContent("历史记录") { Text(reasonLabel(reason)).textSelection(.enabled) }
                    }
                    ForEach(["acceptance_reason","metadata_reason"],id:\.self) { key in
                        if let reason=job[key] as? String, !reason.isEmpty { Text(reasonLabel(reason)).textSelection(.enabled) }
                    }
                    if let note=job["pending_action"] as? String, !note.isEmpty { LabeledContent("下一步") { Text(reasonLabel(note)).textSelection(.enabled) } }
                }.frame(maxWidth:.infinity,alignment:.leading)
            }
            HStack {
                Button(TaskCardPresentation.checking(job) ? TaskCardPresentation.checkLabel(job) : workspaceLabel("reconcile_now","立即核对")) {
                    accountModel.reconcileLibrary(taskIDs:[id],observeOnly:model.observationPending)
                }.disabled(TaskCardPresentation.checking(job))
                if TaskCardPresentation.archived(job) {
                    Button(workspaceLabel("restore_records","恢复记录")) { command("library_restore"); dismiss() }
                } else if TaskCardPresentation.archiveable(job) {
                    Button("归档记录") { command("library_archive"); dismiss() }
                }
                Spacer()
                if !["cancelled","closed"].contains(job["state"] as? String ?? "") {
                    Button("停止跟踪") { accountModel.send(["action":"library_cancel","task_id":id]); dismiss() }
                }
            }
        }.padding(24).frame(width:640,height:620).accessibilityIdentifier("task-details")
    }
}

struct LibraryQueueView: View {
    @ObservedObject var model: AppModel
    @ObservedObject var accountModel: AppModel
    @State private var selectedTask:LibraryRowIdentity?
    let filters = [("all","全部记录"),("missing_pdf","缺少 PDF"),("processing","处理中"),("waiting","待全文"),("acceptance","待确认"),
                   ("complete","已完成"),("review","需你处理"),("stopped","已停止"),("closed","已关闭")]
    func changeView(_ filter:String,page:Int=0) {
        model.pendingLibraryView=(filter,page); model.libraryFilter=filter
        if !CommandLine.arguments.contains("--self-test"), !accountModel.account.isEmpty {
            UserDefaults.standard.set(filter,forKey:"libraryView."+accountModel.account)
        }
        accountModel.send(["action":"library_view","filter":filter,"page":page])
    }
    func restoreView() {
        guard !CommandLine.arguments.contains("--self-test"), !accountModel.account.isEmpty,
              model.libraryViewOwner != accountModel.account else { return }
        model.libraryViewOwner=accountModel.account
        let saved=UserDefaults.standard.string(forKey:"libraryView."+accountModel.account) ?? "current"
        let supported=["current","history"]+filters.map{$0.0}
        changeView(supported.contains(saved) ? saved : "current")
    }
    var pauseTitle:String {
        if !model.followupPaused { return workspaceLabel("followup_pause","暂停自动跟进") }
        return model.autoResumeEnabled ? workspaceLabel("followup_resume","继续自动跟进") : workspaceLabel("followup_start","开始自动跟进")
    }
    var repeatedFailure:(String,Int)? {
        TaskCardPresentation.repeatedHumanFailure(model.libraryJobs)
    }
    func primary(_ job:[String:Any]) {
        let id=job["id"] as? String ?? ""
        switch job["next_action"] as? String ?? "reconcile" {
        case "open_file":
            if let path=job["path"] as? String, FileManager.default.fileExists(atPath:path) {
                NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath:path)])
            } else { selectedTask=LibraryRowIdentity(data:job) }
        case "open_request":
            if let ident=job["request_id"] as? String, let url=URL(string:"https://www.ablesci.com/assist/detail?id=\(ident)") { NSWorkspace.shared.open(url) }
            else { selectedTask=LibraryRowIdentity(data:job) }
        case "connect_zotero": model.connectZotero(); selectedTask=LibraryRowIdentity(data:job)
        case "choose_destination": selectedTask=LibraryRowIdentity(data:job)
        case "resume": accountModel.send(["action":"library_pause","paused":false,"task_ids":[id]])
        case "archive": accountModel.send(["action":"library_archive","task_ids":[id]])
        case "none","details": selectedTask=LibraryRowIdentity(data:job)
        default: accountModel.reconcileLibrary(taskIDs:[id],observeOnly:model.observationPending)
        }
    }
    static func completionLabel(_ job:[String:Any])->String? {
        job["state"] as? String == "complete" ? TaskCardPresentation.status(job) : nil
    }
    var body:some View {
        VStack(alignment:.leading,spacing:12) {
            HStack(spacing:12) {
                Text("文献任务").font(.headline)
                Picker("任务视图",selection:Binding(get:{model.libraryFilter == "history" ? "history" : "current"},set:{changeView($0)})) {
                    Text(workspaceLabel("tasks_current","当前待办")).tag("current")
                    Text(workspaceLabel("tasks_history","历史记录")).tag("history")
                }.pickerStyle(.segmented).frame(width:230).accessibilityIdentifier("task-view-picker")
                Spacer()
                Text("\(model.libraryFilteredTotal) 条").foregroundStyle(Theme.muted)
            }
            HStack {
                Text(model.observationPending ? workspaceLabel("followup_observing","正在核对旧任务") :
                    model.followupPaused ? "自动跟进已暂停" : workspaceLabel("followup_running","自动跟进中"))
                if let count=model.libraryOverview["needs_action"], count>0 { Text("需你处理 \(count)").foregroundStyle(Theme.warning) }
                Spacer()
                Button(pauseTitle) { accountModel.send(["action":"library_pause","paused":!model.followupPaused]) }
                    .disabled(model.observationPending && model.followupPaused).accessibilityIdentifier("followup-pause")
                Menu("更多") {
                    Button(workspaceLabel("reconcile_now","立即核对")) { accountModel.reconcileLibrary(observeOnly:model.observationPending) }
                    let safe=model.libraryJobs.filter{TaskCardPresentation.archiveable($0)}.compactMap{$0["id"] as? String}
                    Button(workspaceLabel("archive_finished","归档已结束")) { accountModel.send(["action":"library_archive","task_ids":safe]) }.disabled(safe.isEmpty)
                    let archived=model.libraryJobs.filter{TaskCardPresentation.archived($0)}.compactMap{$0["id"] as? String}
                    Button(workspaceLabel("restore_records","恢复记录")) { accountModel.send(["action":"library_restore","task_ids":archived]) }.disabled(archived.isEmpty)
                    Divider()
                    ForEach(filters,id:\.0) { filter,label in Button("\(label) · \(model.libraryCounts[filter] ?? 0)") { changeView(filter) } }
                }
            }.font(.callout)
            if !model.observationPending, let group=repeatedFailure {
                Text("\(group.1) 项需处理：" + String(reasonLabel(group.0).split(separator:"。").first ?? "请查看任务详情"))
                    .font(.callout).foregroundStyle(Theme.warning).lineLimit(1).help(reasonLabel(group.0))
            }
            if model.libraryFilteredTotal>100 {
                HStack {
                    Text("第 \(model.libraryPage+1) / \((model.libraryFilteredTotal+99)/100) 页")
                    Spacer()
                    Button("上一页") { changeView(model.libraryFilter,page:model.libraryPage-1) }.disabled(model.libraryPage==0)
                    Button("下一页") { changeView(model.libraryFilter,page:model.libraryPage+1) }.disabled((model.libraryPage+1)*100>=model.libraryFilteredTotal)
                }
            }
            if model.libraryJobs.isEmpty { Text(model.libraryFilter == "history" ? "暂无历史记录" : "当前没有待办").foregroundStyle(Theme.muted) }
            else {
                ScrollView {
                    VStack(alignment:.leading,spacing:0) {
                        TaskColumnsHeader(identifier:"library-columns-header")
                        Divider()
                        ForEach(model.libraryJobs.map{LibraryRowIdentity(data:$0)}) { row in
                            let job=row.data
                            TaskColumnsLayout(identifier:"library-columns-"+row.id) {
                                Text(job["title"] as? String ?? job["doi"] as? String ?? "").font(.callout.weight(.semibold))
                                    .lineLimit(TaskColumnsLayout.lineLimit).frame(maxWidth:.infinity,alignment:.leading).help(job["title"] as? String ?? "")
                                Text(TaskCardPresentation.status(job)).font(.callout).lineLimit(2).frame(maxWidth:.infinity,alignment:.leading)
                                Group {
                                    if TaskCardPresentation.checking(job) || !["none","details","open_file"].contains(job["next_action"] as? String ?? "reconcile") {
                                        Button { primary(job) } label: {
                                            Text(TaskCardPresentation.checking(job) ? TaskCardPresentation.checkLabel(job) : job["action_label"] as? String ?? workspaceLabel("reconcile_now","立即核对")).frame(maxWidth:.infinity)
                                        }.disabled(TaskCardPresentation.checking(job))
                                    } else { Color.clear.frame(height:1) }
                                }.frame(maxWidth:.infinity,alignment:.leading)
                                Button { selectedTask=row } label: {
                                    Text(workspaceLabel("task_details","查看详情")).frame(maxWidth:.infinity)
                                }.accessibilityIdentifier("task-details-"+row.id)
                            }.accessibilityIdentifier("library-columns-"+row.id)
                            Divider()
                        }
                    }
                }.frame(maxHeight:.infinity)
            }
        }
        .onAppear(perform:restoreView)
        .onChange(of:accountModel.account) { _,_ in restoreView() }
        .sheet(item:$selectedTask) { row in LibraryTaskDetails(initialJob:row.data,model:model,accountModel:accountModel) }
    }
}

final class Delegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    var model: AppModel!
    var personalModel: AppModel!
    var window: NSWindow!
    private var statusItem:NSStatusItem?
    private var subscriptions=Set<AnyCancellable>()
    private var wakeObserver:NSObjectProtocol?
    private var sleepObserver:NSObjectProtocol?
    private var statusUpdateQueued=false
    func applicationDidFinishLaunching(_ notification: Notification) {
        model=AppModel()
        personalModel=AppModel(personal:true)
        model.providerPeer=personalModel; personalModel.providerPeer=model
        if !CommandLine.arguments.contains("--self-test"), UserDefaults.standard.bool(forKey:"rememberProviders") {
            model.message="正在读取本机保存的配置…"
            VaultIO.load(ProviderVault.load) { [weak self] data in
                guard let self, !self.model.terminating, self.model.contactEmail.isEmpty,
                      UserDefaults.standard.bool(forKey:"rememberProviders") else { return }
                if let data, self.model.restoreProviders(data), self.personalModel.restoreProviders(data) {
                    self.model.applyRestoredProvidersIfIdle()
                    self.personalModel.applyRestoredProvidersIfIdle()
                } else {
                    self.model.providerError="请填写一次并勾选记住配置；以后从本机恢复，不再访问钥匙串。"
                    self.model.showSettings=true
                }
            }
        }
        let root=ContentView(model:model,personalModel:personalModel)
        window=NSWindow(contentRect:NSRect(x:0,y:0,width:ProductContract.standard[0],height:ProductContract.standard[1]),styleMask:[.titled,.closable,.miniaturizable,.resizable],backing:.buffered,defer:false)
        window.title="文献桥"
        window.contentView=NSHostingView(rootView:root)
        window.contentMinSize=NSSize(width:ProductContract.minimum[0],height:ProductContract.minimum[1])
        window.delegate=self
        window.center()
        installLifecycleObservers()
        if CommandLine.arguments.contains("--self-test"), ProcessInfo.processInfo.environment["HELPER_TEST_PRESENT"] == "offscreen" {
            window.setFrameOrigin(NSPoint(x:-20000,y:-20000))
            window.orderBack(nil)
        }
        if !CommandLine.arguments.contains("--self-test") {
            installBackgroundControls()
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps:true)
        }
        if CommandLine.arguments.contains("--self-test") { selfTest() }
    }
    func applicationShouldTerminate(_ sender:NSApplication)->NSApplication.TerminateReply {
        model.savePreferences(); personalModel.savePreferences()
        if !model.engineRunning && !personalModel.engineRunning { return .terminateNow }
        if model.engineRunning && !model.terminating { model.shutdown() }
        if personalModel.engineRunning && !personalModel.terminating { personalModel.shutdown() }
        // Return to the normal event loop; .terminateLater inside a main-queue
        // callback nests AppKit's loop and can starve the Process completion block.
        return .terminateCancel
    }
    func windowShouldClose(_ sender:NSWindow)->Bool {
        model.savePreferences(); personalModel.savePreferences()
        if ProductContract.flag("background_on_close") { sender.orderOut(nil) }
        else { NSApp.terminate(nil) }
        return false
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool { false }
    func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows:Bool)->Bool {
        openMainWindow(); return true
    }
    func applicationWillTerminate(_ notification:Notification) {
        if let wakeObserver { NSWorkspace.shared.notificationCenter.removeObserver(wakeObserver) }
        if let sleepObserver { NSWorkspace.shared.notificationCenter.removeObserver(sleepObserver) }
        subscriptions.removeAll()
        if let statusItem { NSStatusBar.system.removeStatusItem(statusItem) }
    }
    private func installBackgroundControls() {
        // The existing engines stay alive when the window is hidden. LaunchServices
        // reopens this same application; no second worker is started here.
        statusItem=NSStatusBar.system.statusItem(withLength:NSStatusItem.variableLength)
        personalModel.objectWillChange.sink { [weak self] _ in self?.scheduleStatusUpdate() }.store(in:&subscriptions)
        model.objectWillChange.sink { [weak self] _ in self?.scheduleStatusUpdate() }.store(in:&subscriptions)
        updateStatusItem()
    }
    private func installLifecycleObservers() {
        wakeObserver=NSWorkspace.shared.notificationCenter.addObserver(forName:NSWorkspace.didWakeNotification,object:nil,queue:.main) { [weak self] _ in
            guard let self, !self.model.terminating, self.model.engineRunning else { return }
            // A single reconciliation request coalesces missed intervals. It never
            // starts a new help round or changes its deadline/upload allowance.
            self.model.send(["action":"library_reconcile","observe_only":self.personalModel.observationPending])
            self.scheduleStatusUpdate()
        }
        sleepObserver=NSWorkspace.shared.notificationCenter.addObserver(forName:NSWorkspace.willSleepNotification,object:nil,queue:.main) { [weak self] _ in
            self?.model.savePreferences(); self?.personalModel.savePreferences()
        }
    }
    private func scheduleStatusUpdate() {
        guard !statusUpdateQueued else { return }
        statusUpdateQueued=true
        DispatchQueue.main.async { [weak self] in
            self?.statusUpdateQueued=false; self?.updateStatusItem()
        }
    }
    private func updateStatusItem() {
        guard let statusItem else { return }
        let count=personalModel.libraryOverview["needs_action"] ?? 0
        statusItem.button?.image=NSImage(systemSymbolName:"books.vertical",accessibilityDescription:"文献桥")
        statusItem.button?.title=count>0 ? " \(count)" : ""
        statusItem.button?.toolTip=count>0 ? "文献桥 · \(count) 项需你处理" : "文献桥 · 自动跟进"
        let menu=NSMenu()
        let summary=personalModel.observationPending ? workspaceLabel("followup_observing","正在核对旧任务") :
            personalModel.followupPaused ? "自动跟进已暂停" : workspaceLabel("followup_running","自动跟进中")
        let state=NSMenuItem(title:summary,action:nil,keyEquivalent:""); state.isEnabled=false; menu.addItem(state)
        if count>0 {
            let todo=NSMenuItem(title:"需你处理 \(count) 项",action:#selector(openMainWindow),keyEquivalent:"")
            todo.target=self; menu.addItem(todo)
        }
        let open=NSMenuItem(title:workspaceLabel("open_window","打开窗口"),action:#selector(openMainWindow),keyEquivalent:"")
        open.target=self; menu.addItem(open)
        let pauseTitle=personalModel.followupPaused ? (personalModel.autoResumeEnabled ? workspaceLabel("followup_resume","继续自动跟进") : workspaceLabel("followup_start","开始自动跟进")) : workspaceLabel("followup_pause","暂停自动跟进")
        let pause=NSMenuItem(title:pauseTitle,action:#selector(toggleFollowup),keyEquivalent:"")
        pause.target=self; pause.isEnabled = !model.terminating && !(personalModel.observationPending && personalModel.followupPaused)
        menu.addItem(pause); menu.addItem(.separator())
        let quit=NSMenuItem(title:workspaceLabel("quit_app","退出文献桥"),action:#selector(quitApplication),keyEquivalent:"q")
        quit.target=self; menu.addItem(quit)
        statusItem.menu=menu
    }
    @objc func openMainWindow() {
        guard !CommandLine.arguments.contains("--self-test") else { return }
        window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps:true)
    }
    @objc private func toggleFollowup() {
        guard !model.terminating, !(personalModel.observationPending && personalModel.followupPaused) else { return }
        model.send(["action":"library_pause","paused":!personalModel.followupPaused])
    }
    @objc private func quitApplication() { NSApp.terminate(nil) }
    func selfTest() {
        var vaultCallbackOnMain=false
        var vaultReadOffMain=false
        let vaultStart=Date()
        VaultIO.load({ Thread.sleep(forTimeInterval:0.15); return Data((Thread.isMainThread ? "main" : "background").utf8) }) { data in
            vaultCallbackOnMain=Thread.isMainThread
            vaultReadOffMain=data == Data("background".utf8)
        }
        let vaultNonblocking=Date().timeIntervalSince(vaultStart) < 0.1
        DispatchQueue.main.asyncAfter(deadline:.now()+3) { [self] in
            var checks:[String:Bool]=[:]
            let enginesBeforeClose=[model.engineRunning,personalModel.engineRunning]
            checks["window_close_is_background"] = !windowShouldClose(window) && !model.terminating && !personalModel.terminating
                && enginesBeforeClose == [model.engineRunning,personalModel.engineRunning]
            checks["self_test_has_no_menu_bar_item"] = statusItem == nil
            checks["last_window_does_not_terminate"] = !applicationShouldTerminateAfterLastWindowClosed(NSApp)
            checks["archived_null_is_current"] = !TaskCardPresentation.archived(["archived_at":NSNull()])
            checks["archived_record_is_history"] = TaskCardPresentation.archived(["archived_at":1000.0])
            checks["archive_uses_backend_evidence"] = !TaskCardPresentation.archiveable(["state":"complete"])
                && TaskCardPresentation.archiveable(["can_archive":true])
            checks["library_queued_feedback_overrides_old_state"] = TaskCardPresentation.status(["display_state":"需要核对","check_status":"queued"]) == "等待核对"
            checks["library_checking_feedback_overrides_old_state"] = TaskCardPresentation.status(["display_state":"需要核对","check_status":"checking"]) == "正在核对"
            checks["library_legacy_checking_feedback"] = TaskCardPresentation.checking(["pending_action":"checking"])
            let automaticRows=(0..<17).map { ["id":"CHECK\($0)","state":"review","category":"review","pending_action":"checking",
                "reason":"checking","check_status":"checking","requires_user_action":false] as [String:Any] }
            let humanRows=(0..<2).map { ["id":"HUMAN\($0)","state":"review","category":"review","reason":"zotero_item_missing",
                "check_status":"needs_action","requires_user_action":true] as [String:Any] }
            checks["library_automatic_checks_have_no_human_failure_banner"] = TaskCardPresentation.repeatedHumanFailure(automaticRows) == nil
            let humanGroup=TaskCardPresentation.repeatedHumanFailure(automaticRows+humanRows)
            checks["library_failure_banner_keeps_actual_missing_item"] = humanGroup?.0 == "zotero_item_missing" && humanGroup?.1 == 2
            checks["library_explicit_no_human_action_overrides_old_reason"] = !TaskCardPresentation.requiresUserAction(["reason":"zotero_item_missing","requires_user_action":false])
            checks["library_legacy_waiting_is_not_human_action"] = ["queued","checking","waiting"].allSatisfy {
                !TaskCardPresentation.requiresUserAction(["reason":"zotero_connection_failed","check_status":$0])
            }
            checks["library_waiting_feedback_is_automatic"] = TaskCardPresentation.status(["display_state":"需你处理","check_status":"waiting","pending_action":"request_history_incomplete"]) == "等待自动核对"
            let reconcileAccount=AppModel(launch:false), reconcilePersonal=AppModel(launch:false,personal:true)
            reconcileAccount.providerPeer=reconcilePersonal; reconcilePersonal.providerPeer=reconcileAccount
            let originalLibraryRow:[String:Any]=["id":"RECON1","state":"review","display_state":"需要核对"]
            reconcilePersonal.libraryJobs=[originalLibraryRow,["id":"OTHER","state":"waiting"]]
            var libraryReconcileCommands:[[String:Any]]=[]
            reconcileAccount.testCommandObserver={ libraryReconcileCommands.append($0) }
            let liveLibraryDetail=LibraryTaskDetails(initialJob:originalLibraryRow,model:reconcilePersonal,accountModel:reconcileAccount)
            reconcileAccount.reconcileLibrary(taskIDs:["RECON1"])
            checks["library_click_shows_pending_immediately"] = TaskCardPresentation.checking(liveLibraryDetail.job)
                && !TaskCardPresentation.checking(reconcilePersonal.libraryJobs[1])
            reconcileAccount.reconcileLibrary(taskIDs:["RECON1"])
            checks["library_pending_click_does_not_duplicate_command"] = libraryReconcileCommands.count == 1
                && libraryReconcileCommands[0]["task_ids"] as? [String] == ["RECON1"]
            reconcilePersonal.receive(["type":"library_tasks","tasks":[["id":"RECON1","state":"review","check_status":"needs_action",
                "check_completed_at":1730000000.0,"check_result_reason":"zotero_extension_required"]]])
            checks["library_open_details_receive_latest_check_result"] = !TaskCardPresentation.checking(liveLibraryDetail.job)
                && liveLibraryDetail.job["check_result_reason"] as? String == "zotero_extension_required"
                && liveLibraryDetail.job["check_completed_at"] as? Double == 1730000000.0
            reconcilePersonal.receive(["type":"library_check_result","task":["id":"RECON1","state":"complete","check_status":"checked",
                "check_completed_at":1730000010.0,"check_result_reason":""]])
            reconcilePersonal.receive(["type":"library_tasks","tasks":[]])
            checks["library_detail_result_survives_move_to_history"] = liveLibraryDetail.job["state"] as? String == "complete"
                && liveLibraryDetail.job["check_status"] as? String == "checked"
                && liveLibraryDetail.job["check_completed_at"] as? Double == 1730000010.0
            checks["help_unknown_upload_hides_requester_review"] = ["posting_uncertain","submitted_unconfirmed","upload_quarantined"].allSatisfy {
                HelpUploadPresentation.requesterReview(state:$0,acceptance:"not_verified") == nil
                    && HelpUploadPresentation.requesterReview(state:$0,acceptance:"pending") == nil
            }
            checks["help_uploaded_review_does_not_replace_upload_success"] = stateLabel("uploaded") == "已上传"
                && HelpUploadPresentation.requesterReview(state:"uploaded",acceptance:"not_verified") == workspaceLabel("help_review_unknown","尚未核实")
            checks["help_pending_review_is_not_adoption"] = HelpUploadPresentation.requesterReview(state:"uploaded",acceptance:"pending") == workspaceLabel("help_review_pending","等待求助者审核")
                && HelpUploadPresentation.requesterReview(state:"uploaded",acceptance:"pending") != stateLabel("accepted")
            checks["help_adoption_requires_explicit_accepted"] = HelpUploadPresentation.requesterReview(state:"uploaded",acceptance:"accepted") == stateLabel("accepted")
                && HelpUploadPresentation.requesterReview(state:"uploaded",acceptance:"confirmed") != stateLabel("accepted")
            let uploadCheckModel=AppModel(launch:false)
            var uploadCheckCommands:[[String:Any]]=[]
            uploadCheckModel.loggedIn=true; uploadCheckModel.state="ready"
            uploadCheckModel.testCommandObserver={ uploadCheckCommands.append($0) }
            uploadCheckModel.reconcile(requestID:"TARGET123")
            checks["help_row_reconciles_selected_request"] = uploadCheckCommands.count==1
                && uploadCheckCommands[0]["action"] as? String == "reconcile"
                && uploadCheckCommands[0]["request_id"] as? String == "TARGET123"
                && uploadCheckCommands[0]["allow_upload"] == nil
            uploadCheckModel.state="ready"; uploadCheckModel.reconcile()
            checks["help_toolbar_reconcile_remains_global"] = uploadCheckCommands.count==2
                && uploadCheckCommands[1]["request_id"] == nil
            uploadCheckModel.state="ready"; uploadCheckModel.reconcile(requestID:"invalid/request")
            checks["help_invalid_target_does_not_expand_to_global"] = uploadCheckCommands.count==2
            let detailUpdateModel=AppModel(launch:false)
            let originalDetailJob=Job(id:"DETAIL123",title:"原题名",doi:"10.1234/detail",state:"upload_quarantined",acceptance:"not_verified")
            let openedDetail=HelpTaskDetails(job:originalDetailJob,model:detailUpdateModel)
            checks["help_open_details_initial_unknown"] = openedDetail.latestJob.state == "upload_quarantined"
            detailUpdateModel.receive(["type":"snapshot","jobs":[["id":"OTHER123","state":"uploaded"]]])
            checks["help_open_details_does_not_use_other_request"] = openedDetail.latestJob.state == "upload_quarantined"
            detailUpdateModel.receive(["type":"snapshot","jobs":[["id":"DETAIL123","title":"已回读的题名","doi":"10.1234/detail","state":"uploaded","acceptance":"pending"]]])
            checks["help_open_details_follows_new_snapshot"] = openedDetail.latestJob.state == "uploaded"
                && openedDetail.latestJob.title == "已回读的题名" && originalDetailJob.state == "upload_quarantined"
                && HelpUploadPresentation.requesterReview(state:openedDetail.latestJob.state,acceptance:openedDetail.latestJob.acceptance) == workspaceLabel("help_review_pending","等待求助者审核")
            var wakeCommands:[[String:Any]]=[]
            model.testCommandObserver={ wakeCommands.append($0) }
            let helpSettingsBeforeWake=[model.minutesText,model.uploadLimitText]
            let helpStartedBeforeWake=model.started
            NSWorkspace.shared.notificationCenter.post(name:NSWorkspace.didWakeNotification,object:nil)
            checks["wake_reconciles_once"] = wakeCommands.count == 1 && wakeCommands.first?["action"] as? String == "library_reconcile"
            checks["wake_preserves_help_run"] = helpSettingsBeforeWake == [model.minutesText,model.uploadLimitText]
                && helpStartedBeforeWake == model.started && !wakeCommands.contains { $0["action"] as? String == "start" }
            model.testCommandObserver=nil
            let celebrationModel=AppModel(launch:false)
            var celebrationCommands=0
            celebrationModel.testCommandObserver={ _ in celebrationCommands += 1 }
            celebrationModel.receive(["type":"snapshot","jobs":[["id":"OLD","state":"uploaded"]]])
            func uploadEvent(_ stage:String,_ id:String,_ result:String="",_ scope:String="help") {
                celebrationModel.receive(["type":"log","scope":scope,"technical_text":"fixture",
                    "event":["stage":stage,"request_id":id,"result":result]])
            }
            uploadEvent("upload_acknowledged","OLD")
            uploadEvent("upload_readback","HISTORICAL","uploaded")
            uploadEvent("upload_acknowledged","PERSONAL","","request")
            uploadEvent("storage_response_uncertain","PENDING")
            uploadEvent("pdf_result","PDF","ready")
            checks["confetti_no_history_pending_personal"] = celebrationModel.celebrationSerial == 0
            uploadEvent("upload_acknowledged","NEW")
            uploadEvent("upload_acknowledged","NEW")
            uploadEvent("upload_readback","NEW","uploaded")
            checks["confetti_confirmation_once"] = celebrationModel.celebrationSerial == 1
            uploadEvent("upload_readback","PENDING","uploaded")
            checks["confetti_uncertain_resolved_once"] = celebrationModel.celebrationSerial == 2
            checks["confetti_no_engine_commands"] = celebrationCommands == 0
            var gate=UploadCelebrationGate()
            gate.observeAccount("A")
            _=gate.confirmed(["stage":"upload_acknowledged","request_id":"ONE"])
            gate.observeAccount(""); gate.observeAccount("A")
            checks["confetti_no_replay_on_disconnect"] = !gate.confirmed(["stage":"upload_acknowledged","request_id":"ONE"])
            gate.observeAccount("B")
            checks["confetti_account_scoped"] = gate.confirmed(["stage":"upload_acknowledged","request_id":"ONE"])
            checks["confetti_duration_five_seconds"] = CelebrationProfile.duration == 5
            checks["confetti_covers_work_area"] = [0.1,0.4,0.85].allSatisfy { t in
                let poses=(0..<CelebrationProfile.count).map { CelebrationProfile.pose($0,t,CGSize(width:1000,height:600)) }
                let cells=Set(poses.filter { $0.0>=0 && $0.0<1000 && $0.1>=0 && $0.1<600 }.map { Int($0.0/250)+4*Int($0.1/150) })
                return cells.count == 16
            }
            let searchModel=AppModel(launch:false)
            var titleCommands:[[String:Any]]=[]
            searchModel.testCommandObserver={ titleCommands.append($0) }
            searchModel.titleQuery="The Price of Intelligence"
            searchModel.searchTitles()
            let requestID=titleCommands.last?["request_id"] as? String ?? ""
            checks["title_search_single_command"] = titleCommands.count == 1 && titleCommands[0]["action"] as? String == "title_search"
            searchModel.receive(["type":"title_results","request_id":"stale","results":[]])
            checks["title_search_stale_ignored"] = searchModel.titleSearching
            searchModel.receive(["type":"title_results","request_id":requestID,"results":[["doi":"10.1234/test","title":"Title"]],"providers":[["status":"ok"]]])
            checks["title_search_results_received"] = !searchModel.titleSearching && searchModel.titleResults.count == 1
            searchModel.downloadDOI="https://doi.org/10.1234/TEST"
            searchModel.addTitleDOI("10.1234/test")
            checks["title_add_deduplicates_links"] = searchModel.doiCount == 1 && !searchModel.downloadDOI.contains("\n")
            searchModel.addTitleDOI("10.1234/second")
            checks["title_add_appends_without_submit"] = searchModel.doiCount == 2 && titleCommands.count == 1
            searchModel.downloadDOI=(0..<30).map { "10.1234/t\($0)" }.joined(separator:"\n")
            searchModel.addTitleDOI("10.1234/overflow")
            checks["title_add_cap"] = searchModel.doiCount == 30
            let titleAccount=AppModel(launch:false), titlePersonal=AppModel(launch:false,personal:true)
            titleAccount.providerPeer=titlePersonal; titlePersonal.providerPeer=titleAccount
            var routedCommands:[[String:Any]]=[]
            titleAccount.testCommandObserver={ routedCommands.append($0) }
            titlePersonal.titleQuery="Title Test"; titlePersonal.searchTitles()
            checks["title_search_shares_account_quota"] = routedCommands.count == 1
            let routedID=routedCommands.last?["request_id"] as? String ?? ""
            titleAccount.receive(["type":"title_results","scope":"request","request_id":routedID,"results":[],"providers":[]])
            checks["title_results_routed_to_request_view"] = !titlePersonal.titleSearching
            checks["form_failure_not_fake_post"] = reasonLabel("request_form_changed:close_date").contains("尚未发帖")
            checks["keychain_load_nonblocking"] = vaultNonblocking && vaultReadOffMain && vaultCallbackOnMain
            checks["packaged_engine_started"] = model.state == "signed_out"
            checks["packaged_product_contract_matches_bundle"] = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String == ProductContract.release["product_version"] as? String
            checks["shared_state_labels"] = (ProductContract.data["state_labels"] as! [String:String]).allSatisfy { stateLabel($0.key) == $0.value }
            checks["version_label_uses_bundle_values"] = AppVersion.makeLabel(["CFBundleShortVersionString":"9.8.7","CFBundleVersion":"123"]) == "v9.8.7 · 构建 123"
            checks["version_missing_is_not_latest_claim"] = AppVersion.makeLabel([:]) == "开发版本"
            let logModel=AppModel(launch:false)
            logModel.receive(["type":"log","event":["stage":"pdf_result","request_id":"TEST",
                "result":"no_verified_pdf","summary":"出版商：下载站点要求浏览器验证，未绕过；Semantic Scholar：本次记录未提供全文地址",
                "reason":"publisher: browser_verification_required HTTP 403; semantic_scholar: api_key_configured,received,candidates"]])
            checks["channel_summary_is_separate_from_technical_detail"] = logModel.logs.count == 2 && !logModel.logs[0].detailOnly && logModel.logs[1].detailOnly
            checks["channel_summary_not_raw_status"] = logModel.logs[0].text.contains("浏览器验证") && !logModel.logs[0].text.contains("api_key_configured")
            checks["packaged_version_available"] = AppVersion.label != "开发版本"
            checks["sidebar_bounds_at_min_window"] = LayoutBounds.sidebar(400,total:880) == 324
            checks["sidebar_min_width"] = LayoutBounds.sidebar(100,total:1080) == 240
            checks["sidebar_max_width"] = LayoutBounds.sidebar(900,total:1400) == 400
            checks["log_resizing_keeps_records_visible"] = LayoutBounds.log(800,total:660) == 220
            checks["log_min_height"] = LayoutBounds.log(-1,total:660) == 80
            checks["auto_checkin_default_enabled"] = model.autoCheckin
            checks["sharing_default_off"] = !model.allowUnverifiedSharing
            model.requestSharingChange(true)
            checks["sharing_requires_confirmation"] = model.showSharingWarning && !model.allowUnverifiedSharing
            model.cancelSharingRisk()
            model.confirmSharingRisk()
            checks["sharing_cancel_stays_off"] = !model.allowUnverifiedSharing
            model.requestSharingChange(true)
            model.showSharingWarning=false // Native alerts dismiss before invoking button actions.
            model.confirmSharingRisk()
            checks["sharing_confirm_enables"] = model.allowUnverifiedSharing
            model.state="running"
            model.requestSharingChange(false)
            checks["sharing_running_immutable"] = model.allowUnverifiedSharing
            model.state="signed_out"
            model.requestSharingChange(false)
            checks["sharing_disable_without_prompt"] = !model.allowUnverifiedSharing && !model.showSharingWarning
            let windowCount=NSApp.windows.count
            personalModel.downloadDOI="10.1234/navigation"
            model.state="running"
            model.showingRequest=true
            checks["navigation_preserves_running_help"] = model.state == "running"
            model.showingRequest=false
            checks["navigation_preserves_doi"] = personalModel.downloadDOI == "10.1234/navigation"
            checks["navigation_no_new_window"] = NSApp.windows.count == windowCount
            model.state="signed_out"
            model.receive(["type":"checkin","status":"checked_in","points":10])
            checks["checkin_receipt_visible"] = model.checkinMessage.contains("10")
            checks["personal_engine_isolated"] = personalModel.state == "signed_out" && personalModel.dataRoot != model.dataRoot
            personalModel.downloadDOI="10.1234/example"
            checks["zotero_destination_default"] = personalModel.destinationMode == "zotero"
            personalModel.destinationMode="local"
            checks["personal_download_without_login"] = personalModel.canDownload && !personalModel.loggedIn
            checks["missing_email_blocks_start"] = !personalModel.requireEmail() && personalModel.showSettings
            personalModel.showSettings=false
            personalModel.contactEmail="reader@example.org"
            checks["email_without_keys_allowed"] = personalModel.requireEmail() && personalModel.openAlex.isEmpty && personalModel.elsevier.isEmpty
            personalModel.contactEmail=""
            model.state="running"
            checks["personal_during_help"] = personalModel.canDownload
            checks["request_default_on"] = personalModel.enableRequest
            checks["automatic_reward_default_on"] = personalModel.requestAutoReward
            personalModel.destinationMode="zotero"
            checks["zotero_requires_collection"] = !personalModel.canDownload
            personalModel.receive(["type":"zotero_targets","version":"9.0.6","targets":[["id":"C99","key":"TESTKEY1","name":"测试 / 子分类"]]])
            personalModel.zoteroTarget="C99"
            checks["zotero_collection_enables_start"] = personalModel.canDownload && personalModel.zoteroCollectionKey == "TESTKEY1"
            personalModel.destinationMode="local"
            let fallbackTest=AppModel(launch:false,personal:true)
            let fallbackInput="10.1234/test\nhttps://papers.ssrn.com/sol3/papers.cfm?abstract_id=1234567"
            var fallbackCommands:[[String:Any]]=[]
            fallbackTest.testCommandObserver={ fallbackCommands.append($0) }
            fallbackTest.state="signed_out"
            fallbackTest.downloadDOI=fallbackInput; fallbackTest.destinationMode="zotero"
            fallbackTest.requestCap="100"; fallbackTest.batchCap="180"
            fallbackTest.receive(["type":"library_error","reason":"zotero_extension_required"])
            checks["missing_extension_does_not_switch_destination"] = fallbackTest.destinationMode == "zotero" && fallbackTest.zoteroFallbackAvailable
            fallbackTest.chooseLocalDownloadFallback()
            checks["local_fallback_requires_resubmit"] = fallbackTest.destinationMode == "local" && fallbackCommands.isEmpty && fallbackTest.message == ProductContract.label("local_fallback_notice")
            checks["local_fallback_preserves_input_and_budget"] = fallbackTest.downloadDOI == fallbackInput && fallbackTest.requestCap == "100" && fallbackTest.batchCap == "180"
            fallbackTest.receive(["type":"library_submitted","task_ids":["fixture-task"],"rejected_inputs":[["number":2,"reason":"input_url_unsupported"]]])
            checks["partial_submission_reports_rejected_input"] = fallbackTest.message.contains("已加入 1 条") && fallbackTest.message.contains("第 2 条未加入") && fallbackTest.message.contains(reasonLabel("input_url_unsupported"))
            checks["partial_submission_preserves_input"] = fallbackTest.downloadDOI == fallbackInput && !fallbackTest.librarySubmitting
            let requestView=PersonalDownloadView(model:personalModel,accountModel:model)
            checks["request_default_budget_valid"] = requestView.requestValid
            let filterTest=AppModel(launch:false)
            let queueTest=LibraryQueueView(model:filterTest,accountModel:filterTest)
            queueTest.changeView("waiting")
            checks["filter_selection_immediate"] = filterTest.libraryFilter == "waiting"
            filterTest.receive(["type":"library_tasks","filter":"all","tasks":[]])
            checks["filter_ignores_stale_reply"] = filterTest.libraryFilter == "waiting" && filterTest.pendingLibraryView != nil
            filterTest.receive(["type":"library_tasks","filter":"waiting","tasks":[],"page":0])
            checks["filter_applies_latest_reply"] = filterTest.pendingLibraryView == nil
            checks["request_default_ten_maximum_120"] = personalModel.requestReward == "10" && personalModel.requestCap == "120"
            personalModel.requestCap="121"
            checks["request_over_120_rejected"] = !requestView.requestValid
            personalModel.requestCap="120"; personalModel.requestReward="120"
            checks["request_fast_fee_within_cap"] = !requestView.requestValid
            personalModel.requestReward="10"
            let configTest=AppModel(launch:false), configPeer=AppModel(launch:false,personal:true)
            configTest.providerPeer=configPeer; configPeer.providerPeer=configTest
            configTest.state="signed_out"; configPeer.state="signed_out"
            var savedConfig: Data?
            configTest.saveProviderData={ savedConfig=$0; return true }
            configTest.clearProviderData={ savedConfig=nil; return true }
            configTest.contactEmail="reader@example.org"; configTest.openAlex="fixture-key"; configTest.rememberProviders=true
            configTest.coreAPI="core-fixture-key"
            configTest.semanticScholarAPI="s2-fixture-key"
            configTest.configure()
            let restored=AppModel(launch:false)
            checks["provider_saved_restore"] = savedConfig != nil && restored.restoreProviders(savedConfig!) && restored.openAlex == "fixture-key" && restored.contactEmail == "reader@example.org"
            checks["provider_shared_optional_keys"] = configPeer.contactEmail == configTest.contactEmail && configPeer.openAlex == "fixture-key" && configPeer.elsevier.isEmpty
            checks["core_saved_restored_and_shared"] = restored.coreAPI == "core-fixture-key" && configPeer.coreAPI == "core-fixture-key"
            checks["s2_saved_restored_and_shared"] = restored.semanticScholarAPI == "s2-fixture-key" && configPeer.semanticScholarAPI == "s2-fixture-key"
            let legacyProviders=try! JSONSerialization.data(withJSONObject:["SCANSCI_EMAIL":"reader@example.org","OPENALEX_API_KEY":"old-key"])
            let legacyRestore=AppModel(launch:false)
            checks["core_legacy_config_compatible"] = legacyRestore.restoreProviders(legacyProviders) && legacyRestore.coreAPI.isEmpty && legacyRestore.openAlex == "old-key"
            checks["s2_legacy_config_compatible"] = legacyRestore.semanticScholarAPI.isEmpty
            checks["provider_restore_waits_for_idle"] = restored.providerRestorePending
            configTest.rememberProviders=false; configTest.configure()
            checks["provider_forget_clears_saved"] = savedConfig == nil
            configTest.rememberProviders=true; configTest.saveProviderData={ _ in false }; configTest.configure()
            checks["provider_save_failure_visible"] = !configTest.providerError.isEmpty
            checks["provider_corrupt_rejected"] = !restored.restoreProviders(Data("{}".utf8))
            let loginTest=AppModel(launch:false)
            let outcomeTest=AppModel(launch:false)
            outcomeTest.started=Date(timeIntervalSince1970:100)
            outcomeTest.receive(["type":"state","state":"ready","logged_in":true,"account":"DEMO",
                                 "last_run":["state":"help_interrupted","reason":"site_tls_certificate_error","elapsed_seconds":600] as [String:Any]])
            checks["idle_login_preserves_round_outcome"] = outcomeTest.lastRunStatus == "help_interrupted"
                && outcomeTest.lastRunReason.contains("证书验证失败") && outcomeTest.loggedIn
                && outcomeTest.stopped == Date(timeIntervalSince1970:700)
            loginTest.rememberLogin=true; loginTest.state="signed_out"
            var authCommands:[[String:Any]]=[]
            loginTest.testCommandObserver={ authCommands.append($0) }
            let loginFixture=try! JSONSerialization.data(withJSONObject:["version":1,
                "credentials":["username":"fixture-user","password":"fixture-password"],
                "session":[["name":"session","value":"fixture-cookie"]]] as [String:Any])
            loginTest.restoreLogin(loginFixture)
            checks["local_login_session_first"] = authCommands.count == 1 && authCommands[0]["session"] != nil && authCommands[0]["password"] == nil && authCommands[0]["recovery_password"] as? String == "fixture-password"
            loginTest.receive(["type":"state","state":"needs_review","reason":"saved_login_expired"])
            checks["local_login_waits_for_idle"] = authCommands.count == 1
            loginTest.receive(["type":"idle"])
            checks["local_login_one_password_retry"] = authCommands.count == 2 && authCommands[1]["password"] as? String == "fixture-password"
            loginTest.receive(["type":"state","state":"needs_review","reason":"saved_login_expired"])
            loginTest.receive(["type":"idle"])
            checks["local_login_no_retry_loop"] = authCommands.count == 2
            loginTest.restoreLogin(loginFixture)
            let beforeChallenge=authCommands.count
            loginTest.receive(["type":"state","state":"needs_review","reason":"verification_required"])
            loginTest.receive(["type":"idle"])
            checks["local_login_challenge_not_retried"] = authCommands.count == beforeChallenge
            for reason in ["login_required", "unexpected_redirect", "login_verification_required", "login_rate_limited", "login_rejected_unknown", "site_transport_error"] {
                let redirectTest=AppModel(launch:false)
                redirectTest.rememberLogin=true; redirectTest.state="signed_out"
                var commands:[[String:Any]]=[]
                redirectTest.testCommandObserver={ commands.append($0) }
                redirectTest.restoreLogin(loginFixture)
                redirectTest.receive(["type":"state","state":"needs_review","reason":reason])
                checks["login_idle_gate_\(reason)"] = commands.count == 1
                redirectTest.receive(["type":"idle"])
                checks["login_retry_policy_\(reason)"] = commands.count == (reason == "login_required" ? 2 : 1)
                redirectTest.receive(["type":"state","state":"needs_review","reason":reason])
                redirectTest.receive(["type":"idle"])
                checks["login_retry_bounded_\(reason)"] = commands.count == (reason == "login_required" ? 2 : 1)
            }
            checks["local_login_secrets_not_logged"] = !loginTest.logs.contains { $0.text.contains("fixture-password") || $0.text.contains("fixture-cookie") }
            model.loggedIn=true
            personalModel.enableRequest=true
            checks["request_editable_during_help"] = requestView.canBegin && !requestView.active.busy
            personalModel.downloadDOI="10.1234/one\n10.1234/two"
            model.currentPoints=1000
            checks["batch_1000_not_enough"] = !requestView.canBegin
            model.currentPoints=1001
            checks["batch_1001_allowed"] = requestView.canBegin
            personalModel.downloadDOI=(0..<30).map { "10.1234/test\($0)" }.joined(separator:"\n")
            checks["batch_thirty_allowed"] = requestView.canBegin
            personalModel.downloadDOI += "\n10.1234/overflow"
            checks["batch_thirty_one_rejected"] = !requestView.canBegin
            personalModel.downloadDOI="10.1234/one\n10.1234/two"
            personalModel.librarySubmitting=true
            checks["batch_submit_debounced"] = !requestView.canBegin
            personalModel.librarySubmitting=false
            personalModel.downloadDOI="10.1234/example"
            checks["ai_enabled_by_default"] = AppModel(launch:false).aiPreferred
            let aiTest=AppModel(launch:false), aiSource=AppModel(launch:false,personal:true)
            var aiCommand:[String:Any]=[:]
            aiTest.testCommandObserver={ aiCommand=$0 }
            aiTest.providerPeer=aiSource
            aiTest.receive(["type":"hello","protocol":1])
            checks["ai_starts_without_opening_request_view"] = aiCommand["enabled"] as? Bool == true
            aiTest.receive(["type":"mcp_configured","enabled":false])
            aiTest.receive(["type":"state","state":"ready","logged_in":true,"account":"DEMO"])
            checks["ai_restored_after_login"] = aiCommand["enabled"] as? Bool == true && aiTest.aiEnabled
            aiTest.aiPreferred=false;aiTest.aiEnabled=false;aiCommand=[:]
            aiTest.receive(["type":"state","state":"ready","logged_in":true,"account":"DEMO"])
            checks["ai_user_off_respected"] = aiCommand["enabled"] == nil && !aiTest.aiEnabled
            aiTest.aiEnabled=true; aiSource.requestReward="10"; aiSource.requestCap="40"; aiSource.batchCap="120"
            aiSource.requestAutoReward=true; aiSource.requestFast=false
            aiTest.configureAI(from:aiSource)
            let shared=aiCommand["request_settings"] as? [String:Any] ?? [:]
            checks["ai_uses_workbench_limits"] = shared["point_cap"] as? Int == 40 && shared["batch_cap"] as? Int == 120 && shared["auto_reward"] as? Bool == true && aiCommand["budget"] == nil
            aiSource.requestCap="bad"; aiTest.configureAI(from:aiSource)
            checks["ai_invalid_edit_disables"] = !aiTest.aiEnabled && aiCommand["enabled"] as? Bool == false
            model.receive(["type":"library_tasks","scope":"request","tasks":[["id":"fixture","doi":"10.1234/example","state":"awaiting_pdf"]]])
            checks["library_queue_separate_from_help"] = personalModel.libraryJobs.count == 1 && model.libraryJobs.isEmpty
            model.receive(["type":"state","scope":"request","state":"downloading","logged_in":true,"account":"ME"])
            checks["request_state_isolated"] = model.state == "running" && personalModel.state == "downloading"
            let previousLogs=model.logs.count
            model.receive(["type":"log","scope":"request","event":["stage":"site_request"]])
            checks["request_logs_isolated"] = model.logs.count == previousLogs
            personalModel.state="signed_out"; personalModel.enableRequest=false; model.loggedIn=false
            personalModel.requestCap="9"
            checks["request_bad_budget_rejected"] = !requestView.requestValid
            personalModel.requestCap="50"
            model.state="signed_out"
            checks["unauthenticated_start_disabled"] = !model.canStart
            checks["launch_does_not_start_uploads"] = !model.runActive
            model.password=""
            checks["blank_login_disabled"] = !model.canLogin
            for index in 0..<420 { model.appendLog("本地界面测试记录 \(index)") }
            checks["log_limit_300"] = model.logs.count == 300
            // Test view updates without a network call or enabling a real session.
            model.receive(["type":"state","state":"needs_review","reason":"site_http_403","logged_in":false])
            checks["localized_error"] = model.message.contains("拒绝")
            model.receive(["type":"state","state":"checking_uploads","logged_in":true,"account":"DEMO"])
            checks["readback_disables_start"] = model.busy && !model.canStart
            model.receive(["type":"points","field":"current","value":500,"ok":true])
            model.receive(["type":"points","field":"pending","value":30,"ok":true])
            checks["points_total"] = model.currentPoints == 500 && model.pendingPoints == 30
            model.receive(["type":"points","field":"pending","ok":false])
            checks["points_failure_keeps_value"] = model.pendingPoints == 30 && model.pointsFailures.contains("pending")
            model.state="ready"
            model.minutesText="10080"; model.uploadLimitText="10000"
            checks["manual_limits_max_valid"] = model.canStart
            for value in ["", "0", "-1", "nan", "inf", "10081", "word"] {
                model.minutesText=value
                checks["invalid_minutes_\(value)"] = !model.canStart && model.canReconcile
            }
            model.minutesText="0.5"
            for value in ["", "0", "-1", "1.5", "10001", "word"] {
                model.uploadLimitText=value
                checks["invalid_cap_\(value)"] = !model.canStart
            }
            model.minutesText="15"; model.uploadLimitText="30"
            checks["manual_limits_restored"] = model.canStart
            let numberModel=AppModel(launch:false)
            let minuteBinding=Binding<String>(get:{numberModel.minutesText},set:{numberModel.minutesText=$0})
            let capBinding=Binding<String>(get:{numberModel.uploadLimitText},set:{numberModel.uploadLimitText=$0})
            let minuteControl=AdjustableNumberControl(text:minuteBinding,label:"运行时长，分钟",identifier:"duration-input",maximum:10080,fallback:15,integer:false)
            let capControl=AdjustableNumberControl(text:capBinding,label:"最多新增上传次数",identifier:"upload-limit-input",maximum:10000,fallback:30,integer:true)
            minuteControl.adjust(1); capControl.adjust(-1)
            checks["numeric_buttons_adjust"] = numberModel.minutesText=="16" && numberModel.uploadLimitText=="29"
            numberModel.minutesText="10080"; numberModel.uploadLimitText="1"
            minuteControl.adjust(1); capControl.adjust(-1)
            checks["numeric_buttons_respect_range"] = numberModel.minutesText=="10080" && numberModel.uploadLimitText=="1"
            numberModel.minutesText="0.5"; minuteControl.adjust(-1)
            checks["numeric_fractional_minutes_preserved"] = numberModel.minutesText=="0.5"
            let nativeEntry=NumberEntry(text:minuteBinding,label:"运行时长，分钟",identifier:"duration-input",maximum:10080,fallback:15,integer:false)
            let numericCoordinator=NumberEntry.Coordinator(nativeEntry), numericField=NSTextField(string:"18"), numericEditor=NSTextView()
            numericCoordinator.controlTextDidChange(Notification(name:NSControl.textDidChangeNotification,object:numericField))
            checks["numeric_direct_input_preserved"] = numberModel.minutesText=="18"
            let handledUp=numericCoordinator.control(numericField,textView:numericEditor,doCommandBy:#selector(NSResponder.moveUp(_:)))
            let increased=numberModel.minutesText=="19"
            let handledDown=numericCoordinator.control(numericField,textView:numericEditor,doCommandBy:#selector(NSResponder.moveDown(_:)))
            checks["numeric_native_arrow_keys"] = handledUp && increased && handledDown && numberModel.minutesText=="18"
            checks["numeric_text_edit_keys_preserved"] = !numericCoordinator.control(numericField,textView:numericEditor,doCommandBy:#selector(NSResponder.moveLeft(_:)))
            numericField.isEnabled=false
            checks["numeric_disabled_while_busy"] = !numericCoordinator.control(numericField,textView:numericEditor,doCommandBy:#selector(NSResponder.moveUp(_:))) && numberModel.minutesText=="18"
            checks["numeric_button_hit_height"] = minuteControl.height>=30 && capControl.height>=30
            checks["seconds_two_decimal_places"] = logValue("seconds",9.73199999999999) == "耗时 9.73 秒"
            checks["license_status_distinguishes_missing_conditional"] = stateLabel("license_metadata_missing") != stateLabel("license_conditional")
            model.receive(["type":"state","state":"signed_out","logged_in":false])
            model.logs=[]; model.appendLog("自检模式：未登录，未上传。")
            let scene=ProcessInfo.processInfo.environment["HELPER_TEST_SCENE"] ?? "login"
            if scene.hasPrefix("theme-") {
                model.loggedIn = !scene.contains("login")
                model.account="DEMO"; model.state="ready"; model.currentPoints=1200
                if scene.contains("pending") { model.pendingPoints=30; model.pointsFailures=[] }
                let height:Double = scene.contains("tall") ? 1100 : scene.contains("compact") ? 760 : 800
                window.setContentSize(NSSize(width:scene.contains("compact") ? 1024 : 1280,height:height))
                model.receive(["type":"snapshot","counts":["uploaded":12],"run_attempts":0,"jobs":[
                    ["id":"DEMO1","title":"界面预览：已核验的开放获取论文","doi":"10.0000/preview-one","state":"uploaded"],
                    ["id":"DEMO2","title":"界面预览：等待其他来源的论文","doi":"10.0000/preview-two","state":"no_verified_pdf"]]])
                if scene.contains("celebration") {
                    DispatchQueue.main.asyncAfter(deadline:.now()+0.65) { [self] in
                        model.receive(["type":"log","event":["stage":"upload_acknowledged","request_id":"PREVIEW-NEW"]])
                    }
                }
            }
            if scene.hasPrefix("logs-") {
                model.receive(["type":"log","event":["stage":"pdf_result","request_id":"DEMO1","result":"no_verified_pdf",
                    "summary":"出版商：下载站点要求浏览器验证，未绕过；Semantic Scholar：本次记录未提供全文地址",
                    "reason":"publisher: browser_verification_required HTTP 403; semantic_scholar: api_key_configured,received,candidates"]])
                model.receive(["type":"log","event":["stage":"item_finished","request_id":"DEMO1","result":"no_verified_pdf",
                    "summary":"排队 12.4 秒；处理 8.2 秒（不含排队）","reason":"详情 3.0s；检索 5.2s；上传 未执行"]])
                model.receive(["type":"log","event":["stage":"pdf_result","request_id":"DEMO2","result":"no_verified_pdf",
                    "summary":"Semantic Scholar：触发限流，已延后该渠道请求；CORE：身份或文件核验未通过，已拒绝",
                    "reason":"semantic_scholar: rate_limited HTTP 429; core: invalid_metadata_or_identity"]])
            }
            if scene.hasPrefix("library") {
                model.showingRequest=true; model.loggedIn=true; model.account="DEMO"; model.state="ready"; model.currentPoints=1200
                personalModel.enableRequest=true; personalModel.destinationMode="zotero"
                personalModel.downloadDOI="10.1234/example\n10.1234/another"
                personalModel.receive(["type":"library_tasks","tasks":[
                    ["id":"one","doi":"10.1234/example","title":"示例：等待补充全文的论文","state":"awaiting_pdf","item_key":"ITEMKEY1","request_id":"REQ123"],
                    ["id":"two","doi":"10.1234/another","title":"示例：开放获取全文已导入","state":"complete","item_key":"ITEMKEY2"]]])
                if scene == "library-compact" { window.setContentSize(NSSize(width:880,height:660)) }
                if scene == "library-dark" { window.appearance=NSAppearance(named:.darkAqua) }
                if scene.hasPrefix("library-title") {
                    personalModel.titleQuery="The Price of Intelligence"
                    personalModel.titleResultsExpanded=true
                    personalModel.titleSearchMessage="找到 2 篇；请核对作者、年份与版本后添加。"
                    personalModel.titleResults=[
                        ["doi":"10.48550/arxiv.2608.29843","title":"The Price of Intelligence: A Quality-Adjusted Price Index for AI Services","authors":"Zhu, Louis Yiven","year":"2026","journal":"arXiv","source":"DataCite","kind":"Preprint"],
                        ["doi":"10.1234/related","title":"Related paper with a different version — choose the intended article","authors":"Sample Author","year":"2025","source":"Crossref","kind":"journal-article"]]
                    if scene == "library-title-compact" { window.setContentSize(NSSize(width:880,height:660)) }
                    if scene == "library-title-dark" { window.appearance=NSAppearance(named:.darkAqua) }
                }
                if scene == "library-wide" { window.setContentSize(NSSize(width:1400,height:800)) }
                if scene == "library-acceptance" {
                    personalModel.receive(["type":"library_tasks","tasks":[
                        ["id":"confirmed","doi":"10.1234/confirmed","title":"示例：已导入且网站确认成功","state":"complete","acceptance":"confirmed","item_key":"ITEMKEY1"],
                        ["id":"pending","doi":"10.1234/pending","title":"示例：等待核对网站确认回执","state":"complete","acceptance":"pending","acceptance_reason":"request_acceptance_uncertain","item_key":"ITEMKEY2","request_id":"REQ123"]],"counts":["all":2,"complete":1,"acceptance":1]])
                }
                if scene == "library-filter" || scene == "library-filter-empty" {
                    window.setContentSize(NSSize(width:880,height:660))
                    let pending: [String:Any] = ["id":"legacy","doi":"10.1234/legacy","title":"历史文献：PDF 已归入指定分类，等待核验并采纳原帖文件","state":"complete","category":"acceptance","tracking_acceptance":true,"item_key":"ITEMKEY1","request_id":"REQ123"]
                    checks["legacy_import_label_pending"] = LibraryQueueView.completionLabel(pending) == "已导入，待采纳"
                    checks["review_not_completed"] = LibraryQueueView.completionLabel(["state":"complete","acceptance":"review"]) != "已完成"
                    personalModel.receive(["type":"library_tasks","filter":scene == "library-filter" ? "acceptance" : "review",
                        "counts":["all":122,"complete":121,"acceptance":1,"review":0],"page":0,
                        "filtered_total":scene == "library-filter" ? 1 : 0,
                        "tasks":scene == "library-filter" ? [pending] : []])
                    checks["filter_totals_independent_from_visible_rows"] = personalModel.libraryCounts["all"] == 122 && personalModel.libraryJobs.count <= 1
                }
                if scene == "library-missing" {
                    personalModel.receive(["type":"library_tasks","filter":"missing_pdf","counts":["all":10,"missing_pdf":3,"waiting":1,"closed":2],"filtered_total":3,"tasks":[
                        ["id":"wait","doi":"10.1234/wait","title":"等待网站应助的论文","state":"awaiting_pdf"],
                        ["id":"closed1","doi":"10.1234/closed1","title":"求助已关闭，但尚未取得 PDF","state":"closed"],
                        ["id":"closed2","doi":"10.1234/closed2","title":"旧条目资料补全等待连接器更新","state":"closed","metadata_reason":"zotero_metadata_extension_update"]]])
                }
                if scene == "library-stress" {
                    window.setContentSize(NSSize(width:1080,height:760))
                    personalModel.receive(["type":"library_tasks","tasks":(0..<30).map { index -> [String:Any] in
                        ["id":"stress-\(index)","doi":"10.1234/stress-\(index)",
                         "title":"The Emerging Market for Intelligence: Pricing, Supply, and Demand for Large Language Models \(index)",
                         "state":index % 2 == 0 ? "awaiting_pdf" : "complete", "item_key":"ITEMKEY1", "request_id":"REQ123"]
                    }])
                    checks["thirty_library_rows"] = personalModel.libraryJobs.count == 30
                }
            }
            if scene == "providers" {
                model.contactEmail="reader@example.org"; model.rememberProviders=true
                window.contentView=NSHostingView(rootView:ProviderSettingsView(model:model))
                window.setContentSize(NSSize(width:600,height:530))
            }
            if scene == "invitation" {
                model.invitationActive=false
                model.invitationMessage="本机尚未激活；请输入邀请码。"
                window.contentView=NSHostingView(rootView:InvitationView(model:model))
                window.setContentSize(NSSize(width:680,height:700))
                checks["invitation_self_test_does_not_load_admin_key"] = model.invitationAdminToken.isEmpty
                checks["invitation_activation_is_distinct_from_account_login"] = !model.invitationActive && !model.loggedIn
            }
            if scene == "personal" || scene == "personal-result" || scene == "request" || scene == "request-compact" || scene == "request-dark" || scene == "zotero" {
                // Render the personal surface in the test window, without real requests.
                model.showingRequest=true
                if scene == "personal-result" {
                    personalModel.state="download_complete"
                    personalModel.receive(["type":"personal_result","path":"/Users/example/Downloads/论文资料/10.1234_example.pdf","title":"Example Research Article — 界面自检数据","pages":12,"seconds":8.25,"validation":"verified"])
                }
                if scene == "zotero" { personalModel.destinationMode="zotero" }
                if scene == "request" || scene == "request-compact" || scene == "request-dark" {
                    personalModel.enableRequest=true
                    model.receive(["type":"state","state":"downloading","logged_in":true,"account":"DEMO"])
                    model.receive(["type":"download_progress","phase":"waiting_for_file","request_id":"TEST12","reserved":10,"remaining":240])
                    model.appendLog("界面自检数据，未真实发帖、未消费积分。")
                }
                if scene == "request-compact" { window.setContentSize(NSSize(width:880,height:660)) }
            }
            if scene == "compact" { window.setContentSize(NSSize(width:880,height:660)) }
            if scene == "dark" { window.appearance=NSAppearance(named:.darkAqua) }
            if scene == "running" || scene == "error" {
                model.receive(["type":"snapshot","counts":["uploaded":1],"jobs":[
                    ["id":"DEMO1","title":"界面测试：一条较长的论文题名，用于检查列表换行与可读性。Research evidence and reproducible methods.","doi":"10.0000/layout-test","state":"uploaded","acceptance":"pending"],
                    ["id":"DEMO2","title":"界面测试：CC BY-NC-ND许可含附加条件","doi":"10.0000/layout-only","state":"license_conditional","reason":"cc_by_nc_nd","acceptance":"not_verified"]]])
                model.receive(["type":"log","event":["stage":"pdf_result","request_id":"DEMO2","result":"license_conditional","reason":"cc_by_nc_nd"]])
                model.receive(["type":"log","event":["stage":"item_finished","request_id":"DEMO2","result":"license_conditional","seconds":9.73199999999999]])
                model.receive(["type":"state","state":scene == "running" ? "running" : "needs_review","logged_in":false])
                model.message="界面布局自检：以上为模拟记录，未进行真实上传。"
                model.started=Date()
            }
            if scene == "recovery" {
                model.receive(["type":"state","state":"ready","reason":"upload_checks_pending","logged_in":true,"account":"DEMO"])
                model.receive(["type":"snapshot","counts":["uploaded":1,"upload_quarantined":1],"run_attempts":2,"jobs":[
                    ["id":"DEMO1","title":"界面自检：结果未明的上传已跳过，其他论文继续处理","doi":"10.0000/recovery","state":"upload_quarantined","acceptance":"not_verified"]]])
                model.appendLog("以上为界面测试数据，未登录真实账号、未上传。")
            }
            if scene == "sidebar-hidden-error" || scene == "header-error-compact" {
                window.setContentSize(NSSize(width:880,height:660))
                model.showingRequest=false
                model.receive(["type":"state","state":"needs_review","reason":"unexpected_redirect","logged_in":false])
                model.started=Date()
            }
            if scene == "sidebar-hidden-request" {
                window.setContentSize(NSSize(width:880,height:660))
                model.showingRequest=true
            }
            if scene.hasPrefix("parity-request") {
                let fixturePath=ProcessInfo.processInfo.environment["HELPER_TEST_UI_FIXTURE"] ?? ""
                let fixture=(try? Data(contentsOf:URL(fileURLWithPath:fixturePath)))
                    .flatMap { try? JSONSerialization.jsonObject(with:$0) as? [String:Any] }
                checks["shared_ui_fixture_loaded"] = fixture?["synthetic_only"] as? Bool == true && fixture?["schema_version"] as? Int == 1
                model.showingRequest=true; model.loggedIn=false; model.aiEnabled=true
                personalModel.downloadDOI=""; personalModel.downloadDirectory="/Users/example/Downloads"
                personalModel.destinationMode="local"; personalModel.enableRequest=true
                personalModel.requestReward="10"; personalModel.requestCap="120"; personalModel.batchCap="200"
                personalModel.libraryJobs=[]; personalModel.libraryFilter="all"; personalModel.titleResults=[]
                if let event=fixture?["library_tasks"] as? [String:Any] { personalModel.receive(event) }
                checks["shared_ui_task_count"] = personalModel.libraryJobs.count == 3 && personalModel.libraryFilteredTotal == 3
                let size=scene == "parity-request-compact" ? ProductContract.minimum : ProductContract.standard
                window.setContentSize(NSSize(width:size[0],height:size[1]))
            }
            if scene.hasPrefix("columns-") {
                TaskColumnsLayout.testFrames=[:]
                model.loggedIn=true; model.account="DEMO"; model.state="ready"; model.currentPoints=1200
                let size=scene.hasSuffix("compact") ? ProductContract.minimum : ProductContract.standard
                window.setContentSize(NSSize(width:size[0],height:size[1]))
                model.showingRequest=scene.contains("library")
                if model.showingRequest {
                    personalModel.enableRequest=false; personalModel.destinationMode="local"; personalModel.downloadDOI=""
                    personalModel.receive(["type":"library_tasks","tasks":[
                        ["id":"COL1","doi":"10.1234/one","title":"A long research title checking consistent column starts across different states and actions — 长标题检查","state":"review","display_state":"需你处理","next_action":"reconcile","action_label":"立即核对"],
                        ["id":"COL2","doi":"10.1234/two","title":"Short title","state":"complete","display_state":"已保存，待确认","next_action":"none"],
                        ["id":"COL3","doi":"10.1234/three","title":"Third research article with a longer title spanning two lines and retaining the same action columns","state":"waiting","display_state":"等待全文","next_action":"open_request","action_label":"打开原帖","request_id":"DEMO3"]]])
                } else {
                    model.receive(["type":"snapshot","counts":["uploaded":1],"jobs":[
                        ["id":"COL1","doi":"10.1234/one","title":"A long research title checking consistent column starts across different states and actions — 长标题检查","state":"upload_quarantined"],
                        ["id":"COL2","doi":"10.1234/two","title":"Short title","state":"no_verified_pdf"],
                        ["id":"COL3","doi":"10.1234/three","title":"Third research article with a longer title spanning two lines and retaining the same action columns","state":"uploaded"]]])
                }
            }
            if scene.hasPrefix("help-details-") {
                let updating=scene == "help-details-updated-compact"
                let unknown=scene == "help-details-unknown-compact" || updating
                let acceptance=scene == "help-details-pending-compact" ? "pending" : scene == "help-details-accepted-compact" ? "accepted" : "not_verified"
                let detailJob=Job(id:"DEMO1",title:"示例：已核验的开放获取论文",doi:"10.1234/verified-example",
                                  state:unknown ? "upload_quarantined" : "uploaded",acceptance:acceptance)
                model.loggedIn=true; model.state="ready"
                model.jobs=[detailJob]
                let openDetail=HelpTaskDetails(job:detailJob,model:model)
                window.contentView=NSHostingView(rootView:openDetail
                    .background(Color(nsColor:.windowBackgroundColor)).preferredColorScheme(.light))
                window.setContentSize(NSSize(width:ProductContract.minimum[0],height:ProductContract.minimum[1]))
                checks["help_details_review_section_matches_upload_fact"] = (HelpUploadPresentation.requesterReview(state:detailJob.state,acceptance:detailJob.acceptance) != nil) == !unknown
                if updating {
                    DispatchQueue.main.asyncAfter(deadline:.now()+0.25) { [self] in
                        model.receive(["type":"snapshot","jobs":[["id":"DEMO1","title":"示例：已核验的开放获取论文","doi":"10.1234/verified-example","state":"uploaded","acceptance":"pending"]]])
                        checks["help_open_sheet_updates_without_reopening"] = openDetail.latestJob.state == "uploaded"
                            && HelpUploadPresentation.requesterReview(state:openDetail.latestJob.state,acceptance:openDetail.latestJob.acceptance) == workspaceLabel("help_review_pending","等待求助者审核")
                    }
                }
            }
            window.contentView?.layoutSubtreeIfNeeded()
            let stress = scene == "library-stress"
            var stressTicks=0
            let stressStart=Date()
            if stress {
                // Real main-run-loop updates, reordering and resizing without
                // touching a live session, foreground window or network job.
                for tick in 1...30 {
                    DispatchQueue.main.asyncAfter(deadline:.now()+Double(tick)*0.1) { [self] in
                        personalModel.libraryJobs.reverse()
                        model.currentPoints=1200+tick
                        personalModel.appendLog("界面压力测试 \(tick)")
                        window.setContentSize(NSSize(width:tick % 2 == 0 ? 880 : 1080,height:760))
                        window.contentView?.layoutSubtreeIfNeeded()
                        stressTicks += 1
                    }
                }
            }
            DispatchQueue.main.asyncAfter(deadline:.now()+(stress ? 4 : 1)) { [self] in
                if scene.hasPrefix("columns-") {
                    let prefix=scene.contains("library") ? "library-columns-" : "help-columns-"
                    let expected=[prefix+"header",prefix+"COL1",prefix+"COL2",prefix+"COL3"]
                    let measured=expected.compactMap { TaskColumnsLayout.testFrames[$0] }
                    let header=TaskColumnsLayout.testFrames[prefix+"header"] ?? []
                    checks["task_columns_all_cells_measured"] = measured.count == 4 && measured.allSatisfy { $0.count == 4 }
                    checks["task_columns_header_and_rows_align"] = header.count == 4 && measured.allSatisfy { row in
                        row.count == 4 && zip(row,header).allSatisfy { abs($0.minX-$1.minX)<0.5 && abs($0.width-$1.width)<0.5 }
                    }
                    checks["task_columns_no_horizontal_overlap"] = measured.count == 4 && measured.allSatisfy { row in
                        zip(row,row.dropFirst()).allSatisfy { $0.maxX+TaskColumnsLayout.gap <= $1.minX+0.5 }
                    }
                    checks["task_columns_title_keeps_usable_width"] = measured.count == 4 && measured.allSatisfy { ($0.first?.width ?? 0)>=150 }
                    checks["task_columns_fixed_status_actions_details"] = measured.count == 4 && measured.allSatisfy { row in
                        row.count == 4 && abs(row[1].width-TaskColumnsLayout.number("status_width"))<0.5
                            && abs(row[2].width-TaskColumnsLayout.number("action_width"))<0.5
                            && abs(row[3].width-TaskColumnsLayout.number("details_width"))<0.5
                    }
                    if scene.contains("library") {
                        checks["task_columns_missing_primary_keeps_cell"] = TaskColumnsLayout.testFrames["library-columns-COL2"]?.count == 4
                    }
                }
                if scene.hasPrefix("theme-") {
                    let frames=SidebarColumn.testFrames, bounds=SidebarColumn.testBounds
                    checks["sidebar_all_groups_inside"] = frames.count == 10 && frames.allSatisfy { bounds.insetBy(dx:-0.5,dy:-0.5).contains($0) }
                    checks["sidebar_groups_do_not_overlap"] = zip(frames,frames.dropFirst()).allSatisfy { $0.maxY <= $1.minY }
                    checks["sidebar_spare_height_distributed"] = abs((frames.last?.maxY ?? 0)-bounds.maxY) < 1
                    checks["shared_book_bridge_artwork_loaded"] = BrandArtwork.image.isValid
                    if scene.contains("celebration"), !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion {
                        checks["confetti_canvas_fills_records"] = CelebrationProfile.testCanvasSize.width > 550 && CelebrationProfile.testCanvasSize.height > 200
                    }
                }
                if stress {
                    checks["live_updates_remain_responsive"] = stressTicks == 30 && Date().timeIntervalSince(stressStart) < 6
                    checks["stable_task_identity"] = Set(personalModel.libraryJobs.map { LibraryRowIdentity(data:$0).id }).count == 30
                }
                if let path=ProcessInfo.processInfo.environment["HELPER_TEST_DIR"] {
                    let folder=URL(fileURLWithPath:path)
                    if let view=window.contentView, let bitmap=view.bitmapImageRepForCachingDisplay(in:view.bounds) {
                        view.cacheDisplay(in:view.bounds,to:bitmap)
                        if let data=bitmap.representation(using:.png,properties:[:]) { try? data.write(to:folder.appendingPathComponent("ui.png")) }
                    }
                    if let data=try? JSONSerialization.data(withJSONObject:checks,options:[.prettyPrinted,.sortedKeys]) {
                        try? data.write(to:folder.appendingPathComponent("ui-checks.json"))
                    }
                }
                NSApp.terminate(nil)
            }
        }
    }
}

@main struct HelperApplication {
static func main() {
let app=NSApplication.shared
app.setActivationPolicy(CommandLine.arguments.contains("--self-test") ? .prohibited : .regular)
let delegate=Delegate()
app.delegate=delegate
let mainMenu=NSMenu()
let menuItem=NSMenuItem()
mainMenu.addItem(menuItem)
let appMenu=NSMenu()
appMenu.addItem(withTitle:"退出文献桥",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
menuItem.submenu=appMenu
let editItem=NSMenuItem()
mainMenu.addItem(editItem)
let editMenu=NSMenu(title:"编辑")
editMenu.addItem(withTitle:"复制",action:#selector(NSText.copy(_:)),keyEquivalent:"c")
editMenu.addItem(withTitle:"粘贴",action:#selector(NSText.paste(_:)),keyEquivalent:"v")
editMenu.addItem(withTitle:"全选",action:#selector(NSText.selectAll(_:)),keyEquivalent:"a")
editItem.submenu=editMenu
app.mainMenu=mainMenu
app.run()
}
}
