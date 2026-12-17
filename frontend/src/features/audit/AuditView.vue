<template>
  <div class="audit-page">
    <ModuleHubBar hub="governance" />
    <PageHeader
      title="操作记录"
      description="查看当前业务线与集团的关键业务操作及安全记录。"
    />

    <el-tabs v-model="activeBranch" type="border-card">
      <el-tab-pane
        v-if="scopeStore.can(PERM_PROJECT_AUDIT_READ)"
        label="业务线操作"
        name="project"
      >
        <AuditEventTable
          :events="projectEvents"
          :loading="loadingProject"
          :has-more="Boolean(projectNextCursor)"
          :action="projectFilters.action"
          :since="projectFilters.since"
          :until="projectFilters.until"
          table-test-id="project-audit-table"
          @update:action="projectFilters.action = $event"
          @update:since="projectFilters.since = $event"
          @update:until="projectFilters.until = $event"
          @search="loadProjectEvents(true)"
          @load-more="loadProjectEvents(false)"
        />
      </el-tab-pane>

      <el-tab-pane
        v-if="scopeStore.can(PERM_TENANT_AUDIT_READ)"
        label="集团管理操作"
        name="tenant"
      >
        <AuditEventTable
          :events="tenantEvents"
          :loading="loadingTenant"
          :has-more="Boolean(tenantNextCursor)"
          :action="tenantFilters.action"
          :since="tenantFilters.since"
          :until="tenantFilters.until"
          table-test-id="tenant-audit-table"
          @update:action="tenantFilters.action = $event"
          @update:since="tenantFilters.since = $event"
          @update:until="tenantFilters.until = $event"
          @search="loadTenantEvents(true)"
          @load-more="loadTenantEvents(false)"
        />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup lang="ts">
import { ElMessage } from "element-plus";
import { onMounted, reactive, ref, watch } from "vue";
import { listProjectAuditEvents, listTenantAuditEvents } from "@/api/audit";
import { ApiRequestError, type AuditEventItem } from "@/api/types";
import AuditEventTable from "@/components/AuditEventTable.vue";
import ModuleHubBar from "@/components/ModuleHubBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import { PERM_PROJECT_AUDIT_READ, PERM_TENANT_AUDIT_READ } from "@/utils/permissions";

const scopeStore = useScopeStore();

const activeBranch = ref<"project" | "tenant">(
  scopeStore.can(PERM_PROJECT_AUDIT_READ) ? "project" : "tenant",
);

const loadingProject = ref(false);
const loadingTenant = ref(false);
const projectEvents = ref<AuditEventItem[]>([]);
const tenantEvents = ref<AuditEventItem[]>([]);
const projectNextCursor = ref<string | null>(null);
const tenantNextCursor = ref<string | null>(null);

const projectFilters = reactive({
  action: "",
  since: null as string | null,
  until: null as string | null,
});

const tenantFilters = reactive({
  action: "",
  since: null as string | null,
  until: null as string | null,
});

async function loadProjectEvents(reset: boolean): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.projectId || !scopeStore.can(PERM_PROJECT_AUDIT_READ)) {
    projectEvents.value = [];
    projectNextCursor.value = null;
    return;
  }
  loadingProject.value = true;
  try {
    const page = await listProjectAuditEvents(scopeStore.tenantId, scopeStore.projectId, {
      action: projectFilters.action.trim() || undefined,
      since: projectFilters.since || undefined,
      until: projectFilters.until || undefined,
      cursor: reset ? null : projectNextCursor.value,
      pageSize: 20,
    });
    projectEvents.value = reset ? page.items : [...projectEvents.value, ...page.items];
    projectNextCursor.value = page.next_cursor ?? null;
  } catch (err) {
    if (!(err instanceof ApiRequestError && (err.isAborted || err.isStaleScope))) {
      ElMessage.error(formatApiErrorMessage(err, "加载业务线操作记录失败"));
    }
  } finally {
    loadingProject.value = false;
  }
}

async function loadTenantEvents(reset: boolean): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.can(PERM_TENANT_AUDIT_READ)) {
    tenantEvents.value = [];
    tenantNextCursor.value = null;
    return;
  }
  loadingTenant.value = true;
  try {
    const page = await listTenantAuditEvents(scopeStore.tenantId, {
      action: tenantFilters.action.trim() || undefined,
      since: tenantFilters.since || undefined,
      until: tenantFilters.until || undefined,
      cursor: reset ? null : tenantNextCursor.value,
      pageSize: 20,
    });
    tenantEvents.value = reset ? page.items : [...tenantEvents.value, ...page.items];
    tenantNextCursor.value = page.next_cursor ?? null;
  } catch (err) {
    if (!(err instanceof ApiRequestError && (err.isAborted || err.isStaleScope))) {
      ElMessage.error(formatApiErrorMessage(err, "加载集团操作记录失败"));
    }
  } finally {
    loadingTenant.value = false;
  }
}

async function reloadAll(): Promise<void> {
  if (scopeStore.can(PERM_PROJECT_AUDIT_READ) && activeBranch.value !== "tenant") {
    activeBranch.value = "project";
  } else if (scopeStore.can(PERM_TENANT_AUDIT_READ) && !scopeStore.can(PERM_PROJECT_AUDIT_READ)) {
    activeBranch.value = "tenant";
  }
  await Promise.all([loadProjectEvents(true), loadTenantEvents(true)]);
}

watch(
  () => [scopeStore.tenantId, scopeStore.projectId],
  () => {
    void reloadAll();
  },
);

onMounted(() => {
  void reloadAll();
});
</script>
