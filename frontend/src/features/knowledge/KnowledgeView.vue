<template>
  <div class="knowledge-page">
    <ModuleHubBar hub="knowledge" />
    <PageHeader
      title="知识库管理"
      description="维护业务制度与车型资料；新版本处理完成前，当前生效版本将继续参与智能问答。"
    >
      <template #actions>
        <el-select
          :model-value="knowledgeStore.selectedKbId ?? undefined"
          placeholder="选择知识库"
          style="width: 230px"
          data-testid="kb-selector"
          @change="handleKbSelect"
        >
          <el-option
            v-for="kb in knowledgeStore.knowledgeBases"
            :key="kb.id"
            :label="kb.name"
            :value="kb.id"
          />
        </el-select>

        <el-button
          v-if="scopeStore.can(PERM_PROJECT_DOC_UPLOAD) && knowledgeStore.selectedKbId"
          type="primary"
          data-testid="upload-doc-btn"
          @click="openCreateUpload"
        >
          上传文档
        </el-button>

        <el-dropdown
          v-if="scopeStore.can(PERM_PROJECT_KB_MANAGE)"
          @command="handleMoreCommand"
        >
          <el-button plain>更多操作 ▾</el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="createKb" data-testid="create-kb-btn">
                新建知识库
              </el-dropdown-item>
              <el-dropdown-item
                v-if="knowledgeStore.selectedKbId"
                command="rebuild"
                data-testid="rebuild-index-btn"
              >
                重新构建检索
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </template>
    </PageHeader>

    <el-tabs v-model="activeTab" class="kb-tabs">
      <el-tab-pane label="文档列表" name="docs">
        <el-card shadow="never" class="mb-4">
          <div class="filter-bar">
            <el-input
              v-model="filterCategory"
              placeholder="按业务分类筛选"
              clearable
              style="width: 200px"
              data-testid="filter-category"
              @keyup.enter="applyFilters"
            />
            <el-input
              v-model="filterTag"
              placeholder="按标签筛选"
              clearable
              style="width: 170px"
              data-testid="filter-tag"
              @keyup.enter="applyFilters"
            />
            <el-select
              v-model="filterStatus"
              placeholder="全部状态"
              clearable
              style="width: 140px"
              data-testid="filter-status"
            >
              <el-option label="生效中" value="active" />
              <el-option label="处理中" value="pending" />
              <el-option label="已撤下" value="withdrawn" />
            </el-select>
            <el-button type="primary" plain data-testid="apply-filters-btn" @click="applyFilters">
              查询
            </el-button>
            <el-button @click="refreshDocs">刷新</el-button>
          </div>
        </el-card>

        <el-card shadow="never" v-loading="knowledgeStore.loadingKbs || knowledgeStore.loadingDocs">
          <el-empty
            v-if="!knowledgeStore.selectedKbId"
            description="当前业务线暂无知识库，请点击右上角「更多操作 → 新建知识库」"
          />

          <el-table
            v-else
            :data="knowledgeStore.documents"
            row-key="id"
            border
            stripe
            data-testid="documents-table"
          >
            <el-table-column label="文档" min-width="220">
              <template #default="{ row }">
                <div class="doc-title-cell">
                  <div class="doc-title-row">
                    <strong>{{ row.title }}</strong>
                    <StatusTag
                      kind="document"
                      :value="row.status"
                      data-testid="doc-status-tag"
                    />
                  </div>
                  <div v-if="primarySnapshot(row)" class="doc-meta-sub">
                    <span>分类：{{ primarySnapshot(row)?.category || "未分类" }}</span>
                    <span v-if="primarySnapshot(row)?.tags?.length">
                      · 标签：{{ primarySnapshot(row)?.tags.join("、") }}
                    </span>
                  </div>
                </div>
              </template>
            </el-table-column>

            <el-table-column label="当前生效版本" min-width="195">
              <template #default="{ row }">
                <div
                  v-if="row.published_version"
                  class="version-box"
                  data-testid="published-version-cell"
                >
                  <div class="ver-line">
                    <el-tag type="success" size="small">v{{ row.published_version.version_no }}</el-tag>
                    <span class="ver-name">{{ row.published_version.display_name }}</span>
                  </div>
                  <div class="ver-sub">{{ row.published_version.filename }}</div>
                  <div class="ver-sub">
                    发布于 {{ formatRelativeTime(row.published_version.published_at) }}
                  </div>
                </div>
                <el-tag v-else size="small" type="info" data-testid="published-version-cell">
                  暂无生效版本
                </el-tag>
              </template>
            </el-table-column>

            <el-table-column label="最新上传状态" min-width="235">
              <template #default="{ row }">
                <div v-if="row.desired_version" class="version-box" data-testid="desired-status-cell">
                  <div class="ver-line">
                    <el-tag size="small" effect="plain">
                      v{{ row.desired_version.version_no }}
                    </el-tag>
                    <StatusTag
                      v-if="row.latest_job"
                      kind="job"
                      :value="row.latest_job.status"
                      data-testid="latest-job-status"
                    />
                    <span class="ver-sub">{{ row.desired_version.filename }}</span>
                  </div>

                  <div
                    v-if="
                      row.latest_job &&
                      (row.latest_job.status === 'failed' || row.latest_job.status === 'dead_letter')
                    "
                    class="job-error-box"
                    data-testid="job-error-guidance"
                  >
                    {{ formatJobErrorMessage(row.latest_job.error_code, row.latest_job.error_message) }}
                  </div>
                </div>
                <span v-else class="ver-sub">-</span>
              </template>
            </el-table-column>

            <el-table-column label="操作" width="235" fixed="right">
              <template #default="{ row }">
                <div class="action-btns">
                  <el-button
                    size="small"
                    link
                    type="primary"
                    data-testid="view-versions-btn"
                    @click="openVersionsDrawer(row)"
                  >
                    版本记录
                  </el-button>

                  <el-button
                    v-if="scopeStore.can(PERM_PROJECT_DOC_UPLOAD) && row.status !== 'withdrawn'"
                    size="small"
                    link
                    type="primary"
                    data-testid="upload-new-version-btn"
                    @click="openVersionUpload(row)"
                  >
                    上传新版本
                  </el-button>

                  <el-button
                    v-if="
                      scopeStore.can(PERM_PROJECT_DOC_UPLOAD) &&
                      row.status !== 'withdrawn' &&
                      row.latest_job &&
                      (row.latest_job.status === 'failed' || row.latest_job.status === 'dead_letter')
                    "
                    size="small"
                    link
                    type="warning"
                    data-testid="retry-job-btn"
                    @click="handleRetryJob(row.latest_job.id)"
                  >
                    重新处理
                  </el-button>

                  <el-button
                    v-if="scopeStore.can(PERM_PROJECT_DOC_DELETE) && row.status !== 'withdrawn'"
                    size="small"
                    link
                    type="danger"
                    data-testid="withdraw-doc-btn"
                    @click="openWithdrawConfirm(row)"
                  >
                    撤下
                  </el-button>
                </div>
              </template>
            </el-table-column>
          </el-table>

          <TechDetails v-if="activeKb" title="查看知识库技术标识（仅管理员可见）">
            <div>知识库编号：{{ activeKb.id }}</div>
            <div>当前检索版本：{{ activeKb.active_generation_id ?? "-" }}</div>
          </TechDetails>
        </el-card>
      </el-tab-pane>

      <!-- Tab 2: 扫描件待校对 -->
      <el-tab-pane name="ocr">
        <template #label>
          <span>扫描件待校对 ({{ pendingOcrCount }})</span>
        </template>

        <SectionCard
          title="扫描件文字校对"
          subtitle="系统未能自动确认文字的扫描件会先进入此处，人工核对后即可参与问答"
          data-testid="ocr-review-panel"
        >
          <template #extra>
            <el-button
              v-if="isPilotEnv && scopeStore.can(PERM_PROJECT_DOC_UPLOAD)"
              size="small"
              plain
              :loading="simulatingOcr"
              data-testid="simulate-ocr-btn"
              @click="handleSimulateOcr"
            >
              生成示例待校对件
            </el-button>
            <el-button size="small" plain :loading="loadingOcr" @click="loadOcrReviews">
              刷新
            </el-button>
          </template>

          <el-table
            v-loading="loadingOcr"
            :data="ocrReviews"
            size="small"
            empty-text="暂无待校对扫描件"
          >
            <el-table-column prop="document_title" label="文档名称" min-width="200" />
            <el-table-column label="识别准确度" width="130">
              <template #default="{ row }">
                <el-tag size="small" :type="row.confidence >= 0.85 ? 'success' : 'warning'">
                  {{ (row.confidence * 100).toFixed(1) }}%
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="校对状态" width="120">
              <template #default="{ row }">
                <StatusTag kind="ocr" :value="row.status" />
              </template>
            </el-table-column>
            <el-table-column label="识别内容摘要" min-width="240">
              <template #default="{ row }">
                <span class="ver-sub">{{ (row.reviewed_text ?? row.extracted_text).slice(0, 90) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="140" fixed="right">
              <template #default="{ row }">
                <el-button
                  size="small"
                  link
                  type="primary"
                  data-testid="open-ocr-review-btn"
                  @click="openOcrReviewDialog(row)"
                >
                  {{ row.status === "pending_review" ? "校对并发布" : "查看详情" }}
                </el-button>
              </template>
            </el-table-column>
          </el-table>
        </SectionCard>
      </el-tab-pane>
    </el-tabs>

    <!-- 上传抽屉 -->
    <UploadDocumentDrawer
      v-model:visible="uploadDrawerVisible"
      :mode="uploadMode"
      :kb-id="knowledgeStore.selectedKbId"
      :target-document="uploadTargetDoc"
      @uploaded="handleUploadSuccess"
      @conflict="refreshDocs"
    />

    <!-- 版本记录抽屉 -->
    <el-drawer
      v-model="versionsDrawerVisible"
      :title="`版本记录 · ${versionsDoc?.title ?? ''}`"
      size="620px"
    >
      <el-table
        v-loading="knowledgeStore.loadingVersions"
        :data="knowledgeStore.activeVersions"
        size="small"
        border
      >
        <el-table-column label="版本" width="80">
          <template #default="{ row }">v{{ row.version_no }}</template>
        </el-table-column>
        <el-table-column prop="display_name" label="展示名称" min-width="150" />
        <el-table-column label="状态" width="120">
          <template #default="{ row }">
            <StatusTag kind="version" :value="row.status" />
          </template>
        </el-table-column>
        <el-table-column label="发布 / 更新时间" min-width="160">
          <template #default="{ row }">
            {{ formatDateTime(row.published_at ?? row.created_at) }}
          </template>
        </el-table-column>
      </el-table>
    </el-drawer>

    <!-- 撤下文档二次确认 -->
    <el-dialog
      v-model="withdrawDialogOpen"
      title="撤下文档确认"
      width="460px"
      data-testid="withdraw-confirm-dialog"
    >
      <el-alert
        type="error"
        :closable="false"
        show-icon
        class="mb-4"
        title="请确认以下业务影响"
      >
        <template #default>
          撤下文档 <strong>{{ withdrawTargetDoc?.title }}</strong> 后：
          <ul class="confirm-list">
            <li>该文档将立即从智能问答范围中移除；</li>
            <li>曾引用该文档的历史回答将同步隐藏；</li>
            <li>历史文件也将按安全规定永久删除。</li>
          </ul>
        </template>
      </el-alert>
      <el-checkbox v-model="withdrawStepConfirmed" data-testid="withdraw-step-checkbox">
        我已确认业务影响，立即撤下该文档
      </el-checkbox>
      <template #footer>
        <el-button @click="withdrawDialogOpen = false">取消</el-button>
        <el-button
          type="danger"
          :disabled="!withdrawStepConfirmed"
          :loading="withdrawing"
          data-testid="withdraw-confirm-submit"
          @click="confirmWithdraw"
        >
          确认撤下
        </el-button>
      </template>
    </el-dialog>

    <!-- 新建知识库 -->
    <el-dialog v-model="createKbDialogOpen" title="新建知识库" width="440px">
      <el-form label-position="top" @submit.prevent="submitCreateKb">
        <el-form-item label="知识库名称" required>
          <el-input v-model="newKbName" placeholder="例如：华东拍卖与质保制度库" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="newKbDesc" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createKbDialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="creatingKb" @click="submitCreateKb">创建</el-button>
      </template>
    </el-dialog>

    <!-- 重新构建检索 -->
    <el-dialog v-model="rebuildDialogOpen" title="重新构建知识库检索" width="480px">
      <p class="rebuild-desc">
        更换检索模型后需要重新构建检索。构建期间不影响员工正常提问。
      </p>
      <el-form label-position="top">
        <el-form-item label="检索模型（可选，留空沿用当前配置）">
          <el-select
            v-model="rebuildSpaceId"
            clearable
            :loading="loadingEmbedProfiles"
            placeholder="留空则沿用当前模型重新构建"
            style="width: 100%"
            data-testid="rebuild-space-select"
          >
            <el-option
              v-for="prof in embeddingProfiles"
              :key="prof.id"
              :label="`${prof.name}（${getLabel('dataRegion', prof.data_region)}）`"
              :value="prof.embedding_space_id!"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <div v-if="activeRebuild" class="rebuild-status-box">
        <div class="rebuild-status-head">
          <span>构建进度</span>
          <StatusTag kind="job" :value="activeRebuild.status" />
        </div>
        <el-progress
          :percentage="rebuildPercent"
          :stroke-width="8"
          class="mt-2"
        />
        <div class="ver-sub mt-2">
          已完成 {{ activeRebuild.built_docs }} / {{ activeRebuild.total_docs }} 份文档
        </div>
      </div>
      <template #footer>
        <el-button @click="rebuildDialogOpen = false">关闭</el-button>
        <el-button type="primary" :loading="startingRebuild" @click="triggerRebuild">
          开始重建
        </el-button>
      </template>
    </el-dialog>

    <!-- 扫描件校对弹窗 -->
    <el-dialog v-model="ocrDialogVisible" title="扫描件文字校对" width="640px">
      <template v-if="activeOcrReview">
        <div class="mb-4">
          <el-tag size="small" type="warning">
            识别准确度 {{ (activeOcrReview.confidence * 100).toFixed(1) }}%
          </el-tag>
          <span class="ver-sub ml-2">文档：{{ activeOcrReview.document_title }}</span>
        </div>
        <el-form label-position="top">
          <el-form-item label="识别文本内容（校对修正后将自动发布生效）">
            <el-input
              v-model="ocrEditedText"
              type="textarea"
              :rows="8"
              :readonly="activeOcrReview.status !== 'pending_review'"
              data-testid="ocr-edited-textarea"
            />
            <small v-if="activeOcrReview.status === 'pending_review'">
              查定报告请按原件分行填写 VIN、表显里程（km）、车况评级（A–D）和电池健康度（SOH %），缺项可省略。
            </small>
          </el-form-item>
          <el-form-item label="校对备注（可选）">
            <el-input
              v-model="ocrReviewNote"
              :readonly="activeOcrReview.status !== 'pending_review'"
              placeholder="例如：已核对原件车架号与电池健康度"
            />
          </el-form-item>
        </el-form>
        <section v-if="activeOcrReview.status === 'published' && scopeStore.can(PERM_PROJECT_INSPECTION_APPLY)">
          <el-button :loading="checkingInspection" @click="checkInspection(false)">比对车辆档案</el-button>
          <template v-if="inspection">
            <p>{{ inspection.vehicle }} · {{ inspection.vin }}</p>
            <el-descriptions :column="1" border>
              <el-descriptions-item v-for="field in inspectionFields" :key="field.key" :label="field.label">
                {{ inspection.current[field.key] ?? '—' }}
                <strong v-if="field.changed"> → {{ inspection.proposed[field.key] }}</strong>
              </el-descriptions-item>
            </el-descriptions>
            <p v-if="inspection.applied">本报告已入档。箭头左侧为当前档案，右侧为报告值。</p>
            <p v-else-if="activeOcrReview.engine === 'mock_paddle_ocr_v1'">示例识别预览，仅供核对参考。</p>
            <p v-else-if="!inspectionFields.some(field => field.changed)">与当前档案一致。</p>
            <el-button v-else class="mt-4" type="primary" :loading="checkingInspection" @click="checkInspection(true)">
              已核对原件，确认更新车辆档案
            </el-button>
          </template>
        </section>
      </template>
      <template #footer>
        <el-button @click="ocrDialogVisible = false">关闭</el-button>
        <template
          v-if="
            activeOcrReview?.status === 'pending_review' &&
            scopeStore.can(PERM_PROJECT_DOC_UPLOAD)
          "
        >
          <el-button
            type="danger"
            plain
            :loading="decidingOcr"
            @click="submitOcrDecision('reject')"
          >
            驳回
          </el-button>
          <el-button
            type="primary"
            :loading="decidingOcr"
            data-testid="ocr-approve-publish-btn"
            @click="submitOcrDecision('approve')"
          >
            确认并发布
          </el-button>
        </template>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import {
  createIndexRebuild,
  decideOcrReview,
  getIndexRebuild,
  listOcrReviews,
  reviewInspection,
  simulateOcrReview,
} from "@/api/knowledge";
import { listProjectModelProfiles } from "@/api/models";
import type {
  DocumentDetail,
  DocumentVersionSummary,
  IndexRebuildDetail,
  ModelProfileSummary,
  OcrReviewItem,
  InspectionPreview,
} from "@/api/types";
import ModuleHubBar from "@/components/ModuleHubBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import SectionCard from "@/components/SectionCard.vue";
import StatusTag from "@/components/StatusTag.vue";
import TechDetails from "@/components/TechDetails.vue";
import UploadDocumentDrawer from "@/features/knowledge/UploadDocumentDrawer.vue";
import { useKnowledgeStore } from "@/stores/knowledge";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage, formatJobErrorMessage } from "@/utils/errors";
import { formatDateTime, formatRelativeTime } from "@/utils/format";
import { getLabel } from "@/utils/labels";
import {
  PERM_PROJECT_DOC_DELETE,
  PERM_PROJECT_DOC_UPLOAD,
  PERM_PROJECT_INSPECTION_APPLY,
  PERM_PROJECT_KB_MANAGE,
} from "@/utils/permissions";

const isPilotEnv = import.meta.env.VITE_APP_ENV !== "production";

const scopeStore = useScopeStore();
const knowledgeStore = useKnowledgeStore();

const activeTab = ref<"docs" | "ocr">("docs");
const filterCategory = ref("");
const filterTag = ref("");
const filterStatus = ref("");

const uploadDrawerVisible = ref(false);
const uploadMode = ref<"create" | "version">("create");
const uploadTargetDoc = ref<DocumentDetail | null>(null);

const versionsDrawerVisible = ref(false);
const versionsDoc = ref<DocumentDetail | null>(null);

const withdrawDialogOpen = ref(false);
const withdrawTargetDoc = ref<DocumentDetail | null>(null);
const withdrawStepConfirmed = ref(false);
const withdrawing = ref(false);

const createKbDialogOpen = ref(false);
const newKbName = ref("");
const newKbDesc = ref("");
const creatingKb = ref(false);

const rebuildDialogOpen = ref(false);
const rebuildSpaceId = ref("");
const startingRebuild = ref(false);
const activeRebuild = ref<IndexRebuildDetail | null>(null);
const embeddingProfiles = ref<ModelProfileSummary[]>([]);
const loadingEmbedProfiles = ref(false);

const ocrReviews = ref<OcrReviewItem[]>([]);
const loadingOcr = ref(false);
const simulatingOcr = ref(false);
const ocrDialogVisible = ref(false);
const activeOcrReview = ref<OcrReviewItem | null>(null);
const ocrEditedText = ref("");
const ocrReviewNote = ref("");
const decidingOcr = ref(false);
const inspection = ref<InspectionPreview | null>(null);
const checkingInspection = ref(false);
const inspectionFields = computed(() => {
  const fields = [
    { key: "mileage_km", label: "表显里程（km）" },
    { key: "condition_grade", label: "车况评级" },
    { key: "battery_soh", label: "电池 SOH（%）" },
  ] as const;
  return fields.map(field => ({
    ...field,
    changed: field.key === "battery_soh"
      ? Number(inspection.value?.current.battery_soh ?? -1) !== Number(inspection.value?.proposed.battery_soh ?? -1)
      : inspection.value?.current[field.key] !== inspection.value?.proposed[field.key],
  }));
});

watch(() => [scopeStore.scopeEpoch, knowledgeStore.selectedKbId], () => {
  ocrDialogVisible.value = false;
  activeOcrReview.value = null;
  inspection.value = null;
});

async function checkInspection(confirm: boolean) {
  const review = activeOcrReview.value;
  if (!review || checkingInspection.value || review.project_id !== scopeStore.projectId ||
      review.kb_id !== knowledgeStore.selectedKbId || review.tenant_id !== scopeStore.tenantId) return;
  checkingInspection.value = true;
  try {
    const result = await reviewInspection(review, confirm ? inspection.value ?? undefined : undefined);
    if (activeOcrReview.value === review) inspection.value = result;
  } catch (error) {
    if (activeOcrReview.value === review) {
      inspection.value = null;
      ElMessage.error(formatApiErrorMessage(error, "查定报告比对失败，请刷新后重试。"));
    }
  } finally {
    checkingInspection.value = false;
  }
}

let pollTimer: ReturnType<typeof setInterval> | null = null;

const activeKb = computed(
  () => knowledgeStore.knowledgeBases.find((k) => k.id === knowledgeStore.selectedKbId) ?? null,
);

const pendingOcrCount = computed(
  () => ocrReviews.value.filter((item) => item.status === "pending_review").length,
);

const rebuildPercent = computed(() => {
  if (!activeRebuild.value || !activeRebuild.value.total_docs) return 0;
  return Math.min(
    100,
    Math.round((activeRebuild.value.built_docs / activeRebuild.value.total_docs) * 100),
  );
});

function primarySnapshot(doc: DocumentDetail): DocumentVersionSummary | null {
  return doc.published_version ?? doc.desired_version ?? null;
}

function handleMoreCommand(cmd: string): void {
  if (cmd === "createKb") {
    createKbDialogOpen.value = true;
  } else if (cmd === "rebuild") {
    void openRebuildDialog();
  }
}

function stopPolling(): void {
  if (pollTimer !== null) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

function ensurePollingIfActive(): void {
  if (!knowledgeStore.hasActiveJobs()) {
    stopPolling();
    return;
  }
  if (pollTimer !== null) {
    return;
  }
  pollTimer = setInterval(() => {
    void knowledgeStore
      .loadDocuments()
      .then(() => {
        if (!knowledgeStore.hasActiveJobs()) {
          stopPolling();
        }
      })
      .catch(() => {
        stopPolling();
      });
  }, 1500);
}

async function initView(): Promise<void> {
  stopPolling();
  if (!scopeStore.tenantId || !scopeStore.projectId) {
    return;
  }
  try {
    await knowledgeStore.loadKnowledgeBases();
    if (knowledgeStore.selectedKbId) {
      await Promise.all([knowledgeStore.loadDocuments(), loadOcrReviews()]);
      ensurePollingIfActive();
    }
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "加载知识库失败"));
  }
}

