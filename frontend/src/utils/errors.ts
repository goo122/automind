import { ApiRequestError } from "@/api/types";

const JOB_ERROR_MESSAGES: Record<string, string> = {
  SCANNED_PDF_UNSUPPORTED:
    "检测到扫描版或无法提取文字的 PDF，请上传可复制文字的 PDF、Word 或文本文件，或前往「扫描件待校对」处理；当前生效版本不受影响。",
  OCR_REVIEW_REQUIRED:
    "检测到扫描版文档，已进入「扫描件待校对」队列等待人工校对；当前生效版本不受影响。",
  PARSE_TIMEOUT: "文档内容过多导致处理超时，建议拆分大文件或简化表格后点击「重新处理」。",
  PARSE_FAILED: "文档处理失败，请确认文件未损坏且为支持的 PDF、Word 或文本格式。",
  EMPTY_DOCUMENT: "未能从文件中读取到有效文字，请检查文档是否为空白文件。",
  MALWARE_DETECTED: "安全检查未通过，该文件已被拦截，无法上传使用。",
  BUDGET_EXCEEDED: "今日 AI 使用额度已达上限，暂无法处理新文档；请联系管理员调整额度或明日重试。",
  MODEL_CALL_FAILED: "AI 处理服务暂时不可用，请稍后点击「重新处理」。",
  S3_READ_FAILED: "未能读取到已上传的文件，请重新上传。",
  DOC_WITHDRAWN: "文档已被撤下，处理已取消。",
};

const API_ERROR_MESSAGES: Record<string, string> = {
  INVALID_CREDENTIALS: "邮箱或密码错误，请核对后重试。",
  ACCOUNT_LOCKED: "连续登录失败次数过多，账号已临时锁定，请稍后再试。",
  SESSION_EXPIRED: "登录状态已过期，请重新登录。",
  CSRF_INVALID: "安全校验已失效，请刷新页面或重新登录。",
  ACTION_FORBIDDEN: "您暂无执行此操作的权限，如需开通请联系管理员。",
  RESOURCE_NOT_FOUND: "目标内容不存在、已被撤下，或您暂无访问权限。",
  PRECONDITION_REQUIRED: "页面状态已更新，请刷新页面后重试。",
  IDEMPOTENCY_KEY_REQUIRED: "请求信息不完整，请刷新页面后重试。",
  REVISION_CONFLICT: "内容已被他人更新，请刷新获取最新信息后再保存。",
  BUSINESS_STATE_CHANGED: "车辆状态或保留价已变化，请刷新车辆证据后重新确认。",
  DISPOSITION_APPROVAL_PENDING: "该车辆已有待审批的调价申请，请查看原申请。",
  DISPOSITION_AMBIGUOUS_VIN: "匹配到多条同 VIN 记录，请先核对车辆档案。",
  DISPOSITION_BATCH_OLDER: "已有更新的同步批次，请重新核对批次时间。",
  DISPOSITION_EVIDENCE_INCOMPLETE: "车辆或成交数据还需核对，请补齐当日批次后重试。",
  WORK_ORDER_DUPLICATE: "这项故障已有相同的待审申请或未结工单，请先核对车辆历史。",
  WEEK_END_INVALID: "请选择已经结束的一个业务周的周日。",
  DELIVERY_CHANGED: "成交记录或台账已变更，请关闭窗口并刷新后核对。",
  DELIVERY_DATE: "截止日不能早于成交日。",
  DELIVERY_MATERIALS: "已登记的材料需保留核验记录。",
  INSPECTION_SOURCE: "请确认查定报告已完整校对、发布完成且仍是当前版本。",
  INSPECTION_INVALID: "请核对唯一 VIN、里程单位、车况等级及电池健康度。里程不能低于档案记录。",
  INSPECTION_VEHICLE: "当前业务线未匹配到唯一的在库或在拍车辆。",
  INSPECTION_SAMPLE: "模拟报告仅供预览。",
  INSPECTION_PENDING_PRICE: "该车有待审批的调价申请，请处理后重新比对。",
  SOURCE_CHANGED: "回答过程中相关制度文档刚被更新，请重新提问。",
  BUDGET_EXCEEDED: "今日 AI 使用额度已用完，请明日再试或联系管理员调整。",
  QUOTA_EXCEEDED: "今日 AI 额度尚未配置或已用完，请联系管理员核对当日预算。",
  CONCURRENCY_LIMIT_EXCEEDED: "当前咨询人数较多，请稍候片刻再试。",
  DATA_CLASS_FORBIDDEN: "当前安全策略不允许将该密级资料交由外部服务处理，请联系管理员调整配置。",
  FILE_TOO_LARGE: "上传文件大小不能超过 20MB。",
  UNSUPPORTED_MEDIA_TYPE: "不支持的文件格式，请上传 PDF、Word 或文本文件。",
  DEGRADED_FALLBACK: "检索服务繁忙，系统已自动切换备用检索方案。",
};

export function formatJobErrorMessage(
  errorCode: string | null | undefined,
  fallbackMessage?: string | null,
): string {
  if (!errorCode) {
    return fallbackMessage || "文档处理异常，请稍后重试。";
  }
  const mapped = JOB_ERROR_MESSAGES[errorCode];
  if (mapped) {
    return mapped;
  }
  if (fallbackMessage && /[\u4e00-\u9fa5]/.test(fallbackMessage)) {
    return fallbackMessage;
  }
  return "文档处理失败，请点击「重新处理」或联系管理员。";
}

export function formatApiErrorMessage(err: unknown, fallback = "操作未成功，请稍后重试"): string {
  if (err instanceof ApiRequestError) {
    const mapped = API_ERROR_MESSAGES[err.code];
    if (mapped) {
      return mapped;
    }
    if (err.message && /[\u4e00-\u9fa5]/.test(err.message)) {
      return err.message;
    }
    return fallback;
  }
  if (err instanceof Error && err.message && /[\u4e00-\u9fa5]/.test(err.message)) {
    return err.message;
  }
  return fallback;
}
