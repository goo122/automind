<template>
  <div>
    <AnalyticsNavBar />
    <PageHeader title="成交周报" description="比较两段已结束的业务周，从成交率变化定位城市或车型，并查看对应成交明细。" />
    <el-alert v-if="error" class="mb-4" type="error" :title="error" show-icon @close="error = ''" />
    <SectionCard title="两周成交率对比" :loading="loading">
      <form class="controls" @submit.prevent="load">
        <label for="auction-week-end">本期结束日</label>
        <el-input id="auction-week-end" v-model="weekEnd" type="date" aria-label="本期结束日" />
        <el-button type="primary" native-type="submit">查询</el-button>
        <el-button plain @click="latest">最近完整两周</el-button>
      </form>
      <p class="note">业务周按北京时间周一至周日计算，成交率等于成交单数除以成交、流拍及取消的总单数。</p>
      <template v-if="comparison">
        <el-alert v-if="!comparison.coverage_confirmed" class="mb-3" type="warning" show-icon :closable="false" data-testid="weekly-coverage-warning"
          title="当前批次尚未确认覆盖两周，页面展示已记录的单据，环比结论待核对。" />
        <el-alert v-else-if="comparison.change_pp === null" class="mb-3" type="info" show-icon :closable="false"
          title="本期或上期没有拍卖单据，成交率变化暂不可比较。" />
        <div class="period-grid" data-testid="weekly-comparison">
          <div class="metric">
            <span>本期 {{ range(comparison.weeks.current) }}</span>
            <strong>{{ rate(comparison.current.completion_rate_pct) }}</strong>
            <span>成交 {{ comparison.current.completed }} / {{ comparison.current.total }} 单</span>
          </div>
          <div class="metric">
            <span>上期 {{ range(comparison.weeks.previous) }}</span>
            <strong>{{ rate(comparison.previous.completion_rate_pct) }}</strong>
            <span>成交 {{ comparison.previous.completed }} / {{ comparison.previous.total }} 单</span>
          </div>
          <div class="metric">
            <span>成交率变动</span>
            <strong data-testid="weekly-change">{{ points(comparison.change_pp) }}</strong>
            <span v-if="comparison.batch_ref">成交批次 {{ comparison.batch_ref }}</span>
          </div>
        </div>
        <p v-if="largestDrop" class="note" data-testid="weekly-largest-drop">
          {{ dimension === 'region' ? '城市' : '车型' }}中，{{ groupName(largestDrop) }} 的下降贡献最大（{{ points(largestDrop.contribution_pp) }}）。
        </p>
      </template>
    </SectionCard>

    <SectionCard v-if="comparison" title="拆分成交变化" class="mt-4" :loading="loading">
      <template #extra>
        <el-radio-group v-model="dimension" size="small" @change="load">
          <el-radio-button value="region">按城市</el-radio-button>
          <el-radio-button value="model">按车型</el-radio-button>
        </el-radio-group>
      </template>
      <p class="note">变化贡献等于该组本期成交数除以全项目本期总单数，再减去上期的对应比例，按绝对值排序。</p>
      <el-table :data="comparison.groups" data-testid="weekly-groups" empty-text="所选时段暂无拍卖记录">
        <el-table-column :label="comparison.dimension === 'region' ? '城市' : '车型'" min-width="180">
          <template #default="{ row }">{{ groupName(row) }}</template>
        </el-table-column>
        <el-table-column label="本期成交率" min-width="135">
          <template #default="{ row }">
            {{ rate(row.current.completion_rate_pct) }}（{{ row.current.completed }}/{{ row.current.total }}）
            <div v-if="row.current.total" class="rate-track"><span :style="{ width: row.current.completion_rate_pct + '%' }" /></div>
          </template>
        </el-table-column>
        <el-table-column label="上期成交率" min-width="135">
          <template #default="{ row }">
            {{ rate(row.previous.completion_rate_pct) }}（{{ row.previous.completed }}/{{ row.previous.total }}）
            <div v-if="row.previous.total" class="rate-track previous"><span :style="{ width: row.previous.completion_rate_pct + '%' }" /></div>
          </template>
        </el-table-column>
        <el-table-column label="变化贡献" min-width="120">
          <template #default="{ row }">{{ points(row.contribution_pp) }}</template>
        </el-table-column>
        <el-table-column label="成交明细" min-width="155">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetails(row, 'current')">本期</el-button>
            <el-button link type="primary" @click="openDetails(row, 'previous')">上期</el-button>
          </template>
        </el-table-column>
      </el-table>
    </SectionCard>

    <SectionCard v-if="selected" :title="`${groupName(selected)} · ${period === 'current' ? '本期' : '上期'}成交明细`" class="mt-4" :loading="loadingDetails">
      <p v-if="details" class="note">{{ range(details.week) }}</p>
      <el-table :data="details?.items ?? []" data-testid="weekly-deal-details" empty-text="这段时间暂无单据">
        <el-table-column prop="deal_no" label="拍卖单号" min-width="150" />
        <el-table-column prop="vin" label="VIN" min-width="170" />
        <el-table-column prop="deal_date" label="日期" min-width="110" />
        <el-table-column label="拍卖结果" min-width="90">
          <template #default="{ row }">{{ getLabel("dealStatus", row.deal_status) }}</template>
        </el-table-column>
        <el-table-column label="成交价" min-width="100">
          <template #default="{ row }">{{ formatYuanExact(row.final_price_yuan) }}</template>
        </el-table-column>
        <el-table-column label="业务入口" min-width="125">
          <template #default="{ row }">
            <el-button v-if="row.has_disposition && scope.can(PERM_PROJECT_DISPOSITION_READ)" link type="primary" @click="router.push({ path: '/vehicle-disposition', query: { vin: row.vin } })">查看库存处置</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="offset > 0 || details?.has_more" class="controls mt-3">
        <el-button :disabled="offset === 0 || loadingDetails" @click="changePage(-1)">上一页</el-button>
        <el-button :disabled="!details?.has_more || loadingDetails" @click="changePage(1)">下一页</el-button>
      </div>
    </SectionCard>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  getAuctionWeekly, getAuctionWeeklyDeals,
  type AuctionWeeklyComparison, type AuctionWeeklyDeals, type AuctionWeeklyGroup,
} from "@/api/auctionWeekly";
import AnalyticsNavBar from "@/components/AnalyticsNavBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import SectionCard from "@/components/SectionCard.vue";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import { formatYuanExact } from "@/utils/format";
import { getLabel } from "@/utils/labels";
import { PERM_PROJECT_DISPOSITION_READ } from "@/utils/permissions";

