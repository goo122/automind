<template>
  <section class="enterprise" v-loading="busy">
    <ModuleHubBar hub="governance" />
    <PageHeader title="企业接入" description="模拟源试点 · 当前业务线独立同步，未连接真实企业系统。">
      <template #actions><el-button @click="refresh">刷新</el-button></template>
    </PageHeader>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <template v-if="manager && data">
      <div class="stats">
        <article><small>已接入数据流</small><b>{{ Object.keys(data.cursors).length }} / 11</b></article>
        <article><small>累计接收记录（含更新）</small><b>{{ Object.values(data.cursors).reduce((a,b)=>a+b,0) }}</b></article>
        <article><small>最近 50 笔回写待确认</small><b>{{ data.writes.filter(w=>w.state==='pending').length }}</b></article>
        <article><small>最近 50 笔失败或冲突</small><b>{{ data.writes.filter(w=>['failed','conflict'].includes(w.state)).length }}</b></article>
      </div>
      <article>
        <div class="bar">
          <h3>同步台账</h3>
          <el-select v-model="stream" aria-label="数据流" style="width:190px" @change="filter">
            <el-option label="全部数据流" value=""/>
            <el-option v-for="(name,key) in titles" :key="key" :value="key" :label="name"/>
          </el-select>
          <el-button :disabled="!stream" @click="check">核对数据</el-button>
          <el-button type="primary" @click="show=true">导入批次</el-button>
        </div>
        <p v-if="stream">来源 {{ stream }} · 下一序号 {{ (data.cursors[stream] || 0)+1 }}</p>
        <p v-else>按外部编号展示最新版本。车辆、拍卖与理赔同步至业务表，外部工单等独立保存在接入台账。</p>
        <div class="summary" v-if="balance">
          <strong>最新 {{ balance.count }} 条 · 已接收至序号 {{ balance.cursor }}</strong>
          <p>本地差异 {{ balance.differences.length }} 条 {{ balance.differences.join("、") }}</p>
          <TechDetails title="查看源端核对校验摘要">
            <div>SHA-256 校验值：<code>{{ balance.digest }}</code></div>
          </TechDetails>
        </div>
        <el-table :data="data.rows" empty-text="暂无同步记录，可导入 V1 格式模拟批次">
          <el-table-column type="expand">
            <template #default="{ row }">
              <div class="expand-meta">
                <span>操作人：{{ row.actor }}</span>
                <span> · 数据流：{{ title(row.row.stream) }}</span>
              </div>
              <TechDetails title="查看原始同步报文">
                <pre>{{ JSON.stringify(row.row, null, 2) }}</pre>
              </TechDetails>
            </template>
          </el-table-column>
          <el-table-column label="来源" min-width="150"><template #default="{row}">{{ title(row.row.stream) }}</template></el-table-column>
          <el-table-column label="外部编号" prop="row.external_id" min-width="170"/>
          <el-table-column label="序号" prop="seq" width="80"/>
          <el-table-column label="接收时间" min-width="175"><template #default="{row}">{{ new Date(row.received_at).toLocaleString("zh-CN") }}</template></el-table-column>
          <el-table-column label="本地核对" width="115"><template #default="{row}">{{ !row.matched?'存在差异':projected.includes(row.row.stream)?'一致':'台账记录' }}</template></el-table-column>
          <el-table-column label="跟进" width="125"><template #default="{row}">
            <el-button v-if="row.row.stream==='crm.followup' && row.row.status!=='closed'" link type="primary" @click="selected=row">申请回写</el-button>
          </template></el-table-column>
        </el-table>
        <div class="bar pager">
          <el-button :disabled="!offset" @click="page(offset-30)">上一页</el-button>
          <el-button :disabled="data.rows.length<30" @click="page(offset+30)">下一页</el-button>
        </div>
      </article>
      <article>
        <h3>CRM 回写 · 最近 50 笔</h3>
        <p>提交后等待源系统回传相同回写编号和目标状态。发生版本冲突时需重新核对源记录。</p>
        <el-table :data="data.writes" empty-text="暂无回写申请">
          <el-table-column label="跟进编号" prop="external_id" min-width="130"/>
          <el-table-column label="回写编号" prop="id" min-width="310"/>
          <el-table-column label="目标状态" prop="target" width="115"/>
          <el-table-column label="尝试" prop="attempts" width="70"/>
          <el-table-column label="状态" min-width="150"><template #default="{row}">{{ state(row.state) }} {{ row.reason }}</template></el-table-column>
          <el-table-column width="90"><template #default="{row}"><el-button v-if="row.state==='failed'" @click="retry(row)">重试</el-button></template></el-table-column>
        </el-table>
      </article>
    </template>
    <article>
      <div class="bar"><h3>我的企业消息</h3><el-button @click="messages">按当前权限拉取</el-button></div>
      <p>仅向组织、账号和角色映射有效的本人返回消息索引。</p>
      <div v-if="feed" class="summary">
        {{ feed.organization }} · {{ feed.external_id }}
        <el-button link type="primary" @click="$router.push('/inbox')">待办 {{ feed.tasks.length }} · 审批 {{ feed.approvals.length }}</el-button>
        <el-button v-if="feed.reports.length" link type="primary" @click="$router.push('/reports')">已分发报告 {{ feed.reports.length }}</el-button>
      </div>
    </article>
    <el-dialog v-model="show" title="导入 V1 批次" width="min(640px,94vw)" :close-on-click-modal="false">
      <p>当前业务线 {{ scope.currentProject?.name }}。每批同一数据流，最多 200 条。提交会更新本地业务数据，车辆和拍卖需重新确认覆盖。</p>
      <el-input v-model="raw" type="textarea" :rows="10" aria-label="批次 JSON" placeholder="粘贴包含 version、first 和 rows 的单个 JSON 对象"/>
      <p v-if="preview">来源 {{ preview.stream }} · 序号 {{ preview.first }} 起，共 {{ preview.count }} 条</p>
      <p v-else-if="raw">请检查批次结构、来源和起始序号。</p>
      <el-alert v-if="error" type="error" :title="error" :closable="false"/>
      <template #footer><el-button @click="show=false">取消</el-button><el-button type="primary" :disabled="!preview||busy" @click="submit">确认同步</el-button></template>
    </el-dialog>
    <el-dialog :model-value="!!selected" title="申请跟进状态回写" width="min(440px,94vw)" @close="selected=undefined">
      <template v-if="selected && selected.row.stream==='crm.followup'">
        <p>{{ selected.row.external_id }} · 源序号 {{ selected.seq }} · 当前 {{ selected.row.status }}</p>
        <el-radio-group v-model="target">
          <el-radio v-if="selected.row.status==='new'" value="contacted">已联系</el-radio>
          <el-radio value="closed">已关闭</el-radio>
        </el-radio-group>
      </template>
      <template #footer><el-button :disabled="!target||busy" type="primary" @click="queue">提交回写</el-button></template>
    </el-dialog>
  </section>
