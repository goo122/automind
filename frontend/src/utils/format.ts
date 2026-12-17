import { getLabel } from "@/utils/labels";

export function formatDateTime(value: string | null | undefined): string {
  if (!value) {
    return "-";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");
  return `${y}-${m}-${d} ${hh}:${mm}`;
}

export function formatRelativeTime(value: string | null | undefined): string {
  if (!value) {
    return "-";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  const diffMs = Date.now() - date.getTime();
  if (diffMs < 0) {
    return formatDateTime(value);
  }
  const diffMin = Math.floor(diffMs / 60_000);
  if (diffMin < 1) return "刚刚";
  if (diffMin < 60) return `${diffMin} 分钟前`;
  const diffHour = Math.floor(diffMin / 60);
  if (diffHour < 24) return `${diffHour} 小时前`;
  const diffDay = Math.floor(diffHour / 24);
  if (diffDay < 7) return `${diffDay} 天前`;
  return formatDateTime(value);
}

export function formatRemainingTime(expiresAt: string | null | undefined): string {
  if (!expiresAt) {
    return "";
  }
  const target = new Date(expiresAt).getTime();
  if (Number.isNaN(target)) {
    return "";
  }
  const diffMs = target - Date.now();
  if (diffMs <= 0) {
    return "已超时";
  }
  const diffMin = Math.floor(diffMs / 60_000);
  if (diffMin < 60) {
    return `剩余 ${diffMin} 分钟`;
  }
  const diffHours = Math.floor(diffMin / 60);
  if (diffHours < 48) {
    return `剩余 ${diffHours} 小时`;
  }
  return `剩余 ${Math.floor(diffHours / 24)} 天`;
}

export function formatYuan(value: number | string | null | undefined): string {
  if (value === null || value === undefined || value === "") {
    return "-";
  }
  const num = Number(value);
  if (Number.isNaN(num)) {
    return String(value);
  }
  if (Math.abs(num) >= 10000) {
    return `¥${(num / 10000).toFixed(2).replace(/\.?0+$/, "")} 万`;
  }
  return `¥${num.toLocaleString("zh-CN", { maximumFractionDigits: 2 })}`;
}

export function formatYuanExact(value: number | string | null | undefined): string {
  if (value === null || value === undefined || value === "") {
    return "-";
  }
  const num = Number(value);
  if (Number.isNaN(num)) {
    return String(value);
  }
  return `¥${num.toLocaleString("zh-CN", { maximumFractionDigits: 2 })}`;
}

export function microToYuan(micro: number | null | undefined): string {
  if (micro === null || micro === undefined) {
    return "¥0.00";
  }
  const yuan = micro / 1_000_000;
  if (yuan > 0 && yuan < 0.01) {
    return `¥${yuan.toFixed(4)}`;
  }
  return `¥${yuan.toFixed(2)}`;
}

export function formatPercent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "-";
  }
  return `${value.toFixed(digits)}%`;
}

export function formatNumber(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "-";
  }
  return value.toLocaleString("zh-CN");
}

export function formatCellValue(col: string, value: unknown): string {
  if (value === null || value === undefined || value === "") {
    return "-";
  }
  const lower = col.toLowerCase();
  if (typeof value === "string") {
    if (lower === "fuel_type") return getLabel("fuelType", value, value);
    if (lower === "deal_status") return getLabel("dealStatus", value, value);
    if (lower === "claim_category") return getLabel("claimCategory", value, value);
    if (lower === "status") {
      if (["in_stock", "in_auction", "sold", "withdrawn"].includes(value)) {
        return getLabel("vehicleStatus", value, value);
      }
      if (["open", "approved", "settled", "rejected"].includes(value)) {
        return getLabel("claimStatus", value, value);
      }
      return value;
    }
    if (lower === "condition_grade") return `${value} 级`;
    if (lower.endsWith("_at") || lower === "deal_date" || lower === "reported_at") {
      return value.length > 10 ? formatDateTime(value) : value;
    }
    return value;
  }
  if (typeof value === "number") {
    if (
      lower.includes("price") ||
      lower.includes("amount") ||
      lower.includes("yuan") ||
      lower.includes("cost")
    ) {
      return formatYuanExact(value);
    }
    if (lower.includes("soh") || lower.includes("rate") || lower.includes("pct")) {
      return `${Number(value.toFixed(1))}%`;
    }
    if (lower === "mileage_km") {
      return `${value.toLocaleString("zh-CN")} km`;
    }
    return value.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
  }
  if (typeof value === "boolean") {
    return value ? "是" : "否";
  }
  return String(value);
}

export function getGreetingByHour(): string {
  const hour = new Date().getHours();
  if (hour < 12) return "上午好";
  if (hour < 18) return "下午好";
  return "晚上好";
}

export function todayDateString(): string {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function beijingTodayDate(): Date {
  const t = new Date(Date.now() + 8 * 3600_000);
  return new Date(t.getUTCFullYear(), t.getUTCMonth(), t.getUTCDate());
}

export function shiftIsoDate(day: string, days: number): string {
  return new Date(Date.parse(day) + days * 86_400_000).toISOString().slice(0, 10);
}
