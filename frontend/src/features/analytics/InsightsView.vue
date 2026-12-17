<template>
  <section class="insights" v-loading="busy">
    <AnalyticsNavBar />
    <PageHeader title="经营决策" description="对比最近两个完整的 30 天周期，追查单据并记录改进措施。">
      <template #actions><el-button :disabled="busy" @click="load">刷新分析</el-button></template>
    </PageHeader>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <template v-if="data && item">
      <div class="cards">
        <button v-for="f in data.findings" :key="f.metric" :aria-pressed="metric===f.metric"
          :data-testid="'insight-'+f.metric" @click="choose(f.metric)">
          <span>{{ titles[f.metric] }}</span>
          <em :class="{ warn:f.alert }">{{ f.delta == null ? '待核实' : f.alert ? '异常变化' : '可比' }}</em>
          <strong>{{ value(f.trend[3].value,f.metric) }}</strong>
          <small>较上期 {{ delta(f.delta,f.metric) }}</small>
        </button>
      </div>
      <div class="layout">
        <article>
          <h2>{{ titles[metric] }} · 四期趋势</h2>
          <p>{{ metric==='stock' ? '按期末确认快照统计' : '每期 30 天，日期为期末日' }} · 截至 {{ item.trend[3].day }}</p>
          <div class="trend">
            <div v-for="point in item.trend" :key="point.day">
              <b>{{ value(point.value,metric) }}</b>
              <div class="bar"><i :class="{ gap:point.gap }" :style="{height:100*(point.value || 0)/peak+'%'}"></i></div>
              <span>{{ point.day.slice(5) }}</span>
              <small>{{ point.gap || (metric==='stock' ? '已确认' : point.samples+' 单') }}</small>
            </div>
          </div>
        </article>
        <article class="advice">
          <h2>分析与建议</h2>
          <p><b>已知事实</b>{{ fact }}</p>
          <p><b>关联线索</b>{{ correlation }}</p>
          <p><b>待验证</b>{{ item.hypothesis }}</p>
          <p class="proposal">{{ item.suggestion }}</p>
          <el-button v-if="!recorded" type="primary" @click="showForm=true">记录采纳情况</el-button>
          <el-button v-else plain @click="goLog">查看本期记录</el-button>
        </article>
      </div>
      <article v-if="metric!=='stock'||groups.length">
        <div class="head">
          <h2>变化贡献 · {{ {rate:'百分点',stock:'台',claims:'元'}[metric] }}</h2>
          <el-radio-group v-model="dimension" aria-label="拆分维度">
            <el-radio-button v-for="(name,k) in dimensions" :key="k" :value="k">{{ name }}</el-radio-button>
          </el-radio-group>
        </div>
        <p v-if="metric==='stock'">本期期末 {{ item.trend[3].day }} · 上期期末 {{ item.trend[2].day }}</p>
        <p v-else>本期 {{ shift(item.trend[3].day,-29) }} 至 {{ item.trend[3].day }} · 上期 {{ shift(item.trend[2].day,-29) }} 至 {{ item.trend[2].day }}</p>
        <p v-if="item.delta==null">当前仅展示已录入的数据，缺少可比数据，暂不计算贡献。</p>
        <el-table :data="groups" max-height="350" data-testid="contributions" empty-text="近两期无来源单据">
          <el-table-column prop="group" :label="dimensions[dimension]" min-width="155" />
          <el-table-column prop="previous" :label="metric==='stock'?'上期台数':'上期单量'" width="105" />
          <el-table-column prop="current" :label="metric==='stock'?'本期台数':'本期单量'" width="105" />
          <el-table-column label="变化贡献" min-width="152">
            <template #default="{row}">{{ delta(row.delta,metric) }}</template>
          </el-table-column>
          <el-table-column width="108" fixed="right">
            <template #default="{row}"><el-button link type="primary" @click="selected=row.group">查看单据</el-button></template>
          </el-table-column>
        </el-table>
      </article>
      <article>
        <div class="head"><h2>库存风险与价格参考</h2><el-input v-model="query" clearable placeholder="搜索 VIN、城市或车型" aria-label="搜索库存风险" /></div>
        <p>{{ data.today }} · {{ data.inventory_current ? "当日库存已确认" : "非当日快照或批次待确认，需复核当前库存" }} · {{ data.deals_complete ? '近 90 天拍卖覆盖已确认' : '近 90 天覆盖待核实，不提供价格区间' }}</p>
        <el-table :data="vehicles" max-height="440" data-testid="risks" empty-text="没有匹配的在库或在拍车辆">
          <el-table-column type="expand">
            <template #default="{row}">
              <div class="expanded">
                <strong>{{ row.city }} · 库龄 {{ row.age }} 天 · 流拍 {{ row.unsold ?? '未知' }} 次 · 车况 {{ row.grade }} · SOH {{ row.soh==null?'无记录':row.soh+'%' }}</strong>
                <p>当前保留价 {{ value(row.reserve,'claims') }} · 可比成交 {{ row.samples }} 笔</p>
                <p v-if="row.median">成交范围 {{ value(row.low,'claims') }} 至 {{ value(row.high,'claims') }} · 中位价 {{ value(row.median,'claims') }}</p>
                <p>{{ row.suggestion }}</p>
                <el-button v-if="scope.can(PERM_PROJECT_DISPOSITION_READ)" type="primary" plain @click="$router.push({path:'/vehicle-disposition',query:{vin:row.vin}})">查看车辆证据</el-button>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="车型 / VIN" min-width="215"><template #default="{row}">{{ row.model }}<small>{{ row.vin }}</small></template></el-table-column>
          <el-table-column label="已知风险分" min-width="128">
            <template #default="{row}"><b>{{ row.points }} / 100</b><small v-if="Object.values(row.factors).includes(null)">部分指标缺失</small></template>
          </el-table-column>
          <el-table-column label="得分构成" min-width="212">
            <template #default="{row}"><span class="factor" v-for="(score,name) in row.factors" :key="name">{{ name }} {{ score ?? '—' }}</span></template>
          </el-table-column>
          <el-table-column label="参考中位价" min-width="140"><template #default="{row}">{{ value(row.median,'claims') }}<small>可比 {{ row.samples }} 笔</small></template></el-table-column>
        </el-table>
      </article>
      <article ref="log">
        <h2>我的措施与复盘</h2>
        <p>采纳次日起观察 30 个完整自然日，期满后手动核对指标。前后变化不能单独证明措施有效。</p>
        <el-table :data="data.decisions" data-testid="decisions" empty-text="暂无采纳记录" max-height="400">
          <el-table-column label="指标 / 基期末" min-width="135"><template #default="{row}">{{ title(row.metric) }}<small>{{ row.baseline_day }}</small></template></el-table-column>
          <el-table-column label="建议与处理" min-width="245"><template #default="{row}">{{ row.suggestion }}<small>{{ row.accepted ? '已采纳' : '未采纳' }} · {{ row.note }}</small></template></el-table-column>
          <el-table-column label="措施前 → 后" min-width="186"><template #default="{row}">{{ value(row.baseline,row.metric) }} → {{ value(row.followup,row.metric) }}<small v-if="row.baseline!=null && row.followup!=null">{{ delta(Number(row.followup)-Number(row.baseline),row.metric) }}</small></template></el-table-column>
          <el-table-column label="复盘" min-width="162">
            <template #default="{row}">
              <span v-if="!row.accepted">无需复盘</span>
              <span v-else-if="row.reviewed_at">已记录</span>
              <span v-else-if="data.today < shift(row.baseline_day,32)">{{ shift(row.baseline_day,32) }} 可复盘</span>
              <el-button v-else link type="primary" :disabled="busy" @click="review(row)">核对后续指标</el-button>
            </template>
          </el-table-column>
        </el-table>
      </article>
      <details>
        <summary>查看试点阈值、评分与样本规则</summary>
        <p>成交率变化达到 5 个百分点，或库存、理赔申请额相对变化达到 20% 时提醒。理赔按报案日汇总含驳回，城市和品牌关联车辆档案。成交和理赔每期至少 5 单，成交还需确认两期覆盖。库存无历史快照时不回填。</p>
        <p>成交贡献为各组成交单数占同期全部拍卖单数的比值之差，含流拍与取消。理赔贡献为各组申请金额之差。四舍五入尾差并入绝对贡献最大的分组。</p>
        <p>库龄满 15、30、60 天分别计 10、20、30 分。近 90 天每次流拍计 10 分，最多 30 分。保留价高于成交中位价计 10 分，高出 10% 以上（不含）计 20 分。车况 B 计 10 分，C、D 或 SOH 低于 85% 计 20 分。缺失项不计分，已知分仅为下限。</p>
        <p>按近 90 天同城、同品牌、同车型、同能源且排除本车的有效成交比较。覆盖确认且至少 5 笔才显示区间。车况仅用于提示复核方向，系统不会自动调价。</p>
      </details>
      <el-drawer :model-value="selected!==null" :title="(selected || '')+' · 两期来源单据'" size="min(900px,100%)" @close="selected=null">
        <el-table :data="evidence" max-height="70vh" data-testid="insight-evidence">
          <el-table-column label="周期" width="75"><template #default="{row}">{{ row.day > item.trend[2].day ? '本期' : '上期' }}</template></el-table-column>
          <el-table-column prop="day" label="日期" width="120" />
          <el-table-column prop="ref" :label="metric==='stock'?'批次号':'业务单号'" min-width="160" />
          <el-table-column prop="vin" label="VIN" min-width="185"/>
          <el-table-column label="状态" width="95"><template #default="{row}">{{ label(row.status) }}</template></el-table-column>
          <el-table-column :label="metric==='stock'?'保留价（元）':'金额（元）'" min-width="120"><template #default="{row}">{{ row.amount ?? '—' }}</template></el-table-column>
        </el-table>
      </el-drawer>
      <el-dialog v-model="showForm" title="记录采纳情况" width="min(500px,95%)" :close-on-click-modal="false">
        <p>{{ item.suggestion }}</p>
        <el-radio-group v-model="accepted"><el-radio-button :value="true">采纳</el-radio-button><el-radio-button :value="false">不采纳</el-radio-button></el-radio-group>
        <el-input type="textarea" v-model="note" :rows="3" maxlength="300" show-word-limit :placeholder="accepted?'记录本次采取的措施':'请说明未采纳原因'" />
        <p>同一指标每期仅可记录一次，不会修改业务单据。</p>
        <template #footer><el-button @click="showForm=false">取消</el-button><el-button type="primary" :loading="busy" :disabled="!note.trim()" @click="save">确认记录</el-button></template>
      </el-dialog>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { getInsights, postInsightDecision } from "@/api/analytics";