</template>
<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import {
  createEnterpriseWriteback,
  getEnterpriseBalance,
  getEnterpriseMessages,
  getEnterpriseOverview,
  retryEnterpriseWriteback,
  syncEnterpriseBatch,
  type EnterpriseBalance,
  type EnterpriseDispatch,
  type EnterpriseOverview,
  type EnterpriseRecord,
  type EnterpriseWriteState,
} from "@/api/enterprise";
import { ApiRequestError } from "@/api/types";
import ModuleHubBar from "@/components/ModuleHubBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import TechDetails from "@/components/TechDetails.vue";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import { PERM_PROJECT_MEMBER_MANAGE_REGULAR } from "@/utils/permissions";

const titles: Record<EnterpriseRecord["row"]["stream"], string> = {
  "dms.vehicle": "DMS 车辆库存",
  "dms.sale": "DMS 销售订单",
  "auction.result": "拍卖结果",
  "crm.followup": "CRM 客户跟进",
  "erp.finance": "ERP 财务",
  "erp.purchase": "ERP 采购",
  "erp.settlement": "ERP 结算",
  "service.order": "售后工单",
  "service.repair": "维修记录",
  "warranty.claim": "质保理赔",
  "directory.member": "组织与人员",
};
const projected = ["dms.vehicle", "auction.result", "warranty.claim", "directory.member"];
const title = (k: keyof typeof titles) => titles[k];
const state = (k: EnterpriseWriteState["state"]) =>
  ({ pending: "待确认", confirmed: "已确认", failed: "失败", conflict: "冲突" })[k];
const scope = useScopeStore();
const manager = computed(() => scope.can(PERM_PROJECT_MEMBER_MANAGE_REGULAR));
const scopeEpoch = computed(() => `${scope.tenantId ?? ""}:${scope.projectId ?? ""}`);
const data = ref<EnterpriseOverview>(),
  balance = ref<EnterpriseBalance>(),
  feed = ref<EnterpriseDispatch>();
const busy = ref(false),
  error = ref(""),
  show = ref(false),
  raw = ref(""),
  offset = ref(0),
  stream = ref("");
const selected = ref<EnterpriseRecord>(),
  target = ref("");
