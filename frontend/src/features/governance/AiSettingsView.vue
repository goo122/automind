<template>
  <div class="ai-settings-page">
    <ModuleHubBar hub="governance" />
    <PageHeader
      title="AI 配置与用量"
      description="配置当前业务线使用的 AI 模型、数据外发安全等级与每日用量控制。"
    >
      <template #actions>
        <el-button @click="loadAll">刷新</el-button>
      </template>
    </PageHeader>

    <el-row :gutter="16">
      <el-col
        v-if="scopeStore.can(PERM_PROJECT_KB_READ) && scopeStore.projectId"
        :xs="24"
        :lg="scopeStore.can(PERM_TENANT_AUDIT_READ) ? 14 : 24"
        class="mb-4"
      >
        <SectionCard title="当前业务线 AI 配置" :loading="loadingAi">
          <template #extra>
            <el-tag v-if="!canEdit" size="small" type="info">只读</el-tag>
          </template>

          <el-form v-if="settings" label-position="top" :disabled="!canEdit || saving">
            <el-form-item label="对话模型">
              <el-select v-model="draft.chat_profile_id" style="width: 100%">
                <el-option
                  v-for="p in chatProfiles"
                  :key="p.id"
                  :label="formatProfileOption(p)"
                  :value="p.id"
                />
              </el-select>
            </el-form-item>

            <el-form-item label="检索模型">
              <el-select v-model="draft.embedding_profile_id" style="width: 100%">
                <el-option
                  v-for="p in embeddingProfiles"
                  :key="p.id"
                  :label="formatProfileOption(p)"
                  :value="p.id"
                />
              </el-select>
              <div class="field-tip">更换检索模型后，请前往「知识库管理 → 更多操作」重新构建检索。</div>
            </el-form-item>

            <el-form-item label="精排模型（可选）">
              <el-select
                v-model="draft.reranker_profile_id"
                clearable
                placeholder="不启用"
                style="width: 100%"
              >
                <el-option
                  v-for="p in rerankerProfiles"
                  :key="p.id"
                  :label="formatProfileOption(p)"
                  :value="p.id"
                />
              </el-select>
            </el-form-item>

            <el-row :gutter="12">
              <el-col :span="12">
                <el-form-item label="最高允许外发数据密级">
                  <el-select v-model="draft.max_data_class" style="width: 100%">
                    <el-option label="公开级" value="public" />
                    <el-option label="内部级" value="internal" />
                    <el-option label="机密级" value="confidential" />
                  </el-select>
                </el-form-item>
              </el-col>
              <el-col :span="12">
                <el-form-item label="超额控制策略">
                  <el-switch
                    v-model="draft.hard_budget_enabled"
                    active-text="超额自动拦截"
                    inactive-text="仅统计不拦截"
                  />
                </el-form-item>
              </el-col>
            </el-row>

            <el-button
              v-if="canEdit"
              type="primary"
              :loading="saving"
              data-testid="open-ai-confirm-btn"
              @click="openRegionConfirmDialog"
            >
              保存配置
            </el-button>
          </el-form>
        </SectionCard>
      </el-col>

      <el-col
        v-if="scopeStore.can(PERM_TENANT_AUDIT_READ)"
        :xs="24"
        :lg="scopeStore.can(PERM_PROJECT_KB_READ) && scopeStore.projectId ? 10 : 24"
        class="mb-4"
      >
        <SectionCard title="集团今日用量" :loading="loadingUsage">
          <template #extra>
            <el-tag size="small" type="info">{{ usage?.budget_date ?? "今日" }}</el-tag>
          </template>

          <div v-if="usage" class="usage-panel">
            <div class="usage-kpis">
              <div class="usage-kpi">
                <div class="usage-kpi-label">今日调用</div>
                <div class="usage-kpi-val">{{ formatNumber(usage.total_calls) }} 次</div>
              </div>
              <div class="usage-kpi">
                <div class="usage-kpi-label">今日费用</div>
                <div class="usage-kpi-val">{{ microToYuan(usage.spent_cost_micro) }}</div>
              </div>
            </div>

            <div v-if="usagePercent !== null" class="usage-progress-box">
              <div class="usage-progress-head">
                <span>每日额度使用比例</span>
                <strong>{{ usagePercent }}%</strong>
              </div>
              <el-progress
                :percentage="usagePercent"
                :stroke-width="10"
                :show-text="false"
                :status="usagePercent >= 90 ? 'warning' : undefined"
              />
            </div>

            <TechDetails title="查看明细计数（仅管理员可见）">
              <el-descriptions :column="1" border size="small">
                <el-descriptions-item label="已消耗算力单元">
                  {{ formatNumber(usage.spent_tokens) }}
                </el-descriptions-item>
                <el-descriptions-item label="处理中预留">
                  {{ formatNumber(usage.reserved_tokens) }}
                </el-descriptions-item>
                <el-descriptions-item label="每日上限">
                  {{ usage.limit_tokens ? formatNumber(usage.limit_tokens) : "不限" }}
                </el-descriptions-item>
                <el-descriptions-item label="待核对调用">
                  {{ usage.unknown_calls }}
                </el-descriptions-item>
              </el-descriptions>
            </TechDetails>
          </div>
        </SectionCard>
      </el-col>
    </el-row>

    <SectionCard v-if="profiles.length > 0" title="可用模型服务清单">
      <el-table :data="profiles" size="small" border stripe>
        <el-table-column prop="name" label="名称" min-width="160" />
        <el-table-column label="用途" width="120">
          <template #default="{ row }">
            <StatusTag kind="modelType" :value="row.model_type" :dot="false" />
          </template>
        </el-table-column>
        <el-table-column label="服务来源" width="110">
          <template #default="{ row }">{{ getLabel("provider", row.provider) }}</template>
        </el-table-column>
        <el-table-column label="部署地域" width="110">
          <template #default="{ row }">
            <StatusTag kind="dataRegion" :value="row.data_region" :dot="false" />
          </template>
        </el-table-column>
        <el-table-column label="网络方式" width="110">
          <template #default="{ row }">
            {{ getLabel("endpointClass", row.endpoint_class) }}
          </template>
        </el-table-column>
        <el-table-column label="允许数据密级" width="170">
          <template #default="{ row }">
            {{ getLabel("dataClass", row.max_allowed_data_class) }}
            <span v-if="row.tenant_allowed_data_class" class="sub-muted">
              （集团上限：{{ getLabel("dataClass", row.tenant_allowed_data_class) }}）
            </span>
          </template>
        </el-table-column>
        <el-table-column label="超额拦截" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="row.supports_hard_budget ? 'success' : 'info'">
              {{ row.supports_hard_budget ? "支持" : "不支持" }}
            </el-tag>
          </template>
        </el-table-column>
      </el-table>
    </SectionCard>

    <!-- 变更确认弹窗 -->
    <el-dialog v-model="confirmDialogOpen" title="确认 AI 安全配置变更" width="520px">
      <el-alert
        type="warning"
        :closable="false"
        show-icon
        class="mb-4"
        title="保存前请确认所选服务的数据处理地域与安全等级符合公司要求："
      />
      <el-descriptions :column="1" border size="small">
        <el-descriptions-item label="对话模型">
          {{ selectedSummary(draft.chat_profile_id) }}
        </el-descriptions-item>
        <el-descriptions-item label="检索模型">
          {{ selectedSummary(draft.embedding_profile_id) }}
        </el-descriptions-item>
        <el-descriptions-item label="精排模型">
          {{ draft.reranker_profile_id ? selectedSummary(draft.reranker_profile_id) : "不启用" }}
        </el-descriptions-item>
        <el-descriptions-item label="最高允许外发密级">
          {{ getLabel("dataClass", draft.max_data_class) }}
        </el-descriptions-item>
        <el-descriptions-item label="超额控制">
          {{ draft.hard_budget_enabled ? "超额自动拦截" : "仅统计不拦截" }}
        </el-descriptions-item>
      </el-descriptions>
      <template #footer>
        <el-button @click="confirmDialogOpen = false">返回修改</el-button>
        <el-button type="primary" :loading="saving" @click="confirmSaveSettings">
          确认保存
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, onMounted, reactive, ref, watch } from "vue";
import {
  getProjectAiSettings,
  getTenantUsageSummary,
  listProjectModelProfiles,
  updateProjectAiSettings,
} from "@/api/models";
import {
  ApiRequestError,
  type ModelProfileSummary,
  type ProjectAiSettingsDetail,
  type TenantUsageSummary,
  type UpdateProjectAiSettingsRequest,
} from "@/api/types";
import ModuleHubBar from "@/components/ModuleHubBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import SectionCard from "@/components/SectionCard.vue";
import StatusTag from "@/components/StatusTag.vue";
import TechDetails from "@/components/TechDetails.vue";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import { formatNumber, microToYuan } from "@/utils/format";
import { getLabel } from "@/utils/labels";
import {
  PERM_PROJECT_KB_MANAGE,
  PERM_PROJECT_KB_READ,
  PERM_TENANT_AUDIT_READ,
} from "@/utils/permissions";

