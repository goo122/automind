<template>
  <div class="members-page">
    <ModuleHubBar hub="governance" />
    <PageHeader
      title="团队成员"
      description="管理当前集团与业务线的成员角色及访问权限。"
    />

    <el-tabs v-model="activeTab" type="border-card">
      <!-- 业务线成员 -->
      <el-tab-pane
        v-if="scopeStore.can(PERM_PROJECT_MEMBER_READ)"
        label="业务线成员"
        name="project"
      >
        <div class="tab-toolbar">
          <div class="toolbar-filters">
            <span class="scope-hint">
              当前业务线：<strong>{{ scopeStore.currentProject?.name ?? "-" }}</strong>
            </span>
            <el-input
              v-model="projectSearch"
              size="small"
              clearable
              placeholder="搜索姓名或邮箱"
              style="width: 190px"
            />
            <el-select
              v-model="projectRoleFilter"
              size="small"
              clearable
              placeholder="全部角色"
              style="width: 140px"
            >
              <el-option label="业务线管理员" value="project_admin" />
              <el-option label="业务分析员" value="analyst" />
              <el-option label="资料管理员" value="operator" />
              <el-option label="合规审计员" value="auditor" />
            </el-select>
          </div>
          <el-button
            v-if="canManageProjectMembers"
            type="primary"
            size="small"
            data-testid="add-project-member-btn"
            @click="openAddProjectDialog"
          >
            + 添加成员
          </el-button>
        </div>

        <el-table
          v-loading="loadingProject"
          :data="filteredProjectMembers"
          border
          stripe
          row-key="user_id"
          data-testid="project-members-table"
        >
          <el-table-column prop="username" label="姓名" min-width="130" />
          <el-table-column prop="email" label="邮箱" min-width="210" />
          <el-table-column label="业务线角色" width="150">
            <template #default="{ row }">
              <el-tag size="small">{{ PROJECT_ROLE_LABELS[row.role] ?? row.role }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="110">
            <template #default="{ row }">
              <StatusTag kind="memberStatus" :value="row.status" />
            </template>
          </el-table-column>
          <el-table-column label="操作" width="160">
            <template #default="{ row }">
              <template v-if="canManageProjectMembers">
                <el-button
                  size="small"
                  link
                  type="primary"
                  data-testid="edit-project-member-btn"
                  @click="openEditProjectDialog(row)"
                >
                  调整角色
                </el-button>
                <el-button
                  size="small"
                  link
                  type="danger"
                  data-testid="remove-project-member-btn"
                  @click="confirmRemoveProjectMember(row)"
                >
                  移除
                </el-button>
              </template>
              <span v-else class="readonly-hint">只读</span>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <!-- 集团成员 -->
      <el-tab-pane
        v-if="scopeStore.can(PERM_TENANT_MEMBER_READ)"
        label="集团成员"
        name="tenant"
      >
        <div class="tab-toolbar">
          <div class="toolbar-filters">
            <span class="scope-hint">
              当前集团：<strong>{{ scopeStore.currentTenant?.name ?? "-" }}</strong>
            </span>
            <el-input
              v-model="tenantSearch"
              size="small"
              clearable
              placeholder="搜索姓名或邮箱"
              style="width: 190px"
            />
            <el-select
              v-model="tenantRoleFilter"
              size="small"
              clearable
              placeholder="全部角色"
              style="width: 140px"
            >
              <el-option label="集团所有者" value="tenant_owner" />
              <el-option label="集团管理员" value="tenant_admin" />
              <el-option label="集团成员" value="tenant_member" />
            </el-select>
          </div>
          <el-button
            v-if="canManageTenantMembers"
            type="primary"
            size="small"
            data-testid="add-tenant-member-btn"
            @click="openAddTenantDialog"
          >
            + 添加成员
          </el-button>
        </div>

        <el-table
          v-loading="loadingTenant"
          :data="filteredTenantMembers"
          border
          stripe
          row-key="user_id"
          data-testid="tenant-members-table"
        >
          <el-table-column prop="username" label="姓名" min-width="130" />
          <el-table-column prop="email" label="邮箱" min-width="210" />
          <el-table-column label="集团角色" width="150">
            <template #default="{ row }">
              <el-tag size="small">{{ TENANT_ROLE_LABELS[row.role] ?? row.role }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="110">
            <template #default="{ row }">
              <StatusTag kind="memberStatus" :value="row.status" />
            </template>
          </el-table-column>
          <el-table-column label="操作" width="160">
            <template #default="{ row }">
              <template v-if="canManageTenantMembers">
                <el-button size="small" link type="primary" @click="openEditTenantDialog(row)">
                  调整角色
                </el-button>
                <el-button
                  size="small"
                  link
                  type="danger"
                  @click="confirmRemoveTenantMember(row)"
                >
                  移除
                </el-button>
              </template>
              <span v-else class="readonly-hint">只读</span>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>
    </el-tabs>

    <!-- 业务线成员弹窗 -->
    <el-dialog
      v-model="projectDialog.visible"
      :title="projectDialog.isCreate ? '添加业务线成员' : '调整成员角色与状态'"
      width="460px"
    >
      <el-form label-position="top">
        <el-form-item v-if="projectDialog.isCreate" label="选择成员" required>
          <el-select
            v-if="tenantMembers.length > 0"
            v-model="projectDialog.userId"
            filterable
            allow-create
            placeholder="搜索成员姓名或邮箱"
            style="width: 100%"
            data-testid="project-member-user-select"
          >
            <el-option
              v-for="tm in tenantMembers"
              :key="tm.user_id"
              :label="`${tm.username} (${tm.email})`"
              :value="tm.user_id"
            />
          </el-select>
          <el-input
            v-else
            v-model="projectDialog.userId"
            placeholder="请输入已加入集团的成员编号"
            data-testid="project-member-user-input"
          />
        </el-form-item>

        <el-form-item label="业务线角色" required>
          <el-select v-model="projectDialog.role" style="width: 100%">
            <el-option label="业务分析员" value="analyst" />
            <el-option label="资料管理员" value="operator" />
            <el-option label="合规审计员" value="auditor" />
            <el-option
              v-if="scopeStore.can(PERM_PROJECT_MEMBER_MANAGE_ADMIN)"
              label="业务线管理员"
              value="project_admin"
            />
          </el-select>
          <div class="role-hint">{{ ROLE_DESCRIPTIONS[projectDialog.role] }}</div>
        </el-form-item>

        <el-form-item label="成员状态" required>
          <el-select v-model="projectDialog.status" style="width: 100%">
            <el-option label="正常" value="active" />
            <el-option label="已停用（暂停当前业务线权限）" value="disabled" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="projectDialog.visible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="projectDialog.saving"
          data-testid="save-project-member-btn"
          @click="submitProjectMember"
        >
          保存
        </el-button>
      </template>
    </el-dialog>

    <!-- 集团成员弹窗 -->
    <el-dialog
      v-model="tenantDialog.visible"
      :title="tenantDialog.isCreate ? '添加集团成员' : '调整集团成员角色与状态'"
      width="440px"
    >
      <el-form label-position="top">
        <el-form-item v-if="tenantDialog.isCreate" label="成员账号标识" required>
          <el-input v-model="tenantDialog.userId" placeholder="请输入已注册员工账号标识" />
        </el-form-item>
        <el-form-item label="集团角色" required>
          <el-select v-model="tenantDialog.role" style="width: 100%">
            <el-option label="集团成员" value="tenant_member" />
            <el-option
              v-if="scopeStore.can(PERM_TENANT_MEMBER_MANAGE_ADMIN)"
              label="集团管理员"
              value="tenant_admin"
            />
            <el-option
              v-if="scopeStore.can(PERM_TENANT_MEMBER_MANAGE_ADMIN)"
              label="集团所有者"
              value="tenant_owner"
            />
          </el-select>
          <div class="role-hint">{{ ROLE_DESCRIPTIONS[tenantDialog.role] }}</div>
        </el-form-item>
        <el-form-item label="成员状态" required>
          <el-select v-model="tenantDialog.status" style="width: 100%">
            <el-option label="正常" value="active" />
            <el-option label="已停用（暂停集团权限）" value="disabled" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="tenantDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="tenantDialog.saving" @click="submitTenantMember">
          保存
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, reactive, ref, watch } from "vue";
import {
  deleteProjectMember,
  deleteTenantMember,
  listProjectMembers,
  listTenantMembers,
  upsertProjectMember,
  upsertTenantMember,
} from "@/api/org";
import {
  ApiRequestError,
  type ProjectMemberItem,
  type TenantMemberItem,
  type UpsertProjectMemberRequest,
  type UpsertTenantMemberRequest,
} from "@/api/types";
import ModuleHubBar from "@/components/ModuleHubBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import StatusTag from "@/components/StatusTag.vue";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import { ROLE_DESCRIPTIONS } from "@/utils/labels";
import {
  PERM_PROJECT_MEMBER_MANAGE_ADMIN,
  PERM_PROJECT_MEMBER_MANAGE_REGULAR,
  PERM_PROJECT_MEMBER_READ,
  PERM_TENANT_MEMBER_MANAGE_ADMIN,
  PERM_TENANT_MEMBER_MANAGE_MEMBER,
  PERM_TENANT_MEMBER_READ,
  PROJECT_ROLE_LABELS,
  TENANT_ROLE_LABELS,
} from "@/utils/permissions";

const scopeStore = useScopeStore();

const activeTab = ref<"project" | "tenant">(
  scopeStore.can(PERM_PROJECT_MEMBER_READ) ? "project" : "tenant",
);

const loadingProject = ref(false);
const loadingTenant = ref(false);
const projectMembers = ref<ProjectMemberItem[]>([]);
const tenantMembers = ref<TenantMemberItem[]>([]);
const projectSearch = ref("");
const projectRoleFilter = ref("");
const tenantSearch = ref("");
const tenantRoleFilter = ref("");

const canManageProjectMembers = computed(() =>
  scopeStore.can(PERM_PROJECT_MEMBER_MANAGE_REGULAR),
);
const canManageTenantMembers = computed(() =>
  scopeStore.can(PERM_TENANT_MEMBER_MANAGE_MEMBER),
);

const filteredProjectMembers = computed(() => {
  const kw = projectSearch.value.trim().toLowerCase();
  return projectMembers.value.filter((m) => {
    if (projectRoleFilter.value && m.role !== projectRoleFilter.value) return false;
    if (!kw) return true;
    return (
      m.username.toLowerCase().includes(kw) ||
      m.email.toLowerCase().includes(kw)
    );
  });
});

const filteredTenantMembers = computed(() => {
  const kw = tenantSearch.value.trim().toLowerCase();
  return tenantMembers.value.filter((m) => {
    if (tenantRoleFilter.value && m.role !== tenantRoleFilter.value) return false;
    if (!kw) return true;
    return (
      m.username.toLowerCase().includes(kw) ||
      m.email.toLowerCase().includes(kw)
    );
  });
});

const projectDialog = reactive({
  visible: false,
  isCreate: true,
  saving: false,
  userId: "",
  role: "analyst" as UpsertProjectMemberRequest["role"],
  status: "active" as UpsertProjectMemberRequest["status"],
  revision: 1,
});

const tenantDialog = reactive({
  visible: false,
  isCreate: true,
  saving: false,
  userId: "",
  role: "tenant_member" as UpsertTenantMemberRequest["role"],
  status: "active" as UpsertTenantMemberRequest["status"],
  revision: 1,
});

async function loadProjectList(): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.projectId || !scopeStore.can(PERM_PROJECT_MEMBER_READ)) {
    projectMembers.value = [];
    return;
  }
  loadingProject.value = true;
  try {
    const page = await listProjectMembers(scopeStore.tenantId, scopeStore.projectId, null, 100);
    projectMembers.value = page.items;
  } catch (err) {
    if (!(err instanceof ApiRequestError && (err.isAborted || err.isStaleScope))) {
      ElMessage.error(formatApiErrorMessage(err, "加载业务线成员失败"));
    }
  } finally {
    loadingProject.value = false;
  }
}

