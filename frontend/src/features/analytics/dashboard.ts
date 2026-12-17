import type { components } from "@/api/generated/schema";

export type Board = components["schemas"]["Dashboard"];
export type Row = components["schemas"]["BoardRow"];
export type Period = Board["current"];
export type Dimension = "city" | "brand" | "model";
export type Panel = "sales" | "stock" | "region" | "service" | "ai";
export type Slice = { name: string; rows: Row[] };
export const panels: Record<Panel,string> = {
  sales: "经营总览", stock: "库存与新能源", region: "区域排行", service: "售后与交割", ai: "AI 使用",
};
export const labels: Record<string,string> = {
  completed: "成交", unsold: "流拍", cancelled: "取消", ice: "燃油", ev: "纯电", phev: "插混",
  in_auction: "在拍", in_stock: "在库", open: "待处理", in_progress: "处理中", closed: "已关闭",
  approved: "已批准", rejected: "已驳回", settled: "已结算", reserved: "预留", released: "已释放",
  unknown: "待核实", failed: "失败", battery_three_electric: "三电理赔", engine_transmission: "动力总成",
  structural_refund: "结构退车", general_warranty: "一般质保", battery_check: "电池检查",
  structural_recheck: "结构复检", warranty_repair: "质保维修", reconditioning: "整备", general_inspection: "常规检测",
};
export const label = (key: string) => labels[key] ?? key;
export const number = (n: number, digits = 2) => n.toLocaleString("zh-CN", { maximumFractionDigits: digits });
export const percent = (n: number, base: number) => base ? number(100*n/base) + "%" : "—";
export const amount = (rows: Row[]) => rows.reduce((sum, r) => sum + Math.round(Number(r.amount)*1e6), 0)/1e6;
export const calls = (rows: Row[]) => rows.reduce((sum,r) => sum + (r.calls ?? 0),0);
export const tokens = (rows: Row[]) => rows.reduce((sum,r) => sum + (r.tokens ?? 0),0);
export const won = (rows: Row[]) => rows.filter(r => r.status === "completed");
export const inPeriod = (rows: Row[], p: Period) => rows.filter(r => r.day && r.day >= p.start && r.day <= p.end);

export function groups(rows: Row[], key: (r: Row) => string, value = (items: Row[]) => items.length) {
  const buckets = new Map<string, Row[]>();
  for (const r of rows) {
    const name = key(r) || "未知";
    if (!buckets.has(name)) buckets.set(name, []);
    buckets.get(name)!.push(r);
  }
  return [...buckets].map(([name, items]) => ({ name, rows: items, value: value(items) }))
    .sort((a,b) => b.value-a.value || a.name.localeCompare(b.name,"zh-CN"));
}

export function change(current: Row[], base: Row[], period: Period, previous: Period, metric: string) {
  if (!period.confirmed || !previous.confirmed) return "覆盖未确认";
  if (!base.length || !current.length) return "缺少样本";
  const a = won(current), b = won(base);
  if (metric === "成交率") {
    const points = 100*(a.length/current.length - b.length/base.length);
    return (points > 0 ? "+" : "") + number(points) + " 个百分点";
  }
  if (metric === "成交金额" && [...a,...b].some(r => r.amount == null)) return "缺少成交价";
  const value = (rows: Row[]) => metric === "成交量" ? rows.length : amount(rows);
  if (!value(b)) return "基期为零";
  const delta = value(a)-value(b);
  return (delta > 0 ? "+" : "") + percent(delta,value(b));
}

export function timeline(rows: Row[], p: Period, ai: boolean) {
  const start = Date.parse(p.start), end = Date.parse(p.end);
  const day = 86400000;
  const width = Math.ceil(((end-start)/day+1)/12)*day;
  const iso = (time: number) => new Date(time).toISOString().slice(0,10);
  const points = [];
  for (let t=start;t<=end;t+=width) {
    const first = iso(t), last = iso(Math.min(end,t+width-day));
    const items = rows.filter(r => r.day && r.day>=first && r.day<=last);
    points.push({ name: first === last ? first : first + " 至 " + last, rows: items,
      caption: first.slice(5).replace("-","/"),
      values: ai ? [amount(items)] : ["completed","unsold","cancelled"].map(s => items.filter(r => r.status===s).length) });
  }
  return points;
}

export const columns = [
  ["day","日期"],["ref","单号 / 标识"],["city","城市"],["brand","品牌"],["model","车型"],
  ["category","分类"],["status","状态"],["amount","金额（元）"],["delivery","交割状态"],["age","库龄（天）"],
  ["soh","SOH（%）"],["hours","时长（小时）"],["calls","调用量"],["tokens","Token"],
  ["token_limit","Token 额度"],["cost_limit","费用额度（元）"],
] as const;

export function cell(row: Row, key: keyof Row) {
  const value = row[key];
  return key === "category" || key === "status" ? label(String(value)) : String(value ?? "");
}

export function exportRows(slice: Slice, start: string, end: string) {
  const quote = (s: string) => '"' + (/^\s*[=+@-]/.test(s) ? "'" : "") + s.replace(/"/g,'""') + '"';
  const lines = [columns.map(c => c[1]), ...slice.rows.map(row => columns.map(([key]) => cell(row,key)))];
  const csv = lines.map(line => line.map(quote).join(",")).join("\r\n");
  const url = URL.createObjectURL(new Blob(["\uFEFF"+csv], { type: "text/csv;charset=utf-8" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = `${slice.name}_${start}_${end}.csv`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url),1000);
}
