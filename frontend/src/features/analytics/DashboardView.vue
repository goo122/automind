<template>
  <section ref="root" class="cockpit" data-testid="dashboard" v-loading="loading">
    <AnalyticsNavBar v-if="!full" />
    <header class="head">
      <div>
        <h1>经营驾驶舱</h1>
        <small v-if="board">数据读取于 {{ formatDateTime(board.as_of) }} · {{ ai ? "记账统计日" : board.batch || "批次未登记" }}</small>
      </div>
      <div class="actions">
        <el-button v-if="board?.sales" @click="$router.push('/insights')">经营决策</el-button>
        <el-button :disabled="!board || !main.rows.length" @click="drill(main)">查看明细</el-button>
        <el-button :disabled="!board || !main.rows.length" @click="exportRows(main,start,end)">导出 CSV</el-button>
        <el-button type="primary" @click="fullscreen">{{ full ? "退出全屏" : "全屏" }}</el-button>
      </div>
    </header>
    <nav aria-label="驾驶舱看板">
      <button v-for="key in available" :key="key" :aria-pressed="tab===key" @click="tab=key">{{ panels[key] }}</button>
    </nav>
    <div class="filters">
      <input v-model="start" aria-label="起始日期" type="date" @change="load()" />
      <span>至</span>
      <input v-model="end" aria-label="结束日期" type="date" @change="load()" />
      <template v-if="!ai">
        <select v-for="(name,key) in dimensions" :key="key" v-model="filters[key]" :aria-label="name">
          <option value="">全部{{ name }}</option>
          <option v-for="v in options[key]" :key="v" :value="v">{{ v }}</option>
        </select>
      </template>
      <el-button link type="primary" @click="load(true)">重置</el-button>
      <el-button link type="primary" @click="load()">刷新</el-button>
    </div>
    <el-alert v-if="error" :title="error" :closable="false" type="error" />
    <template v-if="board">
      <div class="scope">
        <template v-if="ai">
          {{ board.usage ? "本项目调用与结算用量" : "租户整体用量" }} · {{ board.budgets ? "预算为租户口径" : "租户预算仅限有审计权限的账号查看" }} · 仅按日期筛选
        </template>
        <template v-else>
          <span>{{ board.current.confirmed ? "拍卖周期已确认" : "拍卖覆盖未确认，仅统计已录入记录" }}</span>
          <span>库存快照 {{ board.snapshot || "日期待核实" }}，不随日期回溯</span>
        </template>
      </div>
      <div class="metrics">
        <button v-for="item in metrics" :key="item.name" @click="drill(item)" :data-testid="'kpi-'+item.name">
          <span>{{ item.name }} <b>↗</b></span>
          <strong>{{ item.value }}</strong>
          <small>{{ item.note }}</small>
        </button>
      </div>
      <article v-if="tab==='sales' || ai" class="trend">
        <div class="title">
          <h2>{{ ai ? "结算成本趋势 · 元" : "拍卖结果趋势 · 单" }}</h2>
          <div v-if="!ai" class="legend"><span v-for="(name,i) in outcome" :key="name"><i :class="'color'+i"></i>{{ name }}</span></div>
        </div>
        <div class="plot" v-if="main.rows.length">
          <button v-for="p in trend" :key="p.name" @click="drill(p)" :disabled="!p.rows.length"
            :title="p.name+' · '+(ai ? money(p.rows,6) : outcome.map((s,i)=>s+' '+p.values[i]).join(' / '))">
            <div class="stack">
              <small>{{ p.rows.length ? number(p.values.reduce((a,b)=>a+b,0),ai?6:0) : '—' }}</small>
              <i v-for="(n,i) in p.values" :key="i" :class="'color'+i" :style="{height:(max?75*n/max:0)+'%'}"></i>
            </div>
            <span>{{ p.caption }}</span>
          </button>
        </div>
        <p v-else class="empty">本期暂无记录</p>
        <div class="compare" v-if="!ai">
          <select v-model="compareMetric" aria-label="比较指标">
            <option>成交金额</option><option>成交量</option><option>成交率</option>
          </select>
          <button v-for="c in comparisons" :key="c.name" @click="drill(c)">
            {{ c.name }} <b>{{ c.value }}</b> · {{ c.p.start }} 至 {{ c.p.end }} ↗
          </button>
        </div>
        <small>横轴标记区间起始日，— 表示未录入。点击柱形核对明细。</small>
      </article>
      <article v-if="tab==='stock'" class="turnover">
        <h2>周转参考</h2>
        <button @click="drill({name:'期间成交', rows:completed})">期间成交 {{ completed.length }} 单</button>
        <span>÷ 当前库存 {{ stock.length }} 台</span>
        <strong>≈ {{ stock.length ? number(completed.length / stock.length) : '—' }} 次</strong>
        <small>缺少每日平均库存，仅作周转估算。</small>
      </article>
      <div class="grid">
        <article v-for="(chart,i) in charts" :key="chart.title" :class="'panel'+i">
          <div class="title"><h2>{{ chart.title }}</h2><small>{{ chart.unit || 'Token' }}</small></div>
          <div class="rank" v-if="chart.data.length">
            <button v-for="part in chart.data" :key="part.name" @click="drill({name:chart.title+' · '+part.name,rows:part.rows})">
              <span :title="part.name">{{ part.name }}</span>
              <div><i :style="{ width: (chart.peak ? 100*part.value/chart.peak : 0)+'%' }"></i></div>
              <b>{{ chart.unit === "元" && part.rows.some(r=>r.amount==null) ? "金额缺失" : number(part.value) }}</b>
            </button>
          </div>
          <p v-else class="empty">当前条件暂无记录</p>
        </article>
      </div>
      <details>
        <summary>指标口径与数据范围</summary>
        <p>成交率 = 成交单数 ÷ 全部拍卖单数，含流拍和取消。城市取业务记录的区域。环比取前一等长周期，同比取去年同月日。比较周期未确认、样本缺失或分母为零时不推算增长率。</p>
        <p>库存按在库、在拍车辆的当前保留价估值。SOH 仅含纯电和插混，均值排除缺失。售后按创建日，理赔按报案日。城市和品牌由车辆档案关联，未匹配项列为未知。工单时长为已关闭工单的处理小时数或未关闭工单的等待小时数，旧单无关闭时间时留空。</p>
        <p>交割按期间内已成交订单的当前台账统计，截止日之后未完成算逾期。未登记单计入完成率分母，排除在逾期率分母外。AI 按 UTC 记账日汇总，调用量含所有状态，仅统计已结算消耗。</p>
        <p>顶部导出对应本页主数据，依次为拍卖记录、库存、已成交单、理赔或 AI 用量。点击任一指标或图形可导出对应的完整明细。车辆仅展示 VIN 尾号。</p>
      </details>
    </template>
    <el-drawer :model-value="!!detail" :title="detail?.name" size="min(960px, 100%)" @close="detail=undefined">
      <template v-if="detail">
        <div class="title"><strong>共 {{ detail.rows.length }} 条</strong>
          <el-button :disabled="!detail.rows.length" type="primary" @click="exportDetail(detail)">导出明细 CSV</el-button>
        </div>
        <el-table :data="detail.rows.slice((page-1)*25,page*25)" data-testid="board-rows" max-height="65vh">
          <el-table-column v-for="[key,title] in detailColumns" :key="key" :label="title" :min-width="key==='ref'?165:120">
            <template #default="{ row }">{{ cell(row,key) || '—' }}</template>
          </el-table-column>
        </el-table>
        <el-pagination v-model:current-page="page" :page-size="25" :total="detail.rows.length" layout="prev, pager, next" hide-on-single-page />
      </template>
    </el-drawer>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { getDashboard } from "@/api/analytics";
