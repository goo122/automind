<template>
  <div v-if="chartData.length > 0" class="am-chart-card">
    <div class="am-chart-head">
      <span class="am-chart-title">图表视图：{{ metricLabel }}</span>
      <el-select
        v-if="numericColumns.length > 1"
        v-model="selectedMetric"
        size="small"
        style="width: 180px"
      >
        <el-option
          v-for="col in numericColumns"
          :key="col"
          :label="getLabel('analyticsColumn', col)"
          :value="col"
        />
      </el-select>
    </div>

    <div class="am-bars">
      <div v-for="(item, idx) in chartData" :key="`${item.label}-${idx}`" class="am-bar-row">
        <div class="am-bar-label" :title="item.label">{{ item.label }}</div>
        <div class="am-bar-track">
          <div
            class="am-bar-fill"
            :style="{ width: `${item.pct}%` }"
          />
        </div>
        <div class="am-bar-val">{{ item.formatted }}</div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { formatCellValue } from "@/utils/format";
import { getLabel } from "@/utils/labels";

const props = defineProps<{
  columns: string[];
  rows: Array<Record<string, unknown>>;
}>();

const numericColumns = computed(() => {
  if (props.rows.length === 0) return [];
  return props.columns.filter((col) => {
    const val = props.rows.find((r) => r[col] !== null && r[col] !== undefined)?.[col];
    return typeof val === "number";
  });
});

const labelColumn = computed(() => {
  return (
    props.columns.find((col) => !numericColumns.value.includes(col)) ??
    props.columns[0] ??
    ""
  );
});

const selectedMetric = ref("");

watch(
  numericColumns,
  (cols) => {
    if (cols.length > 0 && !cols.includes(selectedMetric.value)) {
      selectedMetric.value = cols[0];
    }
  },
  { immediate: true },
);

const metricLabel = computed(() =>
  selectedMetric.value ? getLabel("analyticsColumn", selectedMetric.value) : "",
);

const chartData = computed(() => {
  if (!labelColumn.value || !selectedMetric.value || props.rows.length < 2) {
    return [];
  }
  const sliced = props.rows.slice(0, 12);
  const values = sliced.map((r) => {
    const raw = r[selectedMetric.value];
    return typeof raw === "number" ? raw : 0;
  });
  const maxVal = Math.max(...values, 0);
  if (maxVal <= 0) {
    return [];
  }
  return sliced.map((row, idx) => {
    const rawLabel = row[labelColumn.value];
    const labelText = formatCellValue(labelColumn.value, rawLabel);
    const val = values[idx];
    const pct = Math.max(4, Math.round((val / maxVal) * 100));
    return {
      label: labelText,
      formatted: formatCellValue(selectedMetric.value, val),
      pct,
    };
  });
});
</script>

<style scoped>
.am-chart-card {
  border: 1px solid var(--am-border);
  border-radius: 10px;
  background: var(--am-surface-muted);
  padding: 14px 16px;
  margin-bottom: 14px;
}

.am-chart-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}

.am-chart-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--am-text-strong);
}

.am-bars {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.am-bar-row {
  display: grid;
  grid-template-columns: 120px 1fr 110px;
  align-items: center;
  gap: 10px;
  font-size: 12px;
}

.am-bar-label {
  color: var(--am-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.am-bar-track {
  height: 10px;
  border-radius: 999px;
  background: #e2e8f0;
  overflow: hidden;
}

.am-bar-fill {
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #3b82f6, #2563eb);
  transition: width 0.25s ease;
}

.am-bar-val {
  text-align: right;
  font-weight: 600;
  color: var(--am-text-strong);
  font-variant-numeric: tabular-nums;
}
</style>
