<template>
  <div>
    <ModuleHubBar hub="operations" />
    <PageHeader title="质保理赔" description="查阅当前业务线的理赔案件，按 VIN 核对车辆档案和售后记录。" />
    <SectionCard title="理赔案件" subtitle="按报案日期从新到旧排列" :loading="loading">
      <form class="filters" @submit.prevent="search">
        <el-input v-model="query" placeholder="单号、VIN 或车型" aria-label="案件搜索" maxlength="120" clearable />
        <el-select v-model="status" placeholder="全部状态" clearable>
          <el-option v-for="key in statuses" :key="key" :label="getLabel('claimStatus', key)" :value="key" />
        </el-select>
        <el-input-number v-model="min" :min="0" :precision="2" :controls="false" placeholder="最低金额（元）" />
        <el-input-number v-model="max" :min="0" :precision="2" :controls="false" placeholder="最高金额（元）" />
        <el-date-picker v-model="dates" type="daterange" value-format="YYYY-MM-DD"
          start-placeholder="报案开始日" end-placeholder="报案结束日" />
        <div>
          <el-button native-type="submit" type="primary">查询</el-button>
          <el-button @click="reset">重置</el-button>
        </div>
      </form>
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
      <section v-if="!error && total" class="overview">
        <div>
          <strong>筛选结果 · {{ total }} 件 · {{ formatYuanExact(totalAmount.toFixed(2)) }}</strong>
          <p>通过率 {{ decided ? (passed * 100 / decided).toFixed(1) + "%" : "暂无已决案件" }}</p>
          <small>已核准及已结案 {{ passed }} 件 / 已决 {{ decided }} 件（含驳回，不含受理中）</small>
        </div>
        <button v-for="bucket in result.distribution" :key="bucket.status" type="button"
          title="按该状态查看案件" @click="drill(bucket.status)">
          {{ getLabel("claimStatus", bucket.status) }} · {{ bucket.count }} 件
          <el-progress :percentage="Math.round(bucket.count / total * 100)" :stroke-width="7" :show-text="false" />
          {{ formatYuanExact(bucket.amount) }}
        </button>
      </section>
      <el-table v-if="!error" :data="result.items" empty-text="未找到匹配的理赔案件" row-key="claim_no">
        <el-table-column prop="claim_no" label="理赔单号" min-width="155" />
        <el-table-column label="车辆" min-width="220">
          <template #default="{ row }">{{ row.model_name }}<br /><small>{{ row.vin }}</small></template>
        </el-table-column>
        <el-table-column label="类别" min-width="120">
          <template #default="{ row }">{{ getLabel("claimCategory", row.claim_category) }}</template>
        </el-table-column>
        <el-table-column label="理赔金额" min-width="130" align="right">
          <template #default="{ row }">{{ formatYuanExact(row.claim_amount_yuan) }}</template>
        </el-table-column>
        <el-table-column prop="reported_at" label="报案日期" min-width="120" />
        <el-table-column label="状态" min-width="100">
          <template #default="{ row }">
            <el-tag v-if="row.stage === 'pending_materials'" type="warning">待补件</el-tag>
            <el-tag v-else-if="row.stage === 'recheck'">待复核</el-tag>
            <StatusTag v-else kind="claimStatus" :value="row.status" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="90" fixed="right">
          <template #default="{ row }"><el-button link type="primary" @click="openCase(row)">看详情</el-button></template>
        </el-table-column>
      </el-table>
      <div v-if="!error && (page > 1 || result.has_more)" class="pages">
        <el-button :disabled="page === 1" @click="load(page - 1)">上一页</el-button>
        第 {{ page }} 页
        <el-button :disabled="!result.has_more" @click="load(page + 1)">下一页</el-button>
      </div>
    </SectionCard>
    <el-drawer :model-value="!!selected" title="理赔详情" size="min(640px, 100%)" @close="selected = null">
      <template v-if="selected">
        <VehicleQuickLinks :vin="selected.vin" current="claims" />
        <el-descriptions :column="2" border>
          <el-descriptions-item label="单号">{{ selected.claim_no }}</el-descriptions-item>
          <el-descriptions-item label="状态"><StatusTag kind="claimStatus" :value="selected.status" /></el-descriptions-item>
          <el-descriptions-item label="报案日期">{{ selected.reported_at }}</el-descriptions-item>
          <el-descriptions-item label="金额">{{ formatYuanExact(selected.claim_amount_yuan) }}</el-descriptions-item>
          <el-descriptions-item label="类别" :span="2">{{ getLabel("claimCategory", selected.claim_category) }}</el-descriptions-item>
          <el-descriptions-item label="报案车辆" :span="2">{{ selected.model_name }} · {{ selected.vin }}</el-descriptions-item>
        </el-descriptions>
        <ClaimReview :key="selected.claim_no" :claim="selected" @open="openCase" @saved="refreshCase" />
        <h3>车辆档案</h3>
        <el-alert v-if="historyError" :title="historyError" type="warning" :closable="false" />
        <el-skeleton v-else-if="!history" :rows="3" animated />
        <template v-else>
          <p>{{ history.vehicle.brand }} {{ history.vehicle.model_name }}</p>
          <p>车况 {{ history.vehicle.condition_grade }} 级 · 里程 {{ history.vehicle.mileage_km.toLocaleString() }} km ·
            电池 SOH {{ history.vehicle.battery_soh == null ? "无数据" : history.vehicle.battery_soh + "%" }}</p>
          <h3>同车其他理赔</h3>
          <p>从最近 30 条记录中排除本案。</p>
          <el-table :data="otherClaims" empty-text="当前范围内暂无其他理赔">
            <el-table-column prop="claim_no" label="单号" min-width="150" />
            <el-table-column prop="reported_at" label="报案日期" min-width="110" />
            <el-table-column label="类别" min-width="110">
              <template #default="{ row }">{{ getLabel("claimCategory", row.claim_category) }}</template>
            </el-table-column>
            <el-table-column label="金额" min-width="105">
              <template #default="{ row }">{{ formatYuanExact(row.claim_amount_yuan) }}</template>
            </el-table-column>
            <el-table-column label="状态">
              <template #default="{ row }">{{ getLabel("claimStatus", row.status) }}</template>
            </el-table-column>
          </el-table>
          <h3>售后工单</h3>
          <p>最多展示 30 条，未关闭工单优先。尚未接入维修结论，需人工核对。</p>
          <el-table :data="history.orders" empty-text="暂无可查工单">
            <el-table-column prop="order_no" label="工单编号" min-width="160" />
            <el-table-column prop="description" label="故障说明" min-width="180" />
            <el-table-column label="状态" min-width="100">
              <template #default="{ row }"><StatusTag kind="workOrder" :value="row.status" /></template>
            </el-table-column>
          </el-table>
        </template>
      </template>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { getClaims, getIntakeHistory, type ClaimCase, type ClaimPage, type IntakeHistory } from "@/api/afterSales";