import AnalyticsNavBar from "@/components/AnalyticsNavBar.vue";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import { formatDateTime } from "@/utils/format";
import {
  amount, calls, cell, change, columns, exportRows, groups, inPeriod, label, number, panels, percent,
  timeline, tokens, won, type Board, type Dimension, type Panel, type Row, type Slice,
} from "./dashboard";

const scope = useScopeStore();
const root = ref<HTMLElement>();
const full = ref(false);
const board = ref<Board>();
const loading = ref(false);
const error = ref("");
const tab = ref<Panel>("sales");
const start = ref(""), end = ref("");
const filters = reactive({ city: "", brand: "", model: "" });
const dimensions: Record<Dimension,string> = { city:"城市", brand:"品牌", model:"车型" };
const detail = ref<Slice>();
const page = ref(1);
const detailColumns = computed(() => columns.filter(([key]) =>
  detail.value?.rows.some(r => r[key] != null && r[key] !== "")));
const available = computed(() => (Object.keys(panels) as Panel[]).filter(p => {
  if (p === "ai") return board.value?.usage || board.value?.budgets;
  if (p === "service") return board.value?.claims;
  return board.value?.sales;
}));
const source = computed(() => {
  const b = board.value;
  return b ? [...inPeriod(b.sales ?? [], b.current), ...b.stock ?? [], ...b.claims ?? [], ...b.orders ?? []] : [];
});
function filtered(rows: Row[] = [], except?: Dimension) {
  return rows.filter(r => (Object.keys(filters) as Dimension[]).every(k =>
    k === except || !filters[k] || r[k] === filters[k]));
}
const options = computed(() => {
  const values = (key: Dimension) => [...new Set(filtered(source.value,key).map(r=>r[key]))].sort();
  return {city: values("city"),brand: values("brand"),model: values("model")};
});
const allSales = computed(() => filtered(board.value?.sales ?? []));
const sales = computed(() => board.value ? inPeriod(allSales.value, board.value.current) : []);
const completed = computed(() => won(sales.value));
const stock = computed(() => filtered(board.value?.stock ?? []));
const orders = computed(() => filtered(board.value?.orders ?? []));
const claims = computed(() => filtered(board.value?.claims ?? []));
const usage = computed(() => board.value?.usage ?? []);
const budgets = computed(() => board.value?.budgets ?? []);
const ai = computed(() => tab.value === "ai");
const aiRows = computed(() => board.value?.usage ? usage.value : budgets.value);
const main = computed<Slice>(() => ({
  name: panels[tab.value], rows: { sales:sales.value, stock:stock.value, region:completed.value,
    service:claims.value, ai:aiRows.value }[tab.value],
}));
const trend = computed(() => board.value ? timeline(ai.value ? aiRows.value : sales.value, board.value.current, ai.value) : []);
const max = computed(() => Math.max(0, ...trend.value.map(p => p.values.reduce((a,b)=>a+b,0))));
const outcome = ["成交","流拍","取消"];
const compareMetric = ref("成交金额");
const comparisons = computed(() => {
  const b = board.value;
  if (!b) return [];
  return [b.previous,b.annual].map((p,i) => {
    const rows = inPeriod(allSales.value,p);
    return { name:i ? "同比" : "环比", rows, p, value:change(sales.value,rows,b.current,p,compareMetric.value) };
  });
});