const preview = computed(() => {
  try {
    const b = JSON.parse(raw.value);
    const source = b.rows[0].stream;
    if (
      b.version === "1" &&
      Object.keys(titles).includes(source) &&
      Number.isSafeInteger(b.first) &&
      b.first > 0 &&
      Array.isArray(b.rows) &&
      b.rows.length <= 200 &&
      b.rows.every((r: { stream: string }) => r.stream === source)
    )
      return { stream: source, first: b.first, count: b.rows.length };
    return undefined;
  } catch {
    return undefined;
  }
});
let seq = 0;
async function run(fn: (id: number) => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  const id = seq;
  try {
    await fn(id);
  } catch (e) {
    if (id === seq) error.value = formatApiErrorMessage(e, "未完成，请检查来源、权限和序号后重试");
  } finally {
    if (id === seq) busy.value = false;
  }
}
async function load(id: number, start: number) {
  const { tenantId, projectId } = scope;
  if (!tenantId || !projectId) return;
  const overview = await getEnterpriseOverview(tenantId, projectId, {
    stream: stream.value,
    offset: start,
  });
  if (id !== seq) return;
  data.value = overview;
  offset.value = start;
  balance.value = undefined;
}
function page(start: number) {
  return run((id) => load(id, start));
}
function filter() {
  void page(0);
}
function refresh() {
  feed.value = undefined;
  return manager.value ? page(offset.value) : messages();
}
function check() {
  return run(async (id) => {
    const { tenantId, projectId } = scope;
    if (!tenantId || !projectId) return;
    const res = await getEnterpriseBalance(tenantId, projectId, stream.value);
    if (id === seq) balance.value = res;
  });
}
function messages() {
  feed.value = undefined;
  return run(async (id) => {
    const { tenantId, projectId } = scope;
    if (!tenantId || !projectId) return;
    const res = await getEnterpriseMessages(tenantId, projectId);
    if (id === seq) feed.value = res;
  });
}
function submit() {
  const source = preview.value?.stream;
  if (!source) return;
  return run(async (id) => {
    const { tenantId, projectId } = scope;
    if (!tenantId || !projectId) return;
    const currentEpoch = scopeEpoch.value;
    const batch = JSON.parse(raw.value);
    const send = () => syncEnterpriseBatch(tenantId, projectId, batch);
    const res = await send().catch(async (e) => {
      if (
        !(e instanceof ApiRequestError) ||
        e.isAborted ||
        e.isStaleScope ||
        ![0, 502, 503, 504].includes(e.status)
      )
        throw e;
      await new Promise((resolve) => setTimeout(resolve, 800));
      if (id !== seq || currentEpoch !== scopeEpoch.value) throw e;
      return send();
    });
    if (id !== seq) return;
    show.value = false;
    raw.value = "";
    stream.value = source;
    feed.value = undefined;
    ElMessage.success(`已写入 ${res.applied} 条，重复 ${res.repeated} 条`);
    await load(id, 0);
  });
}
function queue() {
  const record = selected.value;
  if (!record) return;
  selected.value = undefined;
  return run(async (id) => {
    const { tenantId, projectId } = scope;
    if (!tenantId || !projectId) return;
    await createEnterpriseWriteback(tenantId, projectId, {
      id: crypto.randomUUID(),
      external_id: record.row.external_id,
      expected: record.seq,
      target: target.value,
    });
    if (id === seq) await load(id, offset.value);
  });
}
function retry(w: EnterpriseWriteState) {
  return run(async (id) => {
    const { tenantId, projectId } = scope;
    if (!tenantId || !projectId) return;
    await retryEnterpriseWriteback(tenantId, projectId, w.id, w.attempts);
    if (id === seq) await load(id, offset.value);
  });
}
watch(selected, () => {
  target.value = "";
});
watch(
  [scopeEpoch, manager],
  () => {
    seq++;
    busy.value = false;
    show.value = false;
    raw.value = stream.value = error.value = "";
    data.value = balance.value = selected.value = feed.value = undefined;
    if (manager.value && scope.projectId && scope.tenantId) void page(0);
  },
  { immediate: true },
);
onBeforeUnmount(() => {
  seq++;
});
</script>
<style scoped>
.enterprise { display: grid; gap: 16px; grid-template-columns: minmax(0, 1fr); }
.stats { display: grid; gap: 14px; grid-template-columns: repeat(4, 1fr); }
article { background: var(--am-surface); border: 1px solid var(--am-border); border-radius: 12px; min-width: 0; padding: 20px; }
small, p { font-size: 13px; color: var(--am-text-muted); line-height: 1.7; }
.expand-meta { font-size: 13px; color: var(--am-text-muted); margin-bottom: 6px; }
b { display: block; margin-top: 10px; font-size: 26px; font-variant-numeric: tabular-nums; }
.bar { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }
.bar :deep(.el-button + .el-button) { margin: 0; }
h3 { font-size: 17px; margin: 0 auto 0 0; }
.pager { margin-top: 12px; justify-content: flex-end; }
.summary, pre { overflow-wrap: anywhere; white-space: pre-wrap; background: var(--am-surface-muted); padding: 14px; border-radius: 8px; margin-bottom: 12px; }
@media (max-width: 900px) { .stats { grid-template-columns: 1fr 1fr; } article { padding: 12px; } }
</style>

