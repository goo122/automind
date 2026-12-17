import {
  PERM_PROJECT_AGENT_APPROVAL_DECIDE,
  PERM_PROJECT_AGENT_PRICE_ADJUST,
  PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
  PERM_PROJECT_AUDIT_READ,
  PERM_PROJECT_DOC_UPLOAD,
  PERM_PROJECT_KB_MANAGE,
  PERM_PROJECT_KB_READ,
  PERM_PROJECT_MEMBER_READ,
  PERM_PROJECT_QA_QUERY,
  PERM_TENANT_AUDIT_READ,
  PERM_TENANT_MEMBER_READ,
  type Permission,
} from "@/utils/permissions";

export type TagType = "primary" | "success" | "warning" | "danger" | "info";

export type LabelKind =
  | "memberStatus"
  | "dataClass"
  | "modelType"
  | "dataRegion"
  | "endpointClass"
  | "provider"
  | "approval"
  | "agentRun"
  | "riskLevel"
  | "riskTag"
  | "priority"
  | "workOrder"
  | "issueType"
  | "tool"
  | "document"
  | "job"
  | "version"
  | "ocr"
  | "kbStatus"
  | "auditResult"
  | "auditAction"
  | "resourceType"
  | "fuelType"
  | "dealStatus"
  | "vehicleStatus"
  | "claimCategory"
  | "claimStatus"
  | "analyticsColumn"
  | "fieldKey"
  | "analyticsStatus";

interface LabelMeta {
  label: string;
  tagType?: TagType;
  dotColor?: string;
}