const scopeStore = useScopeStore();

const loadingAi = ref(false);
const loadingUsage = ref(false);
const saving = ref(false);
const confirmDialogOpen = ref(false);

const settings = ref<ProjectAiSettingsDetail | null>(null);
const profiles = ref<ModelProfileSummary[]>([]);
const usage = ref<TenantUsageSummary | null>(null);

const draft = reactive<UpdateProjectAiSettingsRequest>({
  chat_profile_id: "",
  embedding_profile_id: "",
  reranker_profile_id: null,
  max_data_class: "confidential",
  hard_budget_enabled: true,
});

const canEdit = computed(() => scopeStore.can(PERM_PROJECT_KB_MANAGE));
const chatProfiles = computed(() => profiles.value.filter((p) => p.model_type === "chat"));
const embeddingProfiles = computed(() =>
  profiles.value.filter((p) => p.model_type === "embedding"),
);
const rerankerProfiles = computed(() => profiles.value.filter((p) => p.model_type === "reranker"));

const usagePercent = computed(() => {
  if (!usage.value || !usage.value.limit_tokens || usage.value.limit_tokens <= 0) {
    return null;
  }
  return Math.min(100, Math.round((usage.value.spent_tokens / usage.value.limit_tokens) * 100));
});

function formatProfileOption(p: ModelProfileSummary): string {
  return `${p.name}（${getLabel("dataRegion", p.data_region)} · ${getLabel("endpointClass", p.endpoint_class)}）`;
}