import type { components } from "@/api/generated/schema";
import AnalyticsNavBar from "@/components/AnalyticsNavBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import { shiftIsoDate as shift } from "@/utils/format";
import { PERM_PROJECT_DISPOSITION_READ } from "@/utils/permissions";
import { label, number, type Dimension } from "./dashboard";

type Data = components["schemas"]["Insights"];
type Decision = components["schemas"]["InsightDecision"];
type Metric = Decision["metric"];
const titles = { rate:"拍卖成交率",stock:"期末库存",claims:"理赔申请额" };
const title = (key:Metric) => titles[key];
const dimensions = {city:"城市",model:"车型",brand:"品牌"};
const data = ref<Data>();
const scope = useScopeStore();
const busy = ref(false), error = ref("");
const metric = ref<Metric>("rate"), dimension = ref<Dimension>("city");
const selected = ref<string|null>(null), query = ref("");
const showForm = ref(false), accepted = ref(true), note = ref("");
const log = ref<HTMLElement>();
const item = computed(()=>data.value?.findings.find(f=>f.metric===metric.value));
const groups = computed(()=>item.value?.groups[dimension.value] || []);
const evidence = computed(()=>item.value?.evidence.filter(r=>r[dimension.value]===selected.value) || []);
const peak = computed(()=>Math.max(1,...(item.value?.trend.map(p=>p.value || 0) || [])));
const vehicles = computed(()=>data.value?.risks.filter(r=>[r.vin,r.model,r.city].join(" ").toLowerCase().includes(query.value.trim().toLowerCase())) || []);
const recorded = computed(()=>data.value?.decisions.some(d=>d.metric===metric.value && d.baseline_day===item.value?.trend[3].day));
const fact = computed(()=>{
  if (!item.value) return "";
  const [prev,cur] = item.value.trend.slice(-2);
  const count = metric.value==="stock" ? "" : `（${prev.samples} 单 → ${cur.samples} 单）`;
  return `${value(prev.value,metric.value)} → ${value(cur.value,metric.value)}${count}。`;
});
const correlation = computed(()=>{
  const first = groups.value[0];
  if (metric.value==="stock" && !first) return "暂无可拆分的期末车辆明细，可对照当前风险清单核实车辆。";
  if (first?.delta == null) return "样本或覆盖不足，无法判断各组影响。";
  return `${first.group} 的绝对贡献最大，为 ${delta(first.delta,metric.value)}。这只说明分组关联。`;
});
function value(n:number|string|null,key:Metric) {
  if (n==null) return "—";
  return number(Number(n))+({rate:"%",stock:" 台",claims:" 元"})[key];
}
function delta(n:number|null,key:Metric) {
  if (n==null) return "暂不可比";
  return (n>0?"+":"")+number(n)+({rate:" 个百分点",stock:" 台",claims:" 元"})[key];
}
function choose(key:Metric) {
  metric.value=key;
  selected.value=null;
  showForm.value=false;
  accepted.value=true;
  note.value="";
}
function goLog() { log.value?.scrollIntoView({behavior:"smooth"}); }
let sequence=0;
const url = computed(()=>`/tenants/${scope.tenantId}/projects/${scope.projectId}/analytics/insights`);
async function load() {
  const id=++sequence;
  error.value="";
  busy.value=false;
  data.value=undefined;
  if (!scope.tenantId || !scope.projectId) return;
  busy.value=true;
  try {
    const res = await getInsights(scope.tenantId, scope.projectId);
    if (id===sequence) data.value = res;
  } catch(e) {
    if(id===sequence) error.value=formatApiErrorMessage(e,"分析暂不可用，请稍后刷新");
  } finally { if(id===sequence) busy.value=false; }
}
async function post(suffix:string,body?:components["schemas"]["Feedback"]) {
  if (busy.value || !scope.tenantId || !scope.projectId) return;
  const id=sequence;
  busy.value=true;
  try {
    await postInsightDecision(scope.tenantId, scope.projectId, suffix, body);
    if (id!==sequence) return;
    ElMessage.success("已保存至个人复盘记录");
    choose(metric.value);
    await load();
  } catch(e) {
    if (id===sequence) ElMessage.error(formatApiErrorMessage(e,"未能保存，请刷新后重试"));
  } finally { if (id===sequence) busy.value=false; }
}
function save() {
  if (data.value && note.value.trim()) void post("",{metric:metric.value,accepted:accepted.value,
    note:note.value.trim(),fingerprint:data.value.fingerprints[metric.value]});
}
function review(row:Decision) { void post("/"+row.metric+"/"+row.baseline_day+"/review"); }
watch(url,()=>{
  choose("rate");
  dimension.value="city";
  query.value="";
  void load();
},{immediate:true});
onBeforeUnmount(()=>{ ++sequence; });
</script>