const DICTIONARIES: Record<LabelKind, Record<string, LabelMeta>> = {
  memberStatus: {
    active: { label: "正常", tagType: "success", dotColor: "#10b981" },
    disabled: { label: "已停用", tagType: "info", dotColor: "#94a3b8" },
  },
  dataClass: {
    public: { label: "公开级", tagType: "info", dotColor: "#64748b" },
    internal: { label: "内部级", tagType: "primary", dotColor: "#2563eb" },
    confidential: { label: "机密级", tagType: "warning", dotColor: "#d97706" },
    restricted: { label: "绝密级", tagType: "danger", dotColor: "#ef4444" },
  },
  modelType: {
    chat: { label: "对话模型", tagType: "primary" },
    embedding: { label: "检索向量模型", tagType: "info" },
    reranker: { label: "精排模型", tagType: "warning" },
  },
  dataRegion: {
    "cn-local": { label: "本地私有", tagType: "success" },
    "cn-deepseek": { label: "国内节点", tagType: "primary" },
    "cn-dashscope": { label: "国内节点", tagType: "primary" },
    "cn-beijing": { label: "北京节点", tagType: "primary" },
    "cn-shanghai": { label: "上海节点", tagType: "primary" },
    "cn-hangzhou": { label: "杭州节点", tagType: "primary" },
    local: { label: "本地私有", tagType: "success" },
    global: { label: "海外节点", tagType: "warning" },
  },
  endpointClass: {
    local: { label: "本地部署", tagType: "success" },
    private: { label: "私有部署", tagType: "success" },
    domestic: { label: "国内云端", tagType: "primary" },
    managed: { label: "托管服务", tagType: "primary" },
    vpc: { label: "专有网络", tagType: "success" },
    external: { label: "外部云端", tagType: "warning" },
    public: { label: "公有云", tagType: "info" },
  },
  provider: {
    deepseek: { label: "深度求索", tagType: "primary" },
    qwen: { label: "通义千问", tagType: "primary" },
    dashscope: { label: "通义服务", tagType: "primary" },
    fake: { label: "模拟服务", tagType: "info" },
    local: { label: "本地引擎", tagType: "success" },
    openai: { label: "云端服务", tagType: "info" },
  },
  approval: {
    pending_approval: { label: "待审批", tagType: "warning", dotColor: "#d97706" },
    approved_executed: { label: "已生效", tagType: "success", dotColor: "#10b981" },
    rejected: { label: "已驳回", tagType: "danger", dotColor: "#ef4444" },
    failed: { label: "执行失败", tagType: "danger", dotColor: "#ef4444" },
    expired: { label: "已过期", tagType: "info", dotColor: "#94a3b8" },
  },
  agentRun: {
    executed: { label: "已完成", tagType: "success", dotColor: "#10b981" },
    pending_approval: { label: "已提交审批", tagType: "warning", dotColor: "#d97706" },
    rejected: { label: "已拒绝", tagType: "danger", dotColor: "#ef4444" },
  },
  riskLevel: {
    read: { label: "即时查询", tagType: "success", dotColor: "#10b981" },
    write: { label: "需审批", tagType: "warning", dotColor: "#d97706" },
  },
  riskTag: {
    normal: { label: "常规", tagType: "info", dotColor: "#64748b" },
    elevated: { label: "关注", tagType: "warning", dotColor: "#d97706" },
    high: { label: "高风险", tagType: "danger", dotColor: "#ef4444" },
  },
  priority: {
    low: { label: "低", tagType: "info", dotColor: "#94a3b8" },
    normal: { label: "普通", tagType: "primary", dotColor: "#2563eb" },
    high: { label: "高", tagType: "warning", dotColor: "#d97706" },
    urgent: { label: "紧急", tagType: "danger", dotColor: "#ef4444" },
  },
  workOrder: {
    open: { label: "待处理", tagType: "warning", dotColor: "#d97706" },
    in_progress: { label: "处理中", tagType: "primary", dotColor: "#2563eb" },
    closed: { label: "已关闭", tagType: "success", dotColor: "#10b981" },
  },
  issueType: {
    battery_check: { label: "三电/电池检测" },
    structural_recheck: { label: "结构件复检" },
    after_sales_prep: { label: "售后整备" },
    reconditioning: { label: "售后整备" },
    warranty_repair: { label: "质保维修" },
    general: { label: "常规售后" },
    general_inspection: { label: "常规售后" },
  },
  tool: {
    lookup_vin_inspection: { label: "车辆查定与电池查询" },
    query_auction_deal_summary: { label: "拍卖成交汇总查询" },
    query_warranty_claims: { label: "售后质保理赔查询" },
    query_delivery_status: { label: "交割台账与缺件查询" },
    create_after_sales_work_order: { label: "创建售后工单" },
    adjust_vehicle_reserve_price: { label: "调整车辆保留价" },
  },
  document: {
    active: { label: "生效中", tagType: "success", dotColor: "#10b981" },
    pending: { label: "处理中", tagType: "warning", dotColor: "#d97706" },
    withdrawn: { label: "已撤下", tagType: "info", dotColor: "#94a3b8" },
  },
  job: {
    queued: { label: "排队中", tagType: "info", dotColor: "#64748b" },
    running: { label: "处理中", tagType: "primary", dotColor: "#2563eb" },
    succeeded: { label: "已完成", tagType: "success", dotColor: "#10b981" },
    failed: { label: "处理失败", tagType: "danger", dotColor: "#ef4444" },
    dead_letter: { label: "处理失败", tagType: "danger", dotColor: "#ef4444" },
    cancelled: { label: "已取消", tagType: "info", dotColor: "#94a3b8" },
  },
  version: {
    published: { label: "当前生效", tagType: "success", dotColor: "#10b981" },
    superseded: { label: "历史版本", tagType: "info", dotColor: "#94a3b8" },
    archived: { label: "已归档", tagType: "info", dotColor: "#94a3b8" },
    failed: { label: "处理失败", tagType: "danger", dotColor: "#ef4444" },
    pending: { label: "处理中", tagType: "warning", dotColor: "#d97706" },
  },
  ocr: {
    pending_review: { label: "待校对", tagType: "warning", dotColor: "#d97706" },
    approved: { label: "已通过", tagType: "success", dotColor: "#10b981" },
    rejected: { label: "已驳回", tagType: "danger", dotColor: "#ef4444" },
    published: { label: "已发布", tagType: "success", dotColor: "#10b981" },
  },
  kbStatus: {
    active: { label: "可用", tagType: "success", dotColor: "#10b981" },
    inactive: { label: "已停用", tagType: "info", dotColor: "#94a3b8" },
    archived: { label: "已归档", tagType: "info", dotColor: "#94a3b8" },
  },
  auditResult: {
    allowed: { label: "成功", tagType: "success", dotColor: "#10b981" },
    success: { label: "成功", tagType: "success", dotColor: "#10b981" },
    succeeded: { label: "成功", tagType: "success", dotColor: "#10b981" },
    denied: { label: "已拒绝", tagType: "warning", dotColor: "#d97706" },
    failed: { label: "失败", tagType: "danger", dotColor: "#ef4444" },
  },
  auditAction: {
    "document.upload": { label: "上传文档" },
    "document.version_upload": { label: "更新文档版本" },
    "document.withdraw": { label: "撤下文档" },
    "document.job_retry": { label: "重试文档处理" },
    "kb.create": { label: "新建知识库" },
    "kb.index_rebuild": { label: "重建知识库检索" },
    "qa.query": { label: "智能问答" },
    "analytics.text2sql_queried": { label: "经营数据查询" },
    "analytics.text2sql_rejected": { label: "经营查询拦截" },
    "agent.run": { label: "业务办理执行" },
    "agent.approval.create": { label: "提交审批申请" },
    "agent.approval.decide": { label: "审批处理" },
    "member.upsert": { label: "调整成员权限" },
    "member.delete": { label: "移除成员" },
    "tenant_member.upsert": { label: "调整集团成员" },
    "tenant_member.delete": { label: "移除集团成员" },
    "project_member.upsert": { label: "调整业务线成员" },
    "project_member.delete": { label: "移除业务线成员" },
    "project.create": { label: "新建业务线" },
    "ai_settings.update": { label: "更新 AI 配置" },
    "auth.login": { label: "账号登录" },
    "auth.logout": { label: "安全退出" },
    "auth.password_change": { label: "修改密码" },
    "ocr.review.decide": { label: "扫描件校对" },
    "ocr.review.simulate": { label: "生成待校对示例" },
  },
  resourceType: {
    document: { label: "文档" },
    document_version: { label: "文档版本" },
    knowledge_base: { label: "知识库" },
    member: { label: "成员" },
    tenant_member: { label: "集团成员" },
    project_member: { label: "业务线成员" },
    project: { label: "业务线" },
    tenant: { label: "集团" },
    ai_settings: { label: "AI 配置" },
    project_ai_settings: { label: "AI 配置" },
    analytics_text2sql: { label: "经营分析" },
    agent_approval: { label: "业务审批" },
    work_order: { label: "售后工单" },
    conversation: { label: "问答会话" },
    ocr_review: { label: "扫描件校对" },
    index_rebuild_job: { label: "检索重建任务" },
    auth_session: { label: "登录会话" },
    user: { label: "账号" },
  },
  fuelType: {
    ice: { label: "燃油" },
    ev: { label: "纯电" },
    phev: { label: "插混" },
  },
  dealStatus: {
    completed: { label: "已成交", tagType: "success", dotColor: "#10b981" },
    unsold: { label: "流拍", tagType: "warning", dotColor: "#d97706" },
    cancelled: { label: "已取消", tagType: "info", dotColor: "#94a3b8" },
  },
  vehicleStatus: {
    in_stock: { label: "在库", tagType: "primary", dotColor: "#2563eb" },
    in_auction: { label: "在拍", tagType: "warning", dotColor: "#d97706" },
    sold: { label: "已售出", tagType: "success", dotColor: "#10b981" },
    withdrawn: { label: "已下架", tagType: "info", dotColor: "#94a3b8" },
  },
  claimCategory: {
    battery_three_electric: { label: "三电质保" },
    engine_transmission: { label: "动力总成" },
    structural_refund: { label: "结构件退换" },
    general_warranty: { label: "常规质保" },
  },
  claimStatus: {
    open: { label: "受理中", tagType: "warning", dotColor: "#d97706" },
    approved: { label: "已核准", tagType: "primary", dotColor: "#2563eb" },
    settled: { label: "已结案", tagType: "success", dotColor: "#10b981" },
    rejected: { label: "已驳回", tagType: "danger", dotColor: "#ef4444" },
  },
  analyticsColumn: {
    vin: { label: "车架号" },
    plate_no: { label: "车牌号" },
    brand: { label: "品牌" },
    model_name: { label: "车型" },
    model_year: { label: "年款" },
    fuel_type: { label: "能源类型" },
    mileage_km: { label: "里程(公里)" },
    condition_grade: { label: "车况评级" },
    battery_soh: { label: "电池健康度(%)" },
    reserve_price_yuan: { label: "保留价(元)" },
    final_price_yuan: { label: "成交价(元)" },
    inventory_days: { label: "库龄(天)" },
    region: { label: "城市" },
    status: { label: "状态" },
    updated_at: { label: "更新时间" },
    deal_no: { label: "成交单号" },
    deal_status: { label: "成交状态" },
    delivery_days: { label: "交割天数" },
    deal_date: { label: "成交日期" },
    claim_no: { label: "理赔单号" },
    claim_category: { label: "理赔类别" },
    claim_amount_yuan: { label: "理赔金额(元)" },
    reported_at: { label: "报案日期" },
    count: { label: "数量" },
    cnt: { label: "数量" },
    deal_count: { label: "成交台次" },
    total_deals: { label: "成交台次" },
    vehicle_count: { label: "车辆数" },
    claim_count: { label: "理赔单数" },
    avg_final_price: { label: "平均成交价(元)" },
    avg_final_price_yuan: { label: "平均成交价(元)" },
    avg_price: { label: "平均成交价(元)" },
    avg_reserve_price: { label: "平均保留价(元)" },
    avg_reserve_price_yuan: { label: "平均保留价(元)" },
    total_claim_amount: { label: "累计理赔金额(元)" },
    total_claim_amount_yuan: { label: "累计理赔金额(元)" },
    total_amount: { label: "累计金额(元)" },
    avg_delivery_days: { label: "平均交割天数" },
  },
  fieldKey: {
    vin: { label: "车架号" },
    plate_no: { label: "车牌号" },
    brand: { label: "品牌" },
    model_name: { label: "车型" },
    model_year: { label: "年款" },
    fuel_type: { label: "能源类型" },
    mileage_km: { label: "里程(公里)" },
    condition_grade: { label: "车况评级" },
    battery_soh: { label: "电池健康度" },
    reserve_price_yuan: { label: "保留价" },
    new_reserve_price_yuan: { label: "新保留价" },
    previous_reserve_price_yuan: { label: "原保留价" },
    final_price_yuan: { label: "成交价" },
    order_no: { label: "工单编号" },
    work_order_id: { label: "工单编号" },
    issue_type: { label: "问题类型" },
    priority: { label: "优先级" },
    description: { label: "处理说明" },
    estimated_cost_yuan: { label: "预估费用" },
    reason: { label: "原因说明" },
    status: { label: "状态" },
    region: { label: "城市" },
    deal_count: { label: "成交台次" },
    completed_deals: { label: "成交台次" },
    avg_final_price_yuan: { label: "平均成交价" },
    avg_delivery_days: { label: "平均交割天数" },
    claims: { label: "理赔记录" },
    summary: { label: "汇总信息" },
    row_count: { label: "结果行数" },
    execution_ms: { label: "耗时(毫秒)" },
    title: { label: "标题" },
    version_no: { label: "版本号" },
    role: { label: "角色" },
    email: { label: "邮箱" },
  },
  analyticsStatus: {
    succeeded: { label: "查询完成", tagType: "success", dotColor: "#10b981" },
    rejected: { label: "超出范围", tagType: "warning", dotColor: "#d97706" },
  },
};