async function loadTenantList(): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.can(PERM_TENANT_MEMBER_READ)) {
    tenantMembers.value = [];
    return;
  }
  loadingTenant.value = true;
  try {
    const page = await listTenantMembers(scopeStore.tenantId, null, 100);
    tenantMembers.value = page.items;
  } catch (err) {
    if (!(err instanceof ApiRequestError && (err.isAborted || err.isStaleScope))) {
      ElMessage.error(formatApiErrorMessage(err, "加载集团成员失败"));
    }
  } finally {
    loadingTenant.value = false;
  }
}

async function reloadAll(): Promise<void> {
  if (scopeStore.can(PERM_PROJECT_MEMBER_READ) && activeTab.value !== "tenant") {
    activeTab.value = "project";
  } else if (scopeStore.can(PERM_TENANT_MEMBER_READ) && !scopeStore.can(PERM_PROJECT_MEMBER_READ)) {
    activeTab.value = "tenant";
  }
  await Promise.all([loadProjectList(), loadTenantList()]);
}

function openAddProjectDialog(): void {
  projectDialog.isCreate = true;
  projectDialog.userId = "";
  projectDialog.role = "analyst";
  projectDialog.status = "active";
  projectDialog.visible = true;
}

function openEditProjectDialog(row: ProjectMemberItem): void {
  projectDialog.isCreate = false;
  projectDialog.userId = row.user_id;
  projectDialog.role = row.role as UpsertProjectMemberRequest["role"];
  projectDialog.status = row.status as UpsertProjectMemberRequest["status"];
  projectDialog.revision = row.revision;
  projectDialog.visible = true;
}