async function handleKbSelect(kbId: string): Promise<void> {
  stopPolling();
  knowledgeStore.selectKnowledgeBase(kbId);
  try {
    await Promise.all([knowledgeStore.loadDocuments(), loadOcrReviews()]);
    ensurePollingIfActive();
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "加载文档列表失败"));
  }
}

async function loadOcrReviews(): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.projectId || !knowledgeStore.selectedKbId) {
    ocrReviews.value = [];
    return;
  }
  loadingOcr.value = true;
  try {
    const page = await listOcrReviews(
      scopeStore.tenantId,
      scopeStore.projectId,
      knowledgeStore.selectedKbId,
    );
    ocrReviews.value = page.items;
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "加载待校对列表失败"));
  } finally {
    loadingOcr.value = false;
  }
}

async function handleSimulateOcr(): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.projectId || !knowledgeStore.selectedKbId) {
    return;
  }
  simulatingOcr.value = true;
  try {
    await simulateOcrReview(
      scopeStore.tenantId,
      scopeStore.projectId,
      knowledgeStore.selectedKbId,
      {},
    );
    await Promise.all([knowledgeStore.loadDocuments(), loadOcrReviews()]);
    ensurePollingIfActive();
    ElMessage.success("已生成示例扫描件，请在列表中校对确认");
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "生成示例失败"));
  } finally {
    simulatingOcr.value = false;
  }
}