function selectedSummary(profileId: string): string {
  const p = profiles.value.find((item) => item.id === profileId);
  if (!p) return "已选模型";
  return `${p.name} · ${getLabel("dataRegion", p.data_region)} · ${getLabel("endpointClass", p.endpoint_class)} · 上限${getLabel("dataClass", p.max_allowed_data_class)}`;
}

function syncDraftFromSettings(s: ProjectAiSettingsDetail): void {
  draft.chat_profile_id = s.chat_profile_id;
  draft.embedding_profile_id = s.embedding_profile_id;
  draft.reranker_profile_id = s.reranker_profile_id ?? null;
  draft.max_data_class = s.max_data_class;
  draft.hard_budget_enabled = s.hard_budget_enabled;
}

async function loadAll(): Promise<void> {
  settings.value = null;
  profiles.value = [];
  usage.value = null;
  const tid = scopeStore.tenantId;
  const pid = scopeStore.projectId;
  if (!tid) return;

  if (scopeStore.can(PERM_TENANT_AUDIT_READ)) {
    loadingUsage.value = true;
    void getTenantUsageSummary(tid)
      .then((res) => {
        usage.value = res;
      })
      .catch(() => {
        usage.value = null;
      })
      .finally(() => {
        loadingUsage.value = false;
      });
  }

  if (pid && scopeStore.can(PERM_PROJECT_KB_READ)) {
    loadingAi.value = true;
    try {
      const [s, p] = await Promise.all([
        getProjectAiSettings(tid, pid),
        listProjectModelProfiles(tid, pid),
      ]);
      settings.value = s;
      profiles.value = p;
      syncDraftFromSettings(s);
    } catch (err) {
      if (!(err instanceof ApiRequestError && (err.isAborted || err.isStaleScope))) {
        ElMessage.error(formatApiErrorMessage(err, "加载 AI 配置失败"));
      }
    } finally {
      loadingAi.value = false;
    }
  }
}

function openRegionConfirmDialog(): void {
  confirmDialogOpen.value = true;
}

async function confirmSaveSettings(): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.projectId || !settings.value) {
    return;
  }
  saving.value = true;
  try {
    const updated = await updateProjectAiSettings(
      scopeStore.tenantId,
      scopeStore.projectId,
      settings.value.revision,
      {
        ...draft,
        reranker_profile_id: draft.reranker_profile_id || null,
      },
    );
    settings.value = updated;
    syncDraftFromSettings(updated);
    confirmDialogOpen.value = false;
    ElMessage.success("AI 配置已保存");
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "保存配置失败"));
    if (err instanceof ApiRequestError && (err.status === 409 || err.status === 412)) {
      await loadAll();
    }
  } finally {
    saving.value = false;
  }
}

watch(
  () => [scopeStore.tenantId, scopeStore.projectId],
  () => {
    void loadAll();
  },
);

onMounted(() => {
  void loadAll();
});
</script>

<style scoped>
.field-tip {
  font-size: 12px;
  color: var(--am-text-subtle);
  margin-top: 4px;
}

.usage-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.usage-kpis {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.usage-kpi {
  padding: 12px 14px;
  border-radius: 8px;
  background: var(--am-surface-muted);
  border: 1px solid var(--am-border);
}

.usage-kpi-label {
  font-size: 12px;
  color: var(--am-text-muted);
}

.usage-kpi-val {
  margin-top: 4px;
  font-size: 20px;
  font-weight: 700;
  color: var(--am-text-strong);
}

.usage-progress-box {
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--am-surface-muted);
  border: 1px solid var(--am-border);
}

.usage-progress-head {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--am-text-muted);
  margin-bottom: 6px;
}

.sub-muted {
  font-size: 12px;
  color: var(--am-text-subtle);
}
</style>
