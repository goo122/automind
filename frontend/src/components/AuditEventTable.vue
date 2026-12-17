<template>
  <div>
    <div class="filter-bar">
      <el-select
        :model-value="action"
        filterable
        allow-create
        clearable
        placeholder="全部操作类型"
        style="width: 220px"
        @update:model-value="$emit('update:action', $event ?? '')"
      >
        <el-option
          v-for="opt in AUDIT_ACTION_OPTIONS"
          :key="opt.value"
          :label="opt.label"
          :value="opt.value"
        />
      </el-select>
      <el-date-picker
        :model-value="since"
        type="datetime"
        value-format="YYYY-MM-DDTHH:mm:ss[Z]"
        placeholder="起始时间"
        clearable
        @update:model-value="$emit('update:since', $event)"
      />
      <el-date-picker
        :model-value="until"
        type="datetime"
        value-format="YYYY-MM-DDTHH:mm:ss[Z]"
        placeholder="截止时间"
        clearable
        @update:model-value="$emit('update:until', $event)"
      />
      <el-button type="primary" plain @click="$emit('search')">查询</el-button>
      <el-button v-if="events.length > 0" plain @click="exportCsv">导出记录</el-button>
    </div>

    <el-table
      v-loading="loading"
      :data="events"
      border
      stripe
      size="small"
      :data-testid="tableTestId"
      empty-text="暂无操作记录"
    >
      <el-table-column type="expand">
        <template #default="{ row }">
          <div class="audit-expand">
            <KeyValueList :data="row.metadata" :column="2" empty-text="无附加详情" />
            <TechDetails>
              <div>资源编号：{{ row.resource_id ?? "-" }}</div>
              <div>操作人编号：{{ row.actor_id ?? "-" }}</div>
              <div>请求追踪号：{{ row.request_id }}</div>
            </TechDetails>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="时间" width="165">
        <template #default="{ row }">
          <el-tooltip :content="formatDateTime(row.created_at)" placement="top">
            <span>{{ formatRelativeTime(row.created_at) }}</span>
          </el-tooltip>
        </template>
      </el-table-column>

      <el-table-column label="操作内容" min-width="160">
        <template #default="{ row }">
          <strong>{{ getLabel("auditAction", row.action) }}</strong>
        </template>
      </el-table-column>

      <el-table-column label="涉及对象" width="140">
        <template #default="{ row }">
          {{ getLabel("resourceType", row.resource_type) }}
        </template>
      </el-table-column>

      <el-table-column label="结果" width="105">
        <template #default="{ row }">
          <StatusTag kind="auditResult" :value="row.result" />
        </template>
      </el-table-column>

      <el-table-column label="摘要" min-width="200">
        <template #default="{ row }">
          <span class="audit-summary">{{ summarizeMetadata(row.metadata) }}</span>
        </template>
      </el-table-column>
    </el-table>

    <div v-if="hasMore" class="load-more">
      <el-button size="small" :loading="loading" @click="$emit('loadMore')">
        加载更多
      </el-button>
    </div>
  </div>
</template>

<script setup lang="ts">
import type { AuditEventItem } from "@/api/types";
import KeyValueList from "@/components/KeyValueList.vue";
import StatusTag from "@/components/StatusTag.vue";
import TechDetails from "@/components/TechDetails.vue";
import { formatDateTime, formatRelativeTime, todayDateString } from "@/utils/format";
import { AUDIT_ACTION_OPTIONS, getLabel } from "@/utils/labels";

const props = defineProps<{
  events: AuditEventItem[];
  loading: boolean;
  hasMore: boolean;
  action: string;
  since: string | null;
  until: string | null;
  tableTestId: string;
}>();

defineEmits<{
  "update:action": [val: string];
  "update:since": [val: string | null];
  "update:until": [val: string | null];
  search: [];
  loadMore: [];
}>();

function summarizeMetadata(meta: Record<string, unknown> | null | undefined): string {
  if (!meta || typeof meta !== "object") {
    return "-";
  }
  const entries = Object.entries(meta)
    .filter(([, v]) => v !== null && v !== undefined && typeof v !== "object")
    .slice(0, 3);
  if (entries.length === 0) {
    return "展开查看详情";
  }
  return entries.map(([k, v]) => `${getLabel("fieldKey", k, k)}：${String(v)}`).join(" · ");
}

function exportCsv(): void {
  if (props.events.length === 0) return;
  const escape = (v: string) => `"${v.replace(/"/g, '""')}"`;
  const headers = ["时间", "操作内容", "涉及对象", "结果", "摘要"];
  const rows = props.events.map((e) =>
    [
      formatDateTime(e.created_at),
      getLabel("auditAction", e.action),
      getLabel("resourceType", e.resource_type),
      getLabel("auditResult", e.result),
      summarizeMetadata(e.metadata),
    ]
      .map(escape)
      .join(","),
  );
  const blob = new Blob(["\uFEFF" + [headers.map(escape).join(","), ...rows].join("\n")], {
    type: "text/csv;charset=utf-8;",
  });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `操作记录_${todayDateString()}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}
</script>

<style scoped>
.filter-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-bottom: 14px;
}

.audit-expand {
  padding: 10px 16px;
}

.audit-summary {
  font-size: 12px;
  color: var(--am-text-muted);
}

.load-more {
  margin-top: 14px;
  text-align: center;
}
</style>