function openOcrReviewDialog(item: OcrReviewItem): void {
  activeOcrReview.value = item;
  ocrEditedText.value = item.reviewed_text ?? item.extracted_text;
  inspection.value = null;
  ocrReviewNote.value = item.review_note ?? "";
  ocrDialogVisible.value = true;
}

async function submitOcrDecision(decision: "approve" | "reject"): Promise<void> {
  if (
    !scopeStore.tenantId ||
    !scopeStore.projectId ||
    !knowledgeStore.selectedKbId ||
    !activeOcrReview.value
  ) {
    return;
  }
  decidingOcr.value = true;
  try {
    await decideOcrReview(
      scopeStore.tenantId,
      scopeStore.projectId,
      knowledgeStore.selectedKbId,
      activeOcrReview.value.id,
      {
        decision,
        reviewed_text: decision === "approve" ? ocrEditedText.value : undefined,
        review_note: ocrReviewNote.value.trim() || undefined,
      },
    );
    ocrDialogVisible.value = false;
    await Promise.all([knowledgeStore.loadDocuments(), loadOcrReviews()]);
    ensurePollingIfActive();
    ElMessage.success(decision === "approve" ? "已确认校对并发布新版本" : "已驳回该校对记录");
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "提交校对结果失败"));
  } finally {
    decidingOcr.value = false;
  }
}