<style scoped>
.insights { color:#172948; min-height:260px; container-type:inline-size; }
.cards,.layout { display:grid; gap:16px; grid-template-columns:repeat(3,minmax(0,1fr)); }
.cards { margin-bottom:16px; }
.layout { grid-template-columns:repeat(2,minmax(0,1fr)); }
article,.cards button,details { padding:20px; background:white; border:1px solid #dde5f1; border-radius:13px; min-width:0; }
article,details { margin-bottom:16px; }
.cards button { font:inherit; color:inherit; text-align:left; cursor:pointer; }
.cards button[aria-pressed=true] { background:#eff5ff; border-color:#4067eb; box-shadow:inset 0 3px #4067eb; }
.cards strong { display:block; margin:12px 0 6px; font-size:26px; color:#20429a; }
em { font-style:normal; color:#536888; background:#e5edf8; padding:3px 8px; float:right; border-radius:6px; font-size:12px; }
em.warn { color:#a43121; background:#ffede9; }
small,p,details { display:block; color:#61738d; line-height:1.65; font-size:13px; }
h2 { margin:0; font-size:17px; }
.head { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:10px; }
.head .el-input { max-width:250px; }
.trend { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:8px; text-align:center; font-size:13px; overflow-wrap:anywhere; }
.bar { display:flex; align-items:flex-end; justify-content:center; height:120px; margin:8px 0; background:repeating-linear-gradient(to top,#edf2f9 0 1px,transparent 1px 30px); }
.bar i { width:48%; background:#4067e8; border-radius:5px 5px 0 0; }
.bar i.gap { background:repeating-linear-gradient(135deg,#a2b7e1 0 5px,#d4e1f8 5px 9px); }
.advice b { color:#223758; margin-right:10px; }
.proposal { background:#ecf8f5; padding:12px; color:#086957; border-radius:7px; }
.factor { display:inline-block; margin-right:10px; font-size:13px; }
.expanded { padding:10px 32px; }
summary { cursor:pointer; }
.el-textarea { margin-top:14px; }
@container(max-width:800px) {
  .layout { grid-template-columns:1fr; gap:0; }
  article,.cards button { padding:13px; }
  .cards { gap:7px; }
  .cards strong { font-size:17px; overflow-wrap:anywhere; }
  .cards button { font-size:13px; }
  em { float:none; display:table; margin-top:5px; }
}
</style>
