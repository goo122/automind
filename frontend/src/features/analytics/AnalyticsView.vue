<template>
  <div class="analytics-page">
    <AnalyticsNavBar />
    <PageHeader
      title="经营分析"
      description="用自然语言查询拍卖成交、车辆库存与售后理赔数据，系统仅做只读查询。"
    >
      <template #actions>
        <el-button plain @click="router.push('/dashboard')">经营驾驶舱</el-button>
        <el-button plain @click="router.push('/auction-weekly')">成交周报</el-button>
      </template>
    </PageHeader>

    <!-- 提问区置顶 -->
    <SectionCard title="问经营数据">
      <SuggestionChips
        v-if="starterQuestions.length > 0"
        title="常用分析问题："
        :items="starterQuestions"
        class="mb-3"
        @select="handleStarter"
      />

      <div class="query-bar">
        <el-input
          v-model="questionInput"
          placeholder="例如：统计各城市拍卖成交的台次与平均成交价"
          :disabled="running"
          data-testid="text2sql-input"
          @keyup.enter="handleRun"
        />
        <el-button
          type="primary"
          :loading="running"
          :disabled="!questionInput.trim()"
          data-testid="text2sql-run-btn"
          @click="handleRun"
        >
          查询
        </el-button>
      </div>

      <el-alert
        v-if="queryError"
        type="error"
        show-icon
        class="mt-3"
        :title="queryError"
        @close="queryError = null"
      />
    </SectionCard>

    <!-- 查询结果 -->
    <SectionCard
      v-if="result"
      class="mt-4"
      :title="result.status === 'succeeded' ? '分析结果' : '提示'"
      data-testid="text2sql-result-card"
    >
      <template #extra>
        <div class="result-badges">
          <el-button size="small" @click="result = null">返回图表总览</el-button>
          <StatusTag kind="analyticsStatus" :value="result.status" />
          <span v-if="result.status === 'succeeded'" class="meta-text">
            共 {{ result.row_count }} 条记录
          </span>
          <el-button
            v-if="result.status === 'succeeded' && (result.rows?.length ?? 0) > 0"
            size="small"
            plain
            @click="exportCsv"
          >
            导出表格
          </el-button>
        </div>
      </template>

      <p v-if="result.status === 'succeeded'" class="result-explanation">
        {{ result.explanation }}
      </p>
      <el-alert
        v-else
        type="warning"
        show-icon
        :closable="false"
        title="这个问题超出了可查询范围，请换一种问法或选择上方的常用问题。"
      />

      <SimpleBarChart
        v-if="result.status === 'succeeded' && (result.rows?.length ?? 0) >= 2"
        :columns="result.columns ?? []"
        :rows="result.rows ?? []"
        class="mt-3"
      />

      <el-table
        v-if="result.status === 'succeeded' && (result.rows?.length ?? 0) > 0"
        :data="result.rows ?? []"
        border
        stripe
        size="small"
        class="mt-3"
        data-testid="text2sql-result-table"
      >
        <el-table-column
          v-for="col in result.columns ?? []"
          :key="col"
          :prop="col"
          :label="getLabel('analyticsColumn', col)"
          min-width="130"
        >
          <template #default="{ row }">
            {{ formatCellValue(col, row[col]) }}
          </template>
        </el-table-column>
      </el-table>

      <el-empty
        v-else-if="result.status === 'succeeded'"
        description="没有查到符合条件的数据"
        :image-size="60"
      />

      <TechDetails v-if="result.sql || result.model_revision">
        <div class="tech-meta-line">
          <span>耗时：{{ result.execution_ms }} ms</span>
          <span v-if="result.model_revision"> · 模型：{{ result.model_revision }}</span>
        </div>
        <pre v-if="result.sql" class="sql-box" data-testid="text2sql-sql-preview"><code>{{ result.sql }}</code></pre>
      </TechDetails>
    </SectionCard>

    <BusinessCharts v-else-if="overview" class="mt-4" :data="overview" />
    <el-alert v-else-if="overviewError" class="mt-4" type="warning" :title="overviewError" />

    <!-- 可查询的数据范围（折叠在底部） -->
    <el-collapse class="mt-4 scope-collapse">
      <el-collapse-item title="可查询的经营数据范围" name="scope">
        <div class="view-grid">
          <div
            v-for="view in catalog?.views ?? []"
            :key="view.view_name"
            class="scope-view-card"
          >
            <div class="scope-view-title">{{ cleanViewTitle(view.title) }}</div>
            <p class="scope-view-desc">{{ view.description }}</p>
            <TechDetails title="技术字段详情">
              <code>{{ view.view_name }}</code>
              <div class="mt-2">{{ view.columns.join("、") }}</div>
            </TechDetails>
          </div>
        </div>
      </el-collapse-item>
    </el-collapse>
  </div>
</template>