function money(rows: Row[], digits = 2) {
  return rows.some(r=>r.amount==null) ? "金额缺失" : "¥" + number(amount(rows),digits);
}
function mean(rows: Row[], key: "hours" | "age" | "soh") {
  const known = rows.filter(r=>r[key] != null);
  return known.length ? number(known.reduce((sum,r)=>sum+Number(r[key]),0)/known.length,1) : "—";
}
const metrics = computed(() => {
  const done = completed.value, cars = stock.value;
  const kpi = (name:string, value:string, rows:Row[], note:string) => ({name,value,rows,note});
  const revenue = kpi("成交金额",money(done),done,"按成交价汇总");
  const volume = kpi("成交量",number(done.length),done,"单位 · 单");
  const inventory = kpi("当前库存",number(cars.length),cars,"在库及在拍 · 台");
  if (tab.value === "stock") {
    const electric = cars.filter(r=>r.category !== "ice");
    return [inventory,kpi("库存价值",money(cars),cars,"当前保留价合计"),
      kpi("平均库龄",mean(cars,"age"),cars,"单位 · 天"),
      kpi("平均 SOH",mean(electric,"soh"),electric,"新能源 · %，排除缺失")];
  }
  if (tab.value === "region") return [volume,revenue,kpi("成交城市",String(new Set(done.map(r=>r.city)).size),done,"按成交地去重"),
    kpi("平均成交价",done.length && done.every(r=>r.amount!=null) ? "¥"+number(amount(done)/done.length) : "—",done,"单位 · 元 / 单")];
  if (tab.value === "service") {
    const closed = orders.value.filter(r=>r.status==="closed");
    const list = [kpi("理赔申请额",money(claims.value),claims.value,"按报案日 · 含驳回"),
      kpi("平均结单时长",mean(closed,"hours"),closed,`小时 · ${closed.filter(r=>r.hours!=null).length} 单有记录`)];
    if (board.value?.delivery_visible) {
      const due = done.filter(r=>r.delivery!=="待登记");
      list.push(kpi("交割完成率",percent(done.filter(r=>r.delivery==="已交割").length,done.length),done,"已交割 / 成交单"),
        kpi("未结逾期率",percent(due.filter(r=>r.delivery==="逾期").length,due.length),due,"逾期未结 / 已登记单"));
    }
    return list;
  }
  if (ai.value) {
    const rows = aiRows.value;
    const list = [kpi("已结算 Token",number(tokens(rows)),rows,"按 UTC 记账日"),kpi("已结算费用",money(rows,6),rows,"单位 · 元")];
    if (board.value?.usage) list.unshift(kpi("项目调用",number(calls(rows)),rows,"含失败与已释放"));
    if (board.value?.budgets) {
      const latest = budgets.value[0];
      list.push(kpi("租户日费用额度",latest?.cost_limit == null ? "—" : "¥"+number(Number(latest.cost_limit),6),
        budgets.value,latest?.day || "未登记"));
    }
    return list;
  }
  return [revenue,kpi("成交率",percent(done.length,sales.value.length),sales.value,"含流拍、取消"),
    volume,inventory];
});
const charts = computed(() => {
  const chart = (title:string, unit:string, data:ReturnType<typeof groups>) =>
    ({title,unit,data,peak:Math.max(0,...data.map(d=>d.value))});
  const byStatus = (r:Row) => label(r.status);
  const byCity = (r:Row) => r.city;
  const cities = chart("城市成交量","单",groups(completed.value,byCity));
  const ranking = chart("城市成交金额","元",groups(completed.value,byCity,amount));
  switch (tab.value) {
    case "stock": return [
      chart("库龄分布","台",groups(stock.value,r=>Number(r.age)<15?"0–14 天":Number(r.age)<30?"15–29 天":Number(r.age)<60?"30–59 天":"60 天及以上")),
      chart("新能源 SOH 分布","台",groups(stock.value.filter(r=>r.category!=="ice"),r=>r.soh==null?"缺失":Number(r.soh)<85?"低于 85%":Number(r.soh)<90?"85% 至不足 90%":"90% 及以上")),
      chart("车型库存价值","元",groups(stock.value,r=>r.model,amount)),
      chart("车型平均库龄","天",groups(stock.value,r=>r.model,rows=>rows.reduce((s,r)=>s+Number(r.age),0)/rows.length))];
    case "region": return [cities,ranking,chart("区域成交占比","%",groups(completed.value,byCity,rows=>100*rows.length/completed.value.length)),
      chart("城市成交率","%",groups(sales.value,byCity,rows=>100*won(rows).length/rows.length))];
    case "service": {
      const list = [chart("理赔案件分布","件",groups(claims.value,byStatus)),
        chart("分类理赔申请额","元",groups(claims.value,r=>label(r.category),amount)),
        chart("售后工单状态","单",groups(orders.value,byStatus))];
      if (board.value?.delivery_visible) list.push(chart("交割进度","单",groups(completed.value,r=>r.delivery || "未知")));
      return list;
    }
    case "ai": {
      const list = [chart("每日 Token","",groups(aiRows.value,r=>r.day!,tokens).sort((a,b)=>a.name.localeCompare(b.name)))];
      if (board.value?.usage) list.push(chart("每日调用量","次",groups(usage.value,r=>r.day!,calls).sort((a,b)=>a.name.localeCompare(b.name))));
      if (board.value?.budgets) list.push(chart("租户每日预算使用率","%",groups(budgets.value.filter(r=>Number(r.cost_limit)>0),r=>r.day!,rows=>100*amount(rows)/Number(rows[0].cost_limit))));
      return list;
    }
    default: return [chart("拍卖结果分布","单",groups(sales.value,byStatus)),cities];
  }
});
let request = 0;
function resetFilters() {
  filters.city = filters.brand = filters.model = "";
  detail.value = undefined;
}
async function load(reset = false) {
  const {tenantId,projectId} = scope;
  const id = ++request;
  if (reset) board.value = undefined;
  error.value = "";
  resetFilters();
  if (reset) start.value = end.value = "";
  if (!tenantId || !projectId) return;
  loading.value = true;
  try {
    const data = await getDashboard(tenantId, projectId, {
      start: start.value || undefined,
      end: end.value || undefined,
    });
    if (id !== request) return;
    board.value = data;
    start.value = board.value.current.start;
    end.value = board.value.current.end;
    if (reset || !available.value.includes(tab.value)) tab.value = available.value[0];
  } catch (e) {
    if (id===request) error.value = formatApiErrorMessage(e,"驾驶舱加载失败，请缩短周期后重试");
  } finally { if (id===request) loading.value=false; }
}
function drill(slice: Slice) { page.value = 1; detail.value = slice; }
function exportDetail(slice: Slice) {
  const p = comparisons.value.find(c=>c.name===slice.name)?.p;
  exportRows(slice,p?.start ?? start.value,p?.end ?? end.value);
}
async function fullscreen() {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await root.value?.requestFullscreen();
  } catch { ElMessage.warning("当前浏览器不支持全屏"); }
}
function sync() { full.value = !!document.fullscreenElement; }
onMounted(()=>document.addEventListener("fullscreenchange",sync));
onBeforeUnmount(()=>{ ++request; document.removeEventListener("fullscreenchange",sync); });
watch(()=>[scope.tenantId,scope.projectId],()=>void load(true),{ immediate:true });
</script>

