<template>
  <section v-loading="busy" class="reports">
    <AnalyticsNavBar />
    <PageHeader title="经营报告" description="按业务线保存每次生成的版本，审核后可在业务线内分发。">
      <template #actions><el-button @click="load()">刷新列表</el-button></template>
    </PageHeader>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <article v-if="library?.manager">
      <div class="bar">
        <el-select v-model="kind" aria-label="报告类型" style="width:170px" @change="resetDate">
          <el-option v-for="(name,key) in titles" :key="key" :label="name" :value="key"/>
        </el-select>
        <span>截至</span>
        <el-date-picker v-model="end" value-format="YYYY-MM-DD" :clearable="false" :disabled-date="disabled" aria-label="报告截止日"/>
        <el-button type="primary" :disabled="!end || busy" @click="generate">生成草稿</el-button>
        <label class="schedule"><el-switch :model-value="!!schedule" aria-label="定时生成" @change="toggle" /> 定时生成</label>
      </div>
      <p>{{ hint }} · 北京时间，定时任务{{ kind==='monthly'?'每月首日':kind==='weekly'?'每周一':'每日' }}生成草稿，不自动分发。{{ schedule ? '下次生成 '+schedule : '' }}</p>
    </article>
    <div v-if="library" class="layout">
      <article class="history">
        <h3>{{ library.manager?'历史版本':'已分发报告' }}</h3>
        <button v-for="r in library.reports" :key="r.id" :aria-pressed="r.id===active?.id" @click="active=r">
          <strong>{{ r.content.title }} · V{{ r.version }}</strong>
          <span>{{ status(r) }}</span>
          <small>截至 {{ r.period_end }} · {{ r.scheduled?'定时':'手动' }}</small>
        </button>
        <p v-if="!library.reports.length">本页暂无报告</p>
        <div class="bar">
          <el-button :disabled="!offset" @click="load(offset-30)">上一页</el-button>
          <el-button :disabled="library.reports.length<30" @click="load(offset+30)">下一页</el-button>
        </div>
      </article>
      <article v-if="active && content" class="paper" data-testid="report-preview">
        <div class="bar">
          <h2>{{ content.title }} · V{{ active.version }}</h2>
          <el-tag>{{ status(active) }}</el-tag>
          <div class="exports">
            <el-button v-for="(name,ext) in formats" :key="ext" @click="download(ext)">{{ name }}</el-button>
          </div>
        </div>
        <p>{{ content.start }} 至 {{ active.period_end }} · 上期起始 {{ content.previous_start }} · {{ time(active.generated_at) }} 生成</p>
        <div class="summary">{{ content.summary }}</div>
        <h3>核心指标变化</h3>
        <el-table :data="content.metrics" stripe>
          <el-table-column prop="name" label="指标" min-width="135" />
          <el-table-column prop="unit" label="单位" width="65" />
          <el-table-column v-for="(name,key) in columns" :key="key" :label="name" min-width="115" align="right">
            <template #default="{row}">{{ row[key] ?? '—' }}</template>
          </el-table-column>
        </el-table>
        <p>— 表示没有有效分母或没有可比数据。库存取生成时快照。</p>
        <div class="notes">
          <div v-for="(name,key) in sections" :key="key">
            <h3>{{ name }}</h3>
            <ul><li v-for="line in content[key]" :key="line">{{ line }}</li></ul>
          </div>
        </div>
        <footer>
          <p>报告编号 {{ active.id }}</p>
          <p v-if="active.reviewed_at">{{ time(active.reviewed_at) }} 审核通过 {{ active.published_at ? ' · '+time(active.published_at)+' 已分发':'' }}</p>
          <template v-if="library.manager && !active.published_at">
            <p>分发范围为本业务线{{ ['delivery','ai'].includes(active.kind)?'管理员':'管理员与分析员' }}，仅在报告列表中可见。</p>
            <el-popconfirm :key="active.id+status(active)" :title="active.reviewed_at?'确认向上述人员分发此版本？':'已核对数据和来源，确认通过审核？'" width="265" @confirm="advance">
              <template #reference>
                <el-button type="primary">{{ active.reviewed_at?'分发此版本':'审核通过' }}</el-button>
              </template>
            </el-popconfirm>
          </template>
        </footer>
      </article>
      <article v-else><el-empty :description="library.manager?'选择报告类型和日期后生成第一份草稿':'暂无已分发的经营报告'"/></article>
    </div>
  </section>
</template>
<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import {
  advanceReport,
  exportReportBlob,
  generateReport,
  listReports,
  toggleReportSchedule,
} from "@/api/analytics";
import type { components } from "@/api/generated/schema";
import AnalyticsNavBar from "@/components/AnalyticsNavBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import { beijingTodayDate } from "@/utils/format";

