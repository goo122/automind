import { inventoryTasks } from "@/api/disposition";

export type TaskMemory = {
  expires: number;
  vin?: string;
  inventory?: string;
  period?: "本月" | "近30天";
  pending?: "理赔" | "交割" | "车况";
};

export const lifetime = 15 * 60_000;

export function restoreMemory(key: string): TaskMemory | undefined {
  const raw = sessionStorage.getItem(key);
  if (!raw) return;
  try {
    const saved = JSON.parse(raw);
    if (Number.isFinite(saved.expires) && saved.expires > Date.now() &&
      saved.expires <= Date.now() + lifetime &&
      (!saved.vin || /^[A-Z0-9]{16,17}$/.test(saved.vin)) &&
      (!saved.inventory || /^[a-f0-9-]{36}$/.test(saved.inventory)) &&
      (!saved.period || ["本月", "近30天"].includes(saved.period)) &&
      (!saved.pending || ["理赔", "交割", "车况"].includes(saved.pending))) {
      return saved;
    }
  } catch {
    // Discard invalid tab state.
  }
  sessionStorage.removeItem(key);
}

export const explicitVehicle = /[a-z0-9]*[a-z][a-z0-9]{5,}|\d{10,}|VIN|车架号|换辆|换一辆|另一辆|换车|其他车|别的车|订单号|成交单|拍卖单/i;

export async function followUp(text: string, memory: TaskMemory | undefined, tenant: string, project: string) {
  if (!memory) return text;
  if (memory.pending && /^[A-Z0-9]{16,17}$/i.test(text)) return text + " 查询" + memory.pending;
  if (explicitVehicle.test(text)) return text;
  const q = text.replace(/\s/g, "");
  if (memory.period) {
    const change = q.match(/^(?:换成|改为|改成|那|再看|看看)?(本月|近30天)(?:呢|的呢)?[？?]?$/);
    if (change) return change[1] + "经营情况";
    if (/^(?:再|继续|那|同一周期|同期|刚才)/.test(q) && /成交率|成交量|经营情况|下降原因/.test(q)
      && !/月|年|天|周|季度/.test(q)) return memory.period + "成交率，" + text;
  }
  if (memory.inventory && /^(?:再筛|继续筛|只看|只要|限定|改为|改成|加上|其中)/.test(q)
    && /库龄|天|SOH|电池健康|纯电|插混|燃油|新能源|城市[:：]|地区[:：]/i.test(q)) {
    const { criteria: c } = await inventoryTasks(tenant, project).get(memory.inventory);
    if (c.exact_vin || c.deal_no) throw new Error("请重新指定库存筛选范围");
    const fuels: Record<string, string> = { new: "新能源", ev: "纯电", phev: "插混", ice: "燃油" };
    const filters = [
      /\d+天/.test(q) ? "" : "满" + c.minimum_days + "天",
      /SOH|电池健康/i.test(q) || !c.soh_below ? "" : "SOH低于" + c.soh_below + "%",
      /纯电|插混|燃油|新能源/.test(q) || !c.fuel ? "" : fuels[c.fuel],
      /城市[:：]|地区[:：]/.test(q) || !c.region ? "" : "地区：" + c.region,
    ].filter(Boolean);
    return ["分析库存", ...filters, text].join("，");
  }
  if (memory.vin && !/库存|库龄|积压|在拍|在库|成交率|成交量|经营情况|压库|专题|报告|周报|月报|日报/.test(q)
    && /这辆|这台|该车|它的|刚才的车|理赔|车况|交割|里程|SOH|电池健康|同城成交|调价|工单|底价|保留价/i.test(q)) {
    return memory.vin + " " + text;
  }
  return text;
}