import ModuleHubBar from "@/components/ModuleHubBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import SectionCard from "@/components/SectionCard.vue";
import StatusTag from "@/components/StatusTag.vue";
import VehicleQuickLinks from "@/components/VehicleQuickLinks.vue";
import ClaimReview from "./ClaimReview.vue";
import { useScopeStore } from "@/stores/scope";
import { useInboxLink } from "@/features/workspace/inboxLink";
import { formatApiErrorMessage } from "@/utils/errors";
import { formatYuanExact } from "@/utils/format";
import { getLabel } from "@/utils/labels";

const scope = useScopeStore();
const statuses: ClaimCase["status"][] = ["open", "approved", "settled", "rejected"];
const query = ref("");
const status = ref("");
const min = ref<number>();
const max = ref<number>();
const dates = ref<string[]>([]);
const page = ref(1);
const loading = ref(false);
const error = ref("");
const result = ref<ClaimPage>({ items: [], has_more: false, distribution: [] });
const total = computed(() => result.value.distribution.reduce((n, b) => n + b.count, 0));
const totalAmount = computed(() => result.value.distribution.reduce((n, b) => n + Number(b.amount), 0));
const passed = computed(() => result.value.distribution.reduce((n, b) =>
  n + (["approved", "settled"].includes(b.status) ? b.count : 0), 0));