function inferAuditActionFallback(raw: string): string {
  if (raw.startsWith("document.")) return "文档操作";
  if (raw.startsWith("kb.")) return "知识库操作";
  if (raw.startsWith("qa.")) return "智能问答";
  if (raw.startsWith("analytics.")) return "经营分析";
  if (raw.startsWith("agent.")) return "业务办理";
  if (raw.startsWith("member.") || raw.startsWith("tenant_member.") || raw.startsWith("project_member.")) {
    return "成员变更";
  }
  if (raw.startsWith("auth.")) return "账号安全";
  if (raw.startsWith("ocr.")) return "扫描件校对";
  return "业务操作";
}

function inferColumnFallback(raw: string): string {
  const lower = raw.toLowerCase();
  if (lower.includes("avg") && lower.includes("price")) return "平均价格(元)";
  if (lower.includes("sum") || lower.includes("total")) {
    if (lower.includes("amount") || lower.includes("price")) return "累计金额(元)";
    return "合计数量";
  }
  if (lower.includes("count") || lower.endsWith("_cnt")) return "数量";
  if (lower.includes("avg")) return "平均值";
  return "指标列";
}

export function getLabel(
  kind: LabelKind,
  value: string | null | undefined,
  fallback = "其他",
): string {
  if (!value) {
    return fallback;
  }
  const normalized = value.trim();
  const dict = DICTIONARIES[kind];
  if (normalized in dict) {
    return dict[normalized].label;
  }
  const lower = normalized.toLowerCase();
  if (lower in dict) {
    return dict[lower].label;
  }
  if (kind === "dataRegion" && lower.startsWith("cn-")) {
    return "国内节点";
  }
  if (kind === "auditAction") {
    return inferAuditActionFallback(lower);
  }
  if (kind === "analyticsColumn") {
    return inferColumnFallback(lower);
  }
  return fallback;
}

