import type { IntakeReference } from "@/api/afterSales";

export const steps = {
  orders: "历史工单", claims: "历史理赔", requests: "我的申请",
  cost: "最近维修费用", battery: "申请电池检查",
};
export type Step = keyof typeof steps;
export type IntakeContext = {
  source: IntakeReference;
  vin: string;
  step: Step;
  expires: number;
};

type PendingQuestion = { step: Step; expires: number; choices: IntakeReference[] };

function validSource(source: IntakeReference) {
  return ["vin", "deal", "order"].includes(source.type) && /^[A-Z0-9-]{1,32}$/.test(source.number);
}

export function readContext(key: string): IntakeContext | PendingQuestion | null {
  const raw = sessionStorage.getItem(key);
  if (!raw) return null;
  try {
    const item: IntakeContext | PendingQuestion = JSON.parse(raw);
    if (item.expires > Date.now() && Object.keys(steps).includes(item.step)) {
      if ("choices" in item) {
        if (item.choices.every(validSource)) return item;
      } else if (validSource(item.source) && item.vin) return item;
    }
  } catch { /* Discard obsolete session data. */ }
  sessionStorage.removeItem(key);
  return null;
}

export function parseFollowUp(input: string) {
  const question = input.trim().toUpperCase();
  const sources = new Map<string, IntakeReference>();
  for (const match of question.matchAll(/(?:VIN|车架号|成交单号?|工单号?)\s*[:：]?\s*([A-Z0-9-]+)|(?<![A-Z0-9-])(WO-[A-Z0-9-]+|DEAL-[A-Z0-9-]+|[A-Z0-9]{17})(?![A-Z0-9-])/g)) {
    const number = match[1] || match[2];
    const type = /^(成交|DEAL-)/.test(match[0]) ? "deal" : /^(工单|WO-)/.test(match[0]) ? "order" : "vin";
    sources.set(type + number, { type, number });
  }
  let step: Step | undefined;
  if (/费用|多少钱|花了|维修费/.test(question)) step = "cost";
  else if (/理赔|索赔/.test(question)) step = "claims";
  else if (/电池|三电/.test(question) && /检测|检查/.test(question)
    && !/不要|取消|无需|不申请|历史|进度|状态/.test(question)) step = "battery";
  else if (/申请|审批/.test(question)) step = "requests";
  else if (/工单|维修|报修/.test(question) && !/^工单号?\s*[:：]?\s*[A-Z0-9-]+$/.test(question)) step = "orders";
  return { step, sources: [...sources.values()] };
}