async function applyFilters(): Promise<void> {
  try {
    await knowledgeStore.loadDocuments({
      category: filterCategory.value.trim(),
      tag: filterTag.value.trim(),
      status: filterStatus.value,
    });
    ensurePollingIfActive();
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "筛选文档列表失败"));
  }
}

async function refreshDocs(): Promise<void> {
  try {
    await knowledgeStore.loadDocuments();
    ensurePollingIfActive();
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "刷新文档列表失败"));
  }
}

function openCreateUpload(): void {
  uploadMode.value = "create";
  uploadTargetDoc.value = null;
  uploadDrawerVisible.value = true;
}

function openVersionUpload(doc: DocumentDetail): void {
  uploadMode.value = "version";
  uploadTargetDoc.value = doc;
  uploadDrawerVisible.value = true;
}

async function handleUploadSuccess(): Promise<void> {
  await refreshDocs();
}

async function openVersionsDrawer(doc: DocumentDetail): Promise<void> {
  versionsDoc.value = doc;
  versionsDrawerVisible.value = true;
  try {
    await knowledgeStore.loadVersions(doc.id);
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "加载版本记录失败"));
  }
}

async function handleRetryJob(jobId: string): Promise<void> {
  try {
    await knowledgeStore.retryDocumentJob(jobId);
    ElMessage.success("已重新提交处理，请稍候");
    ensurePollingIfActive();
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "重新处理失败"));
  }
}