export function getTagType(kind: LabelKind, value: string | null | undefined): TagType {
  if (!value) {
    return "info";
  }
  const dict = DICTIONARIES[kind];
  const entry = dict[value.trim()] ?? dict[value.trim().toLowerCase()];
  return entry?.tagType ?? "info";
}

export function getDotColor(kind: LabelKind, value: string | null | undefined): string {
  if (!value) {
    return "#94a3b8";
  }
  const dict = DICTIONARIES[kind];
  const entry = dict[value.trim()] ?? dict[value.trim().toLowerCase()];
  if (entry?.dotColor) {
    return entry.dotColor;
  }
  const type = entry?.tagType;
  if (type === "success") return "#10b981";
  if (type === "warning") return "#d97706";
  if (type === "danger") return "#ef4444";
  if (type === "primary") return "#2563eb";
  return "#94a3b8";
}

export const AUDIT_ACTION_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "document.upload", label: "上传文档" },
  { value: "document.version_upload", label: "更新文档版本" },
  { value: "document.withdraw", label: "撤下文档" },
  { value: "qa.query", label: "智能问答" },
  { value: "analytics.text2sql_queried", label: "经营数据查询" },
  { value: "agent.run", label: "业务办理执行" },
  { value: "agent.approval.decide", label: "审批处理" },
  { value: "member.upsert", label: "调整成员权限" },
  { value: "member.delete", label: "移除成员" },
  { value: "ai_settings.update", label: "更新 AI 配置" },
];