<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { getAnalyticsOverview, listAnalyticsViews, runText2Sql, type AnalyticsOverviewData } from "@/api/analytics";
import BusinessCharts from "./BusinessCharts.vue";
import type { AnalyticsCatalogData, Text2SqlResult } from "@/api/types";
import AnalyticsNavBar from "@/components/AnalyticsNavBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import SectionCard from "@/components/SectionCard.vue";
import SimpleBarChart from "@/components/SimpleBarChart.vue";
import StatusTag from "@/components/StatusTag.vue";
import SuggestionChips from "@/components/SuggestionChips.vue";
import TechDetails from "@/components/TechDetails.vue";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import { formatCellValue, todayDateString } from "@/utils/format";
import { getLabel } from "@/utils/labels";

const route = useRoute();
const router = useRouter();
const scopeStore = useScopeStore();

const catalog = ref<AnalyticsCatalogData | null>(null);
const questionInput = ref("");
const running = ref(false);
const queryError = ref<string | null>(null);
const result = ref<Text2SqlResult | null>(null);
const overview = ref<AnalyticsOverviewData | null>(null);
const overviewError = ref("");

watch(() => scopeStore.scopeEpoch, async () => {
  const { tenantId, projectId, scopeEpoch } = scopeStore;
  overview.value = null;
  overviewError.value = "";
  if (!tenantId || !projectId) return;
  try {
    const data = await getAnalyticsOverview(tenantId, projectId);
    if (scopeStore.scopeEpoch === scopeEpoch) overview.value = data;
  } catch (err) {
    if (scopeStore.scopeEpoch === scopeEpoch) overviewError.value = formatApiErrorMessage(err, "图表加载失败");
  }
}, { immediate: true });

const starterQuestions = computed(() =>
  (catalog.value?.starter_questions ?? []).map((q) => q.replace(/（completed）/g, "")),
);

function cleanViewTitle(title: string): string {
  return title.replace(/视图$/, "");
}

async function consumeRouteQuery(): Promise<void> {
  const q = typeof route.query.q === "string" ? route.query.q.trim() : "";
  if (!q || !scopeStore.tenantId || !scopeStore.projectId) {
    return;
  }
  questionInput.value = q;
  await router.replace({ path: "/analytics" });
  await handleRun();
}

async function loadCatalog(): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.projectId) {
    return;
  }
  try {
    catalog.value = await listAnalyticsViews(scopeStore.tenantId, scopeStore.projectId);
    await consumeRouteQuery();
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "加载可查询数据范围失败"));
  }
}

function handleStarter(q: string): void {
  questionInput.value = q;
  void handleRun();
}

async function handleRun(): Promise<void> {
  const q = questionInput.value.trim();
  if (!q || !scopeStore.tenantId || !scopeStore.projectId || running.value) {
    return;
  }
  running.value = true;
  result.value = null;
  queryError.value = null;
  try {
    result.value = await runText2Sql(scopeStore.tenantId, scopeStore.projectId, {
      question: q,
      max_rows: 50,
    });
  } catch (err) {
    queryError.value = formatApiErrorMessage(err, "查询未成功，请调整问法后重试");
  } finally {
    running.value = false;
  }
}

function exportCsv(): void {
  const rows = result.value?.rows ?? [];
  const cols = result.value?.columns ?? [];
  if (rows.length === 0 || cols.length === 0) {
    return;
  }
  const escapeCsv = (val: unknown): string => {
    const raw = val === null || val === undefined ? "" : String(val);
    const safe = /^\s*[=+@-]/.test(raw) ? `'${raw}` : raw;
    return `"${safe.replace(/"/g, '""')}"`;
  };
  const headerLine = cols.map((col) => escapeCsv(getLabel("analyticsColumn", col))).join(",");
  const lines = [
    headerLine,
    ...rows.map((row) => cols.map((c) => escapeCsv(formatCellValue(c, row[c]))).join(",")),
  ];
  const blob = new Blob(["\uFEFF" + lines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `经营数据_${todayDateString()}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

watch(
  () => [scopeStore.tenantId, scopeStore.projectId],
  () => {
    result.value = null;
    void loadCatalog();
  },
);

onMounted(() => {
  void loadCatalog();
});
</script>

<style scoped>
.query-bar {
  display: flex;
  gap: 10px;
}

.result-badges {
  display: flex;
  align-items: center;
  gap: 10px;
}

.meta-text {
  font-size: 12px;
  color: var(--am-text-muted);
}

.result-explanation {
  margin: 0;
  font-size: 14px;
  color: var(--am-text-strong);
  line-height: 1.55;
}

.tech-meta-line {
  font-size: 12px;
  color: var(--am-text-muted);
  margin-bottom: 8px;
}

.sql-box {
  margin: 0;
  padding: 12px;
  background: #0f172a;
  color: #e2e8f0;
  border-radius: 8px;
  font-size: 12px;
  overflow-x: auto;
}

.scope-collapse {
  background: var(--am-surface);
  border: 1px solid var(--am-border);
  border-radius: var(--am-radius-card);
  padding: 0 16px;
}

.view-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 12px;
}

.scope-view-card {
  padding: 12px 14px;
  border: 1px solid var(--am-border);
  border-radius: 8px;
  background: var(--am-surface-muted);
}

.scope-view-title {
  font-weight: 600;
  font-size: 14px;
  color: var(--am-text-strong);
}

.scope-view-desc {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--am-text-muted);
  line-height: 1.5;
}
</style>
