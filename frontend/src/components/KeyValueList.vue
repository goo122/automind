<template>
  <div v-if="entries.length > 0" class="am-kv-wrap">
    <el-descriptions :column="column" border size="small">
      <el-descriptions-item v-for="item in entries" :key="item.key" :label="item.label">
        {{ item.value }}
      </el-descriptions-item>
    </el-descriptions>
  </div>
  <div v-else class="am-kv-empty">{{ emptyText }}</div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { formatCellValue } from "@/utils/format";
import { getLabel } from "@/utils/labels";

const props = withDefaults(
  defineProps<{
    data: Record<string, unknown> | null | undefined;
    column?: number;
    maxItems?: number;
    emptyText?: string;
  }>(),
  {
    column: 1,
    maxItems: 20,
    emptyText: "暂无详细信息",
  },
);

function formatValue(key: string, val: unknown): string {
  if (val === null || val === undefined || val === "") {
    return "-";
  }
  if (Array.isArray(val)) {
    if (val.length === 0) return "无";
    return `共 ${val.length} 项`;
  }
  if (typeof val === "object") {
    const obj = val as Record<string, unknown>;
    const summaryParts = Object.entries(obj)
      .slice(0, 4)
      .map(([k, v]) => `${getLabel("fieldKey", k, k)}：${formatCellValue(k, v)}`);
    return summaryParts.join("；") || "-";
  }
  return formatCellValue(key, val);
}

const entries = computed(() => {
  if (!props.data || typeof props.data !== "object") {
    return [];
  }
  return Object.entries(props.data)
    .filter(([, val]) => val !== undefined)
    .slice(0, props.maxItems)
    .map(([key, val]) => ({
      key,
      label: getLabel("fieldKey", key, key),
      value: formatValue(key, val),
    }));
});
</script>

<style scoped>
.am-kv-wrap :deep(.el-descriptions__label) {
  min-width: 120px;
  white-space: nowrap;
}

.am-kv-empty {
  font-size: 12px;
  color: var(--am-text-muted);
}
</style>