const router = useRouter();
const route = useRoute();
const scope = useScopeStore();
const dimension = ref<"region" | "model">("region");
const period = ref<"current" | "previous">("current");
const weekEnd = ref("");
const error = ref("");
const comparison = ref<AuctionWeeklyComparison | null>(null);
const details = ref<AuctionWeeklyDeals | null>(null);
const selected = ref<AuctionWeeklyGroup | null>(null);
const loading = ref(false);
const loadingDetails = ref(false);
const offset = ref(0);
const pageSize = 20;
let comparisonRequest = 0;
let detailRequest = 0;
const largestDrop = computed(() => (comparison.value?.change_pp ?? 0) < 0
  ? comparison.value?.groups.find((group) => (group.contribution_pp ?? 0) < 0) : undefined);

function rate(value: number | null) {
  return value === null ? "—" : `${value.toFixed(2)}%`;
}

function points(value: number | null) {
  return value === null ? "—" : `${value > 0 ? "+" : ""}${value.toFixed(2)} 个百分点`;
}

function range(week: {start: string; end: string}) {
  return `${week.start} 至 ${week.end}`;
}

function groupName(group: AuctionWeeklyGroup) {
  return (group.region ?? [group.brand, group.model_name].filter(Boolean).join(" ")) || "未标注";
}

function clearDetails() {
  ++detailRequest;
  selected.value = null;
  details.value = null;
  offset.value = 0;
  loadingDetails.value = false;
}

async function load() {
  const { tenantId, projectId } = scope;
  if (!tenantId || !projectId) return;
  const id = ++comparisonRequest;
  clearDetails();
  comparison.value = null;
  loading.value = true;
  error.value = "";
  try {
    const result = await getAuctionWeekly(tenantId, projectId, {
      dimension: dimension.value, week_end: weekEnd.value || undefined,
    });
    if (id === comparisonRequest) comparison.value = result;
  } catch (err) {
    if (id === comparisonRequest) error.value = formatApiErrorMessage(err, "成交周报加载失败");
  } finally {
    if (id === comparisonRequest) loading.value = false;
  }
}

function latest() {
  weekEnd.value = "";
  void load();
}

function openDetails(group: AuctionWeeklyGroup, which: "current" | "previous") {
  selected.value = group;
  period.value = which;
  offset.value = 0;
  void loadDetails();
}

function changePage(delta: number) {
  offset.value += delta * pageSize;
  void loadDetails();
}

async function loadDetails() {
  const { tenantId, projectId } = scope;
  const group = selected.value;
  if (!tenantId || !projectId || !group || !comparison.value) return;
  const id = ++detailRequest;
  loadingDetails.value = true;
  details.value = null;
  error.value = "";
  try {
    const result = await getAuctionWeeklyDeals(tenantId, projectId, {
      week_end: comparison.value.weeks.current.end, period: period.value,
      region: group.region ?? undefined, brand: group.brand ?? undefined,
      model_name: group.model_name ?? undefined, offset: offset.value, limit: pageSize,
    });
    if (id === detailRequest) details.value = result;
  } catch (err) {
    if (id === detailRequest) error.value = formatApiErrorMessage(err, "成交明细加载失败");
  } finally {
    if (id === detailRequest) loadingDetails.value = false;
  }
}

watch(() => scope.scopeEpoch, () => {
  ++comparisonRequest;
  clearDetails();
  comparison.value = null;
  loading.value = false;
  error.value = "";
  weekEnd.value = typeof route.query.week_end === "string" ? route.query.week_end : "";
  void load();
}, { immediate: true });
</script>

<style scoped>
.rate-track { height: 6px; border-radius: 3px; background: #edf1f8; margin: 5px 0; }
.rate-track span { display: block; height: 100%; background: #3964ed; border-radius: inherit; }
.previous span { background: #849bbc; }
.controls { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.controls :deep(.el-input) { width: 165px; }
.period-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.metric { display: grid; gap: 8px; padding: 14px; border: 1px solid var(--el-border-color); border-radius: 8px; }
.metric strong { font-size: 22px; }
.metric span, .note { color: var(--el-text-color-secondary); }
@media (max-width: 650px) { .period-grid { grid-template-columns: 1fr; } }
</style>