function openWithdrawConfirm(doc: DocumentDetail): void {
  withdrawTargetDoc.value = doc;
  withdrawStepConfirmed.value = false;
  withdrawDialogOpen.value = true;
}

async function confirmWithdraw(): Promise<void> {
  if (!withdrawTargetDoc.value || !withdrawStepConfirmed.value) {
    return;
  }
  withdrawing.value = true;
  try {
    await knowledgeStore.removeDocument(
      withdrawTargetDoc.value.id,
      withdrawTargetDoc.value.revision,
    );
    withdrawDialogOpen.value = false;
    ElMessage.success("文档已立即撤下，相关引用回答已隐藏");
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "撤下文档失败"));
  } finally {
    withdrawing.value = false;
  }
}

async function submitCreateKb(): Promise<void> {
  const name = newKbName.value.trim();
  if (!name) {
    ElMessage.warning("请输入知识库名称");
    return;
  }
  creatingKb.value = true;
  try {
    await knowledgeStore.addKnowledgeBase(name, newKbDesc.value.trim());
    createKbDialogOpen.value = false;
    newKbName.value = "";
    newKbDesc.value = "";
    await refreshDocs();
    ElMessage.success("知识库创建成功");
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "创建知识库失败"));
  } finally {
    creatingKb.value = false;
  }
}