export const ROLE_DESCRIPTIONS: Record<string, string> = {
  project_admin: "可管理当前业务线成员、知识库、AI 配置及审批调价与工单",
  analyst: "可使用智能问答、经营分析，并发起调价或售后工单申请",
  operator: "可上传与维护知识库文档，发起常规售后工单",
  auditor: "可查阅知识库资料及合规操作记录",
  tenant_owner: "拥有集团全部业务线、成员、安全与操作记录管理权限",
  tenant_admin: "可新建业务线、管理集团成员、查看 AI 用量与操作记录",
  tenant_member: "集团基础成员，具体功能取决于所属业务线角色",
};

export interface CapabilityGroup {
  name: string;
  description: string;
  enabled: boolean;
}

export function summarizeCapabilities(perms: ReadonlySet<Permission>): CapabilityGroup[] {
  return [
    {
      name: "智能问答与经营分析",
      description: "向 AI 助手咨询制度规范、查询拍卖与库存经营数据",
      enabled: perms.has(PERM_PROJECT_QA_QUERY),
    },
    {
      name: "知识库资料查看",
      description: "浏览业务知识库文档及历史版本",
      enabled: perms.has(PERM_PROJECT_KB_READ),
    },
    {
      name: "文档上传与维护",
      description: "上传新制度文档、更新版本及校对扫描件",
      enabled: perms.has(PERM_PROJECT_DOC_UPLOAD),
    },
    {
      name: "业务申请发起",
      description: "发起售后工单或车辆保留价调整申请",
      enabled:
        perms.has(PERM_PROJECT_AGENT_WORK_ORDER_CREATE) ||
        perms.has(PERM_PROJECT_AGENT_PRICE_ADJUST),
    },
    {
      name: "业务审批决策",
      description: "核准或驳回工单与车辆调价申请",
      enabled: perms.has(PERM_PROJECT_AGENT_APPROVAL_DECIDE),
    },
    {
      name: "知识库与 AI 配置管理",
      description: "新建知识库、重建检索及调整 AI 模型与安全策略",
      enabled: perms.has(PERM_PROJECT_KB_MANAGE),
    },
    {
      name: "团队成员管理",
      description: "维护集团或业务线成员角色与访问权限",
      enabled: perms.has(PERM_PROJECT_MEMBER_READ) || perms.has(PERM_TENANT_MEMBER_READ),
    },
    {
      name: "操作记录审计",
      description: "查看业务线及集团关键业务操作记录",
      enabled: perms.has(PERM_PROJECT_AUDIT_READ) || perms.has(PERM_TENANT_AUDIT_READ),
    },
  ];
}