async function submitProjectMember(): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.projectId || !projectDialog.userId.trim()) {
    ElMessage.warning("请选择或输入成员");
    return;
  }
  projectDialog.saving = true;
  try {
    await upsertProjectMember(
      scopeStore.tenantId,
      scopeStore.projectId,
      projectDialog.userId.trim(),
      {
        role: projectDialog.role,
        status: projectDialog.status,
      },
      projectDialog.isCreate ? { isCreate: true } : { revision: projectDialog.revision },
    );
    projectDialog.visible = false;
    ElMessage.success(projectDialog.isCreate ? "成员已添加，保存后立即生效" : "成员权限已更新");
    await loadProjectList();
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "保存成员失败"));
    if (err instanceof ApiRequestError && (err.status === 409 || err.status === 412)) {
      await loadProjectList();
    }
  } finally {
    projectDialog.saving = false;
  }
}

async function confirmRemoveProjectMember(row: ProjectMemberItem): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.projectId) {
    return;
  }
  try {
    await ElMessageBox.confirm(
      `确认将 ${row.username}（${row.email}）移出当前业务线吗？移除后立即生效。`,
      "移除成员确认",
      {
        confirmButtonText: "确认移除",
        cancelButtonText: "取消",
        type: "warning",
      },
    );
  } catch {
    return;
  }

  try {
    await deleteProjectMember(scopeStore.tenantId, scopeStore.projectId, row.user_id, row.revision);
    ElMessage.success("成员已移除，权限已立即收回");
    await loadProjectList();
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "移除成员失败"));
    await loadProjectList();
  }
}