<style scoped>
.cockpit { --blue: var(--am-primary); --ink: var(--am-text-strong); --muted: var(--am-text-muted); color: var(--ink); container-type: inline-size; max-width: 1440px; width: 100%; margin: 0 auto; }
.cockpit:fullscreen { background: var(--am-bg); padding: 24px; overflow: auto; }
h1,h2,p { margin: 0; }
h1 { font-size: 22px; font-weight: 800; letter-spacing: -0.015em; margin-bottom: 4px; }
h2 { font-size: 15.5px; font-weight: 700; }
small,.scope,details { font-size: 13px; color: var(--muted); }
button:where(:not(.el-button)) { background: none; border: 0; font: inherit; cursor: pointer; color: inherit; }
button:where(:not(.el-button)):disabled { cursor: default; }
.head,.title,.actions,.filters,.scope,.turnover,.compare,.legend { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.head,.title { justify-content: space-between; margin-bottom: 16px; }
.actions .el-button { margin: 0; }
nav { display: inline-flex; gap: 4px; padding: 4px; background: var(--am-surface-soft); border: 1px solid var(--am-border); border-radius: 11px; overflow: auto; max-width: 100%; }
nav button { white-space: nowrap; padding: 7px 14px; color: var(--muted); border-radius: 8px; font-size: 13.5px; font-weight: 500; transition: background-color 0.15s ease, color 0.15s ease, box-shadow 0.15s ease; }
nav button:hover { color: var(--ink); }
nav button[aria-pressed=true] { color: var(--blue); background: var(--am-surface); font-weight: 600; box-shadow: 0 1px 4px rgba(15, 23, 42, 0.08); }
.filters { margin: 14px 0 10px; padding: 12px 14px; background: var(--am-surface); border: 1px solid var(--am-border); border-radius: 12px; font-size: 13.5px; box-shadow: var(--am-shadow-xs); }
.filters select,.filters input { box-sizing: border-box; max-width: 180px; min-width: 0; height: 34px; font: inherit; color: var(--am-text); border: 1px solid var(--am-border); border-radius: 8px; padding: 0 10px; background: var(--am-surface-muted); transition: border-color 0.15s ease, box-shadow 0.15s ease; }
.filters select:focus,.filters input:focus { outline: none; border-color: var(--blue); box-shadow: 0 0 0 3px var(--am-primary-ring); background: var(--am-surface); }
.filters select { flex: 1 1 105px; }
.filters .el-button { margin: 0; }
.scope { gap: 6px 18px; margin: 10px 0 15px; padding: 0 2px; }
.metrics,.grid { display: grid; gap: 16px; grid-template-columns: repeat(2,minmax(0,1fr)); margin-bottom: 16px; }
.metrics { grid-template-columns: repeat(auto-fit,minmax(min(210px,100%),1fr)); }
.metrics button,article,details { box-sizing: border-box; min-width: 0; text-align: left; border-radius: var(--am-radius-card); border: 1px solid var(--am-border); background: var(--am-surface); box-shadow: var(--am-shadow-card); padding: 20px; }
.metrics button { transition: border-color 0.16s ease, box-shadow 0.16s ease, transform 0.16s ease; }
.metrics button:hover { border-color: #93c5fd; box-shadow: var(--am-shadow-hover); transform: translateY(-2px); }
.metrics button:first-child { background: var(--am-gradient-brand); color: #ffffff; border-color: transparent; box-shadow: 0 8px 22px -6px rgba(37, 99, 235, 0.36); }
.metrics button:first-child small { color: #dbeafe; }
.metrics button span { display: flex; justify-content: space-between; font-size: 13.5px; font-weight: 500; }
.metrics strong { display: block; margin: 9px 0 6px; font-size: clamp(22px,2.2cqw,31px); font-weight: 800; letter-spacing: -0.02em; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.trend,.turnover { margin-bottom: 16px; }
.color0 { background: #2563eb; }
.color1 { background: #f59e0b; }
.color2 { background: #94a3b8; }
.legend,.plot,.compare,.rank,.turnover { font-size: 13px; }
.legend i { display: inline-block; width: 9px; height: 9px; border-radius: 3px; margin-right: 5px; }
.plot { display: flex; overflow-x: auto; padding-bottom: 10px; color: var(--muted); }
.plot button { flex: 1; padding: 0; min-width: 52px; border-radius: 8px 8px 0 0; transition: background-color 0.15s ease; }
.plot button:hover:not(:disabled),.rank button:hover { background: var(--am-primary-soft); }
.stack { display: flex; height: 172px; flex-direction: column; align-items: center; justify-content: flex-end; border-bottom: 1px solid #e2e8f0; background: repeating-linear-gradient(to top,transparent 0 42px,#f1f5f9 42px 43px); margin-bottom: 7px; }
.stack i { width: min(50%,46px); }
.stack i:first-of-type { border-radius: 5px 5px 0 0; }
.stack small { color: var(--am-text); font-weight: 600; margin-bottom: 4px; font-size: 12px; font-variant-numeric: tabular-nums; }
.compare { margin: 10px 0 14px; }
.compare select { padding: 5px 8px; border: 1px solid var(--am-border); border-radius: 8px; color: var(--ink); background: var(--am-surface-muted); }
.compare button,.turnover button { color: var(--blue); font-weight: 600; padding: 6px 11px; background: var(--am-primary-soft); border: 1px solid #dbeafe; border-radius: 8px; text-align: left; }
.compare button:hover,.turnover button:hover { background: #dbeafe; }
.rank { max-height: 280px; overflow: auto; }
.rank button { width: 100%; display: grid; grid-template-columns: minmax(90px,34%) 1fr auto; align-items: center; padding: 9px 6px; border-radius: 8px; gap: 12px; text-align: left; }
.rank span { text-overflow: ellipsis; overflow: hidden; white-space: nowrap; }
.rank b { font-variant-numeric: tabular-nums; }
.rank div,.rank i { height: 10px; display: block; background: var(--am-surface-soft); border-radius: 999px; }
.rank i { background: var(--am-gradient-brand); }
.panel1 .rank i,.panel3 .rank i { background: linear-gradient(90deg, #10b981 0%, #0d9488 100%); }
.empty { color: var(--muted); padding: 32px 0; text-align: center; }
summary { cursor: pointer; font-weight: 600; color: var(--ink); }
details p { margin-top: 10px; line-height: 1.75; }
@container (max-width:770px) {
  .grid { grid-template-columns: 1fr; }
  .metrics { grid-template-columns: repeat(2,minmax(0,1fr)); gap: 10px; }
  .metrics button,article { padding: 14px; }
  .filters input { width: calc(50% - 20px); font-size: 12px; }
  .metrics strong { font-size: 18px; }
  .actions { gap: 5px; }
  .actions .el-button { padding-inline: 10px; }
  .compare { align-items: stretch; flex-direction: column; }
}
</style>