async function openRebuildDialog(): Promise<void> {
  activeRebuild.value = null;
  rebuildSpaceId.value = "";
  rebuildDialogOpen.value = true;
  if (!scopeStore.tenantId || !scopeStore.projectId) {
    embeddingProfiles.value = [];
    return;
  }
  loadingEmbedProfiles.value = true;
  try {
    const allProfiles = await listProjectModelProfiles(scopeStore.tenantId, scopeStore.projectId);
    embeddingProfiles.value = allProfiles.filter(
      (p) => p.model_type === "embedding" && Boolean(p.embedding_space_id),
    );
  } catch (err) {
    embeddingProfiles.value = [];
    ElMessage.error(formatApiErrorMessage(err, "加载检索模型列表失败"));
  } finally {
    loadingEmbedProfiles.value = false;
  }
}

async function triggerRebuild(): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.projectId || !knowledgeStore.selectedKbId) {
    return;
  }
  startingRebuild.value = true;
  try {
    const detail = await createIndexRebuild(
      scopeStore.tenantId,
      scopeStore.projectId,
      knowledgeStore.selectedKbId,
      {
        action: "rebuild",
        embedding_space_id: (rebuildSpaceId.value ?? "").trim() || null,
      },
    );
    activeRebuild.value = detail;
    ElMessage.success("已开始重新构建检索");
    const latest = await getIndexRebuild(
      scopeStore.tenantId,
      scopeStore.projectId,
      knowledgeStore.selectedKbId,
      detail.id,
    );
    activeRebuild.value = latest;
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "重新构建检索失败"));
  } finally {
    startingRebuild.value = false;
  }
}