function openAddTenantDialog(): void {
  tenantDialog.isCreate = true;
  tenantDialog.userId = "";
  tenantDialog.role = "tenant_member";
  tenantDialog.status = "active";
  tenantDialog.visible = true;
}

function openEditTenantDialog(row: TenantMemberItem): void {
  tenantDialog.isCreate = false;
  tenantDialog.userId = row.user_id;
  tenantDialog.role = row.role as UpsertTenantMemberRequest["role"];
  tenantDialog.status = row.status as UpsertTenantMemberRequest["status"];
  tenantDialog.revision = row.revision;
  tenantDialog.visible = true;
}

async function submitTenantMember(): Promise<void> {
  if (!scopeStore.tenantId || !tenantDialog.userId.trim()) {
    ElMessage.warning("请输入成员账号标识");
    return;
  }
  tenantDialog.saving = true;
  try {
    await upsertTenantMember(
      scopeStore.tenantId,
      tenantDialog.userId.trim(),
      {
        role: tenantDialog.role,
        status: tenantDialog.status,
      },
      tenantDialog.isCreate ? { isCreate: true } : { revision: tenantDialog.revision },
    );
    tenantDialog.visible = false;
    ElMessage.success(tenantDialog.isCreate ? "集团成员已添加" : "集团成员已更新");
    await loadTenantList();
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "保存集团成员失败"));
    if (err instanceof ApiRequestError && (err.status === 409 || err.status === 412)) {
      await loadTenantList();
    }
  } finally {
    tenantDialog.saving = false;
  }
}

async function confirmRemoveTenantMember(row: TenantMemberItem): Promise<void> {
  if (!scopeStore.tenantId) {
    return;
  }
  try {
    await ElMessageBox.confirm(
      `确认移除集团成员 ${row.username}（${row.email}）吗？移除后其在各业务线的权限将一并取消。`,
      "移除集团成员确认",
      {
        confirmButtonText: "确认移除",
        cancelButtonText: "取消",
        type: "warning",
      },
    );
  } catch {
    return;
  }

  try {
    await deleteTenantMember(scopeStore.tenantId, row.user_id, row.revision);
    ElMessage.success("已移除，其在各业务线的权限已同步取消");
    await reloadAll();
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "移除成员失败"));
    await reloadAll();
  }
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

<style scoped>
.tab-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 12px;
}

.toolbar-filters {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.scope-hint {
  font-size: 13px;
  color: var(--am-text);
}

.readonly-hint {
  font-size: 12px;
  color: var(--am-text-subtle);
}

.role-hint {
  margin-top: 6px;
  font-size: 12px;
  color: var(--am-text-muted);
  line-height: 1.4;
}
</style>