const decided = computed(() => passed.value + (result.value.distribution.find(b => b.status === "rejected")?.count ?? 0));
const selected = ref<ClaimCase | null>(null);
const history = ref<IntakeHistory | null>(null);
const historyError = ref("");
const otherClaims = computed(() => history.value?.claims.filter(c => c.claim_no !== selected.value?.claim_no));
let filters: Parameters<typeof getClaims>[2] = {};
let request = 0;
let incomingClaim = useInboxLink("claim");
let incomingQ = useInboxLink("q");

function reset() {
  incomingClaim = "";
  query.value = status.value = "";
  min.value = max.value = undefined;
  dates.value = [];
  selected.value = history.value = null;
  search();
}

function search() {
  filters = {
    search: query.value.trim(), status: status.value || undefined,
    min_amount: min.value, max_amount: max.value,
    start_date: dates.value?.[0], end_date: dates.value?.[1],
  };
  void load(1);
}

async function load(next: number) {
  const id = ++request;
  const { tenantId, projectId } = scope;
  result.value = { items: [], has_more: false, distribution: [] };
  loading.value = false;
  error.value = "";
  if (!tenantId || !projectId) return;
  if (min.value != null && max.value != null && min.value > max.value) {
    error.value = "最低金额不能高于最高金额";
    return;
  }
  loading.value = true;
  try {
    const data = await getClaims(tenantId, projectId, { ...filters, page: next });
    if (id !== request) return;
    page.value = next;
    result.value = data;
    if (incomingClaim) {
      const match = data.items.find(row => row.claim_no === incomingClaim);
      incomingClaim = "";
      if (match) void openCase(match);
      else error.value = "未找到对应的理赔单，请刷新待办。";
    }
  } catch (err) {
    if (id === request) error.value = formatApiErrorMessage(err, "理赔案件加载失败");
  } finally {
    if (id === request) loading.value = false;
  }
}

function drill(value: string) {
  status.value = value;
  filters = { ...filters, status: value };
  void load(1);
}

function refreshCase() {
  selected.value = null;
  void load(1);
}

async function openCase(row: ClaimCase) {
  const { tenantId, projectId } = scope;
  if (!tenantId || !projectId) return;
  selected.value = row;
  history.value = null;
  historyError.value = "";
  try {
    const data = await getIntakeHistory(tenantId, projectId, { type: "vin", number: row.vin });
    if (selected.value?.claim_no === row.claim_no) history.value = data;
  } catch (err) {
    if (selected.value?.claim_no === row.claim_no) historyError.value = formatApiErrorMessage(err, "无法获取车辆档案，请人工核对 VIN");
  }
}

watch(() => scope.scopeEpoch, (_, previous) => {
  if (previous !== undefined) {
    incomingClaim = "";
    incomingQ = "";
  }
  reset();
  if (incomingQ) {
    query.value = incomingQ;
    incomingQ = "";
    search();
  }
}, { immediate: true });
</script>

<style scoped>
.overview { display: flex; gap: 14px; flex-wrap: wrap; margin: 16px 0; align-items: stretch; }
.overview button { flex: 1; min-width: 135px; text-align: left; cursor: pointer; background: var(--el-fill-color-lighter); color: inherit; border: 1px solid var(--el-border-color); border-radius: 8px; padding: 14px; }
.overview button:hover { border-color: var(--el-color-primary); }
.overview :deep(.el-progress) { margin: 10px 0; }
.filters, .pages { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
.filters { margin-bottom: 18px; }
.filters .el-input { width: 240px; }
.filters .el-select, .filters .el-input-number { width: 145px; }
.filters :deep(.el-date-editor) { max-width: 310px; }
.pages { justify-content: flex-end; margin-top: 16px; }
small, p { color: var(--el-text-color-secondary); }
h3 { margin: 24px 0 12px; }
</style>