watch(
  () => [scopeStore.tenantId, scopeStore.projectId],
  () => {
    void initView();
  },
);

onMounted(() => {
  void initView();
});

onUnmounted(() => {
  stopPolling();
});
</script>

<style scoped>
.kb-tabs :deep(.el-tabs__header) {
  margin-bottom: 14px;
}

.filter-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.doc-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.doc-meta-sub {
  margin-top: 4px;
  font-size: 12px;
  color: var(--am-text-muted);
}

.version-box {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.ver-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.ver-name {
  font-weight: 500;
  font-size: 13px;
}

.ver-sub {
  font-size: 12px;
  color: var(--am-text-muted);
}

.job-error-box {
  margin-top: 4px;
  padding: 6px 8px;
  border-radius: 6px;
  background: #fef2f2;
  border: 1px solid #fecaca;
  color: #991b1b;
  font-size: 12px;
  line-height: 1.45;
}

.action-btns {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.confirm-list {
  margin: 6px 0 0;
  padding-left: 18px;
}

.rebuild-desc {
  margin: 0 0 14px;
  font-size: 13px;
  color: var(--am-text-muted);
}

.rebuild-status-box {
  padding: 12px;
  border-radius: 8px;
  background: var(--am-surface-muted);
  border: 1px solid var(--am-border);
}

.rebuild-status-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  font-weight: 600;
}
</style>