type Report=components["schemas"]["BusinessReport"];
type Library=components["schemas"]["ReportLibrary"];
type Kind=Report["kind"];
const titles:Record<Kind,string>={daily:"经营日报",weekly:"经营周报",monthly:"经营月报",stock:"库存专题",ev:"新能源专题",service:"售后专题",claims:"质保专题",delivery:"交割专题",ai:"AI 成本专题"};
const formats={md:"Markdown",xlsx:"Excel",pdf:"PDF"};
const columns={previous:"上期",value:"本期"};
const sections={analysis:"业务分析",risks:"风险",actions:"建议",sources:"数据来源与口径"};
const scope=useScopeStore();
const url=computed(()=>`/tenants/${scope.tenantId}/projects/${scope.projectId}/analytics/reports`);
const library=ref<Library>(),active=ref<Report>(),busy=ref(false),error=ref(""),offset=ref(0);
const kind=ref<Kind>("weekly"),end=ref("");
const content=computed(()=>active.value?.content);
const schedule=computed(()=>library.value?.schedules[kind.value]);
const hint=computed(()=>({daily:"单日",weekly:"自然周，周日截止",monthly:"自然月，月末截止",stock:"生成时库存",ev:"生成时库存"} as Partial<Record<Kind,string>>)[kind.value] || "截至所选日期的近 30 天");
const time=(v:string)=>new Date(v).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false});
const status=(r:Report)=>r.published_at?"已分发":r.reviewed_at?"已审核":"待审核";
function disabled(d:Date){
  return d>=beijingTodayDate() || (kind.value==="weekly" && d.getDay()!==0) ||
    (kind.value==="monthly" && new Date(d.getFullYear(),d.getMonth(),d.getDate()+1).getDate()!==1);
}
function resetDate(){
  const d=beijingTodayDate();
  do {d.setDate(d.getDate()-1);} while(disabled(d));
  end.value=[d.getFullYear(),String(d.getMonth()+1).padStart(2,"0"),String(d.getDate()).padStart(2,"0")].join("-");
}
let seq=0;
async function run(fn:(id:number)=>Promise<void>){
  if(busy.value)return;
  busy.value=true;
  error.value="";
  const id=seq;
  try{await fn(id);}
  catch(e){if(id===seq)error.value=formatApiErrorMessage(e,"报告操作失败，请刷新重试");}
  finally{if(id===seq)busy.value=false;}
}
async function refresh(id:number,start:number,selected?:string){
  if (!scope.tenantId || !scope.projectId) return;
  const data = await listReports(scope.tenantId, scope.projectId, start);
  if(id!==seq)return;
  offset.value=start;
  library.value=data;
  active.value=library.value.reports.find(r=>r.id===selected) || library.value.reports[0];
}
function load(start=offset.value){return run(id=>refresh(id,start,active.value?.id));}
let request="";
watch([kind,end],()=>{request="";});
function generate(){
  return run(async id=>{
    if (!scope.tenantId || !scope.projectId) return;
    request ||= crypto.randomUUID();
    const report = await generateReport(scope.tenantId, scope.projectId, {kind:kind.value,end:end.value,request_id:request});
    if(id===seq){
      request="";
      await refresh(id,0,report.id);
    }
  });
}
function toggle(enabled:boolean|string|number){
  return run(async id=>{
    if (!scope.tenantId || !scope.projectId) return;
    await toggleReportSchedule(scope.tenantId, scope.projectId, kind.value, enabled);
    if(id===seq)await refresh(id,offset.value,active.value?.id);
  });
}
function advance(){
  const r=active.value;
  if(!r)return;
  return run(async id=>{
    if (!scope.tenantId || !scope.projectId) return;
    await advanceReport(scope.tenantId, scope.projectId, r.id, r.reviewed_at ? "publish" : "review");
    if(id===seq)await refresh(id,offset.value,r.id);
  });
}
function download(ext:string){
  const r=active.value;
  if(!r)return;
  return run(async id=>{
    if (!scope.tenantId || !scope.projectId) return;
    const blob = await exportReportBlob(scope.tenantId, scope.projectId, r.id, ext);
    if(id!==seq)return;
    const link=document.createElement("a");
    link.href=URL.createObjectURL(blob);
    link.download=`${r.content.title}-${r.period_end}-V${r.version}.${ext}`;
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  });
}
watch(url,()=>{
  seq++;
  busy.value=false;
  library.value=undefined;
  active.value=undefined;
  request="";
  kind.value="weekly";
  resetDate();
  if(scope.tenantId && scope.projectId)void load(0);
},{immediate:true});
onBeforeUnmount(()=>{seq++;});
</script>
<style scoped>
.reports{display:grid;gap:16px;min-width:0;grid-template-columns:minmax(0,1fr)}
article{background:white;border:1px solid #e0e6f1;border-radius:12px;padding:20px;min-width:0}
.bar,.exports{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.bar :deep(.el-button+.el-button){margin:0}
.schedule,.exports{margin-left:auto}
.layout{display:grid;grid-template-columns:258px minmax(0,1fr);align-items:start;gap:16px}
h2,h3{margin:0;color:#172a49}
h3{font-size:16px;margin:16px 0 12px}
.history h3{margin-top:0}
.history button:not(.el-button){display:block;border:1px solid #e4e9f3;background:white;padding:12px;text-align:left;width:100%;border-radius:8px;margin-bottom:10px;color:#223454;cursor:pointer}
.history button[aria-pressed=true]{background:#edf3ff;border-color:#577bff;color:#234ac7}
.history span{float:right;font-size:12px}
.history small{display:block;margin-top:8px;color:#586b86}
.history{max-height:80vh;overflow:auto}
.summary{padding:16px;background:#edf4ff;color:#183e90;border-radius:8px}
.notes{display:grid;grid-template-columns:1fr 1fr;gap:6px 22px}
ul{padding-left:20px;font-size:14px;line-height:1.9;color:#394d67}
p{font-size:13px;color:#60728c;line-height:1.65;overflow-wrap:anywhere;margin:10px 0}
footer{border-top:1px solid #e4e9f3}
@media(max-width:940px){.layout,.notes{grid-template-columns:minmax(0,1fr)}.history{max-height:250px}.schedule,.exports{margin:0}article{padding:14px}}
</style>

