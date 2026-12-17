<template>
  <div class="workspace-page">
    <!-- 欢迎条 + 一站式快查 -->
    <section class="welcome-banner">
      <div class="welcome-top">
        <div class="welcome-main">
          <div class="welcome-eyebrow">
            <span class="eyebrow-dot" />
            <span>{{ scopeStore.currentProject?.name ?? "当前暂未分配业务线" }}</span>
          </div>
          <h2 class="welcome-title">{{ greeting }}，{{ displayName }}</h2>
          <p class="welcome-sub">
            <span v-if="unreadInboxCount > 0" class="status-chip status-chip--warn">
              未读提醒 <strong>{{ unreadInboxCount }}</strong> 项
            </span>
            <span v-if="canQuery && pendingApprovals.length > 0" class="status-chip status-chip--blue">
              待处理审批 <strong>{{ pendingApprovals.length }}</strong> 项
            </span>
            <span v-if="overview && overview.total_deals > 0" class="status-chip status-chip--green">
              累计成交率 <strong>{{ formatPercent(overview.deal_completion_rate) }}</strong>
            </span>
            <span
              v-if="unreadInboxCount === 0 && (!canQuery || pendingApprovals.length === 0) && (!overview || overview.total_deals === 0)"
              class="welcome-sub-plain"
            >
              欢迎回到 AutoMind 汽车业务工作台，可直接发起跨模块规划或业务查询
            </span>
          </p>
        </div>

        <div class="welcome-actions">
          <el-button
            v-if="scopeStore.projectId && scopeStore.can(PERM_PROJECT_META_READ)"
            @click="router.push('/inbox')"
          >
            <AmIcon name="inbox" :size="14" class="btn-icon" />
            待办中心{{ unreadInboxCount > 0 ? ` (${unreadInboxCount})` : "" }}
          </el-button>
          <el-button
            v-if="scopeStore.can(PERM_PROJECT_DISPOSITION_READ)"
            @click="router.push('/vehicle-disposition')"
          >
            <AmIcon name="car" :size="14" class="btn-icon" />
            待处置车辆
          </el-button>
          <el-button v-if="canKbRead" @click="router.push('/knowledge')">
            <AmIcon name="book-open" :size="14" class="btn-icon" />
            {{ canUploadDoc ? "上传业务资料" : "查看资料" }}
          </el-button>
          <el-button v-if="canQuery" type="primary" @click="router.push('/assistant')">
            <AmIcon name="sparkles" :size="14" class="btn-icon" />
            跨模块 AI 助手
          </el-button>
          <el-button v-if="canQuery" @click="router.push('/qa')">
            <AmIcon name="message" :size="14" class="btn-icon" />
            问制度知识
          </el-button>
        </div>
      </div>

      <!-- 一站式 VIN 识别与快问栏 -->
      <div v-if="canQuery || scopeStore.can(PERM_PROJECT_DISPOSITION_READ)" class="hero-quickbar">
        <form class="hero-quickbar-form" @submit.prevent="submitHeroLookup">
          <AmIcon name="search" :size="16" class="hero-quickbar-icon" />
          <input
            v-model="heroQuery"
            type="text"
            class="hero-quickbar-input"
            placeholder="输入 17 位 VIN 车架号直达车辆档案，或输入问题快速咨询制度与助手..."
          />
          <div v-if="detectedHeroVin" class="hero-vin-actions">
            <span class="hero-vin-badge">VIN: {{ detectedHeroVin }}</span>
            <button
              v-if="scopeStore.can(PERM_PROJECT_DISPOSITION_READ)"
              type="button"
              class="hero-vin-btn"
              @click="router.push({ path: '/vehicle-disposition', query: { vin: detectedHeroVin } })"
            >
              库存处置
            </button>
            <button
              v-if="scopeStore.can(PERM_PROJECT_AGENT_WORK_ORDER_CREATE)"
              type="button"
              class="hero-vin-btn"
              @click="router.push({ path: '/after-sales', query: { vin: detectedHeroVin } })"
            >
              售后接待
            </button>
            <button
              v-if="scopeStore.can(PERM_PROJECT_DELIVERY)"
              type="button"
              class="hero-vin-btn"
              @click="router.push({ path: '/delivery', query: { q: detectedHeroVin } })"
            >
              交割台账
            </button>
          </div>
          <div v-else class="hero-quickbar-btns">
            <el-button
              v-if="canQuery"
              size="small"
              plain
              :disabled="!heroQuery.trim()"
              @click="goAssistantWithHeroQuery"
            >
              跨模块规划
            </el-button>
            <el-button
              v-if="canQuery"
              size="small"
              type="primary"
              native-type="submit"
              :disabled="!heroQuery.trim()"
            >
              快速提问
            </el-button>
          </div>
        </form>
      </div>
    </section>

    <!-- 常用业务直达 -->
    <section v-if="quickEntries.length > 0" class="quick-entries-wrap">
      <div class="quick-entries-head">常用业务直达</div>
      <div class="quick-entries-grid">
        <button
          v-for="entry in quickEntries"
          :key="entry.path"
          type="button"
          class="quick-entry-card"
          @click="router.push(entry.path)"
        >
          <div class="quick-entry-top">
            <span class="entry-icon-badge" :class="`entry-tone--${entry.tone}`">
              <AmIcon :name="entry.icon" :size="17" />
            </span>
            <AmIcon name="arrow-up-right" :size="14" class="entry-arrow" />
          </div>
          <span class="quick-entry-title">{{ entry.title }}</span>
          <span class="quick-entry-desc">{{ entry.desc }}</span>
        </button>
      </div>
    </section>

    <!-- 经营指标卡 -->
    <section v-if="canQuery" class="kpi-grid" v-loading="loadingOverview">
      <div class="kpi-card" @click="router.push(dashboardTarget)">
        <div class="kpi-head">
          <span class="kpi-label">拍卖场次</span>
          <span class="kpi-icon kpi-icon--blue">
            <AmIcon name="gavel" :size="15" />
          </span>
        </div>
        <div class="kpi-value-row">
          <span class="kpi-value">{{ overview ? formatNumber(overview.total_deals) : "-" }}</span>
          <span class="kpi-unit">台</span>
        </div>
        <div class="kpi-foot">
          <span>
            已成交 {{ overview ? formatNumber(overview.completed_deals) : "-" }} 台
            <span v-if="overview?.avg_final_price_yuan">
              · 均价 {{ formatYuan(overview.avg_final_price_yuan) }}
            </span>
          </span>
          <AmIcon name="arrow-up-right" :size="13" class="kpi-drill" />
        </div>
      </div>

      <div class="kpi-card" @click="router.push(dashboardTarget)">
        <div class="kpi-head">
          <span class="kpi-label">拍卖成交率</span>
          <span class="kpi-icon kpi-icon--green">
            <AmIcon name="trending-up" :size="15" />
          </span>
        </div>
        <div class="kpi-value-row">
          <span class="kpi-value">{{ overview ? overview.deal_completion_rate.toFixed(1) : "-" }}</span>
          <span class="kpi-unit">%</span>
        </div>
        <div class="kpi-foot kpi-foot--success">
          <span>平均交割 {{ overview?.avg_delivery_days ?? "-" }} 天</span>
          <AmIcon name="arrow-up-right" :size="13" class="kpi-drill" />
        </div>
      </div>

      <div
        class="kpi-card"
        :class="{ 'kpi-card--warn': pendingApprovals.length > 0 }"
        @click="router.push('/agent')"
      >
        <div class="kpi-head">
          <span class="kpi-label">{{ canApprove ? "待我审批" : "在途审批" }}</span>
          <span class="kpi-icon" :class="pendingApprovals.length > 0 ? 'kpi-icon--amber' : 'kpi-icon--slate'">
            <AmIcon name="clipboard-check" :size="15" />
          </span>
        </div>
        <div class="kpi-value-row">
          <span class="kpi-value" :class="{ 'kpi-value--warn': pendingApprovals.length > 0 }">
            {{ formatNumber(pendingApprovals.length) }}
          </span>
          <span class="kpi-unit">单</span>
        </div>
        <div class="kpi-foot">
          <span>在办售后工单 {{ formatNumber(openWorkOrdersCount) }} 单</span>
          <AmIcon name="arrow-up-right" :size="13" class="kpi-drill" />
        </div>
      </div>

      <div class="kpi-card" @click="router.push(stockTarget)">
        <div class="kpi-head">
          <span class="kpi-label">在库 / 在拍车辆</span>
          <span class="kpi-icon kpi-icon--indigo">
            <AmIcon name="car" :size="15" />
          </span>
        </div>
        <div class="kpi-value-row">
          <span class="kpi-value">{{ overview ? formatNumber(overview.in_stock_vehicles) : "-" }}</span>
          <span class="kpi-unit">台</span>
        </div>
        <div class="kpi-foot">
          <span>
            库龄满 30 天 {{ overview ? formatNumber(overview.aging_vehicles_30d) : "-" }} 台 ·
            待结理赔 {{ overview ? formatNumber(overview.open_warranty_claims) : "-" }} 单
          </span>
          <AmIcon name="arrow-up-right" :size="13" class="kpi-drill" />
        </div>
      </div>
    </section>

    <BusinessCharts v-if="canQuery && overview" :key="scopeStore.scopeEpoch" :data="overview" />

    <!-- 待办 + 大家常问 -->
    <el-row v-if="canQuery" :gutter="16" class="mb-4">
      <el-col :xs="24" :lg="14">
        <SectionCard
          :title="canApprove ? '待我处理' : '我的业务申请'"
          :badge="pendingApprovals.length"
          :loading="loadingApprovals"
        >
          <template #extra>
            <el-button text type="primary" size="small" @click="router.push('/agent')">
              全部 →
            </el-button>
          </template>

          <el-empty
            v-if="visibleTodoItems.length === 0"
            description="当前暂无待处理事项"
            :image-size="64"
          />

          <div v-else class="todo-list">
            <div v-for="item in visibleTodoItems" :key="item.id" class="todo-item">
              <StatusTag
                kind="riskTag"
                :value="item.review_summary?.risk_level_tag ?? 'normal'"
              />
              <div class="todo-body">
                <div class="todo-title">
                  <span class="todo-type">{{ getLabel("tool", item.tool_name) }}</span>
                  <span class="todo-summary">{{ item.summary }}</span>
                </div>
                <div class="todo-meta">
                  <span>{{ item.requester_username || item.requester_email || "业务成员" }} 提交</span>
                  <span>· {{ formatRelativeTime(item.created_at) }}</span>
                  <span v-if="item.expires_at" class="todo-expire">
                    · {{ formatRemainingTime(item.expires_at) }}
                  </span>
                </div>
              </div>
              <div v-if="canApprove" class="todo-actions">
                <template v-if="item.requester_user_id !== scopeStore.user?.id">
                  <el-button size="small" @click="openDecisionModal(item, 'reject')">
                    驳回
                  </el-button>
                  <el-button
                    size="small"
                    type="primary"
                    @click="openDecisionModal(item, 'approve')"
                  >
                    通过
                  </el-button>
                </template>
                <el-tag v-else size="small" type="info">本人提交 · 需他人审批</el-tag>
              </div>
              <StatusTag v-else kind="approval" :value="item.status" />
            </div>
          </div>
        </SectionCard>
      </el-col>

      <el-col :xs="24" :lg="10">
        <SectionCard title="大家常问" subtitle="点击直接提问">
          <div class="faq-list">
            <button
              v-for="q in faqItems"
              :key="q.text"
              type="button"
              class="faq-item"
              @click="askFromHome(q.text, q.target)"
            >
              <span class="faq-tag">{{ q.tag }}</span>
              <span class="faq-text">{{ q.text }}</span>
              <AmIcon name="chevron-right" :size="14" class="faq-chevron" />
            </button>
          </div>

          <form class="quick-ask-form" @submit.prevent="submitQuickAsk">
            <el-input
              v-model="quickQuestion"
              placeholder="输入你的问题，例如：拍卖保证金怎么退？"
              clearable
            />
            <el-button type="primary" native-type="submit" :disabled="!quickQuestion.trim()">
              提问
            </el-button>
          </form>
        </SectionCard>
      </el-col>
    </el-row>

    <!-- 知识库 + AI 助手状态 / 最近动态 -->
    <el-row :gutter="16">
      <el-col v-if="canKbRead" :xs="24" :lg="rightPanelVisible ? 14 : 24">
        <SectionCard title="业务知识库" :loading="loadingKbs">
          <template #extra>
            <el-button text type="primary" size="small" @click="router.push('/knowledge')">
              管理知识库 →
            </el-button>
          </template>

          <el-empty
            v-if="visibleKnowledgeBases.length === 0"
            description="当前业务线暂无知识库"
            :image-size="64"
          >
            <el-button
              v-if="scopeStore.can(PERM_PROJECT_KB_MANAGE)"
              type="primary"
              size="small"
              @click="router.push('/knowledge')"
            >
              去新建知识库
            </el-button>
          </el-empty>

          <div v-else class="kb-grid">
            <div v-for="kb in visibleKnowledgeBases" :key="kb.id" class="kb-card">
              <div class="kb-card-head">
                <span class="kb-title-wrap">
                  <AmIcon name="book-open" :size="15" class="kb-icon" />
                  <span class="kb-name">{{ kb.name }}</span>
                </span>
                <StatusTag kind="kbStatus" :value="kb.status" />
              </div>
              <p class="kb-desc">{{ kb.description || "包含业务制度、车型参数与操作规范" }}</p>
              <div class="kb-actions">
                <el-button
                  v-if="canQuery"
                  size="small"
                  type="primary"
                  plain
                  @click="jumpToKb('/qa', kb.id)"
                >
                  去提问
                </el-button>
                <el-button size="small" @click="jumpToKb('/knowledge', kb.id)">
                  查看资料
                </el-button>
              </div>
            </div>

            <button
              v-if="scopeStore.can(PERM_PROJECT_KB_MANAGE)"
              type="button"
              class="kb-create-card"
              @click="router.push('/knowledge')"
            >
              <span class="kb-plus">
                <AmIcon name="plus" :size="20" />
              </span>
              <span class="kb-create-title">新建知识库</span>
              <span class="kb-create-sub">如：售后政策、金融产品手册</span>
            </button>
          </div>
        </SectionCard>
      </el-col>

      <el-col v-if="rightPanelVisible" :xs="24" :lg="canKbRead ? 10 : 24">
        <SectionCard
          v-if="scopeStore.isAdmin"
          title="AI 助手状态"
          :loading="loadingAi || loadingUsage"
        >
          <template #extra>
            <el-button text type="primary" size="small" @click="router.push('/ai-settings')">
              详情 →
            </el-button>
          </template>

          <div class="ai-status-list">
            <div class="ai-status-row">
              <span class="ai-status-label">运行状态</span>
              <span class="ai-status-ok">
                <span class="ok-dot" />
                运行正常
              </span>
            </div>

            <div class="ai-status-row">
              <span class="ai-status-label">数据安全</span>
              <span class="ai-sec-pill">{{ dataSecurityLabel }}</span>
            </div>

            <div v-if="usageSummary" class="ai-usage-block">
              <div class="ai-status-row mb-2">
                <span class="ai-status-label">今日 AI 用量</span>
                <span>
                  <strong v-if="usagePercent !== null">{{ usagePercent }}%</strong>
                  <strong v-else>{{ formatNumber(usageSummary.total_calls) }} 次</strong>
                  <span class="budget-hint">
                    · {{ aiSettings?.hard_budget_enabled ? "超额自动拦截" : "仅统计不拦截" }}
                  </span>
                </span>
              </div>
              <el-progress
                v-if="usagePercent !== null"
                :percentage="usagePercent"
                :stroke-width="8"
                :show-text="false"
                :status="usagePercent >= 90 ? 'warning' : undefined"
              />
            </div>

            <div v-if="usageSummary" class="ai-status-row">
              <span class="ai-status-label">今日调用 / 费用</span>
              <span>
                <strong>{{ formatNumber(usageSummary.total_calls) }}</strong> 次 ·
                <strong>{{ microToYuan(usageSummary.spent_cost_micro) }}</strong>
              </span>
            </div>
          </div>
        </SectionCard>

        <SectionCard
          v-else-if="canReadAudit"
          title="最近操作动态"
          :loading="loadingAudit"
        >
          <template #extra>
            <el-button text type="primary" size="small" @click="router.push('/audit')">
              全部 →
            </el-button>
          </template>

          <el-empty v-if="recentAudits.length === 0" description="暂无最近操作" :image-size="60" />

          <div v-else class="audit-mini-list">
            <div v-for="evt in recentAudits" :key="evt.id" class="audit-mini-row">
              <div class="audit-mini-main">
                <span class="audit-mini-action">{{ getLabel("auditAction", evt.action) }}</span>
                <span class="audit-mini-res">{{ getLabel("resourceType", evt.resource_type) }}</span>
              </div>
              <div class="audit-mini-right">
                <StatusTag kind="auditResult" :value="evt.result" />
                <span class="audit-mini-time">{{ formatRelativeTime(evt.created_at) }}</span>
              </div>
            </div>
          </div>
        </SectionCard>
      </el-col>
    </el-row>

    <!-- 快捷审批确认弹窗 -->
    <el-dialog
      v-model="decisionModal.open"
      :title="decisionModal.decision === 'approve' ? '确认通过审批' : '确认驳回申请'"
      width="460px"
    >
      <div v-if="decisionModal.item" class="decision-preview">
        <div class="decision-summary">{{ decisionModal.item.summary }}</div>
        <div class="decision-meta">
          操作类型：{{ getLabel("tool", decisionModal.item.tool_name) }} ·
          申请人：{{
            decisionModal.item.requester_username ||
            decisionModal.item.requester_email ||
            "业务成员"
          }}
        </div>
      </div>

      <el-form label-position="top">
        <el-form-item label="审批备注">
          <div class="quick-note-chips">
            <button
              v-for="chip in (decisionModal.decision === 'approve' ? APPROVE_NOTE_CHIPS : REJECT_NOTE_CHIPS)"
              :key="chip"
              type="button"
              class="quick-note-chip"
              @click="decisionModal.note = chip"
            >
              {{ chip }}
            </button>
          </div>
          <el-input
            v-model="decisionModal.note"
            type="textarea"
            :rows="2"
            placeholder="请填写审批意见（可选）"
          />
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="decisionModal.open = false">取消</el-button>
        <el-button
          :type="decisionModal.decision === 'approve' ? 'primary' : 'danger'"
          :loading="deciding"
          @click="submitQuickDecision"
        >
          {{ decisionModal.decision === "approve" ? "确认通过" : "确认驳回" }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import AmIcon, { type AmIconName } from "@/components/AmIcon.vue";
import SectionCard from "@/components/SectionCard.vue";
import StatusTag from "@/components/StatusTag.vue";
import BusinessCharts from "@/features/analytics/BusinessCharts.vue";
import { decideAgentApproval, listAgentApprovals, listWorkOrders } from "@/api/agent";
import {
  getAnalyticsOverview,
  listAnalyticsViews,
  type AnalyticsOverviewData,
} from "@/api/analytics";
import { listProjectAuditEvents } from "@/api/audit";
import { listKnowledgeBases } from "@/api/knowledge";
import { getProjectAiSettings, getTenantUsageSummary } from "@/api/models";
import {
  ApiRequestError,
  type ApprovalItem,
  type AuditEventItem,
  type KnowledgeBaseDetail,
  type ProjectAiSettingsDetail,
  type TenantUsageSummary,
} from "@/api/types";
import { useInboxStore } from "@/stores/inbox";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import {
  formatNumber,
  formatPercent,
  formatRelativeTime,
  formatRemainingTime,
  formatYuan,
  getGreetingByHour,
  microToYuan,
} from "@/utils/format";
import { getLabel } from "@/utils/labels";
import {
  PERM_PROJECT_AGENT_APPROVAL_DECIDE,
  PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
  PERM_PROJECT_AUDIT_READ,
  PERM_PROJECT_DELIVERY,
  PERM_PROJECT_DISPOSITION_READ,
  PERM_PROJECT_DOC_UPLOAD,
  PERM_PROJECT_KB_MANAGE,
  PERM_PROJECT_KB_READ,
  PERM_PROJECT_META_READ,
  PERM_PROJECT_QA_QUERY,
  PERM_TENANT_AUDIT_READ,
  type Permission,
} from "@/utils/permissions";

const isPilotEnv = import.meta.env.VITE_APP_ENV !== "production";

const APPROVE_NOTE_CHIPS = [
  "核对依据充分，同意执行",
  "价格调整合理，批准生效",
  "同意按申请内容办理",
] as const;

const REJECT_NOTE_CHIPS = [
  "调价幅度偏大，请补充可比成交依据",
  "请先核实车辆检测与电池报告",
  "申请理由不够充分，请补充说明",
] as const;

const router = useRouter();
const scopeStore = useScopeStore();
const inbox = useInboxStore();

const loadingOverview = ref(false);
const loadingApprovals = ref(false);
const loadingKbs = ref(false);
const loadingAi = ref(false);
const loadingUsage = ref(false);
const loadingAudit = ref(false);
const deciding = ref(false);

const overview = ref<AnalyticsOverviewData | null>(null);
const pendingApprovals = ref<ApprovalItem[]>([]);
const openWorkOrdersCount = ref(0);
const knowledgeBases = ref<KnowledgeBaseDetail[]>([]);
const aiSettings = ref<ProjectAiSettingsDetail | null>(null);
const usageSummary = ref<TenantUsageSummary | null>(null);
const recentAudits = ref<AuditEventItem[]>([]);
const analyticsStarterQuestions = ref<string[]>([]);
const quickQuestion = ref("");
const heroQuery = ref("");

const detectedHeroVin = computed(() => {
  const raw = heroQuery.value.trim().toUpperCase();
  return /^[A-HJ-NPR-Z0-9]{17}$/.test(raw) ? raw : "";
});

function submitHeroLookup(): void {
  if (detectedHeroVin.value) {
    if (scopeStore.can(PERM_PROJECT_DISPOSITION_READ)) {
      void router.push({ path: "/vehicle-disposition", query: { vin: detectedHeroVin.value } });
    } else if (scopeStore.can(PERM_PROJECT_AGENT_WORK_ORDER_CREATE)) {
      void router.push({ path: "/after-sales", query: { vin: detectedHeroVin.value } });
    }
    return;
  }
  const text = heroQuery.value.trim();
  if (!text || !canQuery.value) return;
  void router.push({ path: "/qa", query: { q: text } });
}

function goAssistantWithHeroQuery(): void {
  const text = heroQuery.value.trim();
  if (!text || !canQuery.value) return;
  void router.push({ path: "/assistant", query: { goal: text } });
}

const decisionModal = reactive<{
  open: boolean;
  item: ApprovalItem | null;
  decision: "approve" | "reject";
  note: string;
}>({
  open: false,
  item: null,
  decision: "approve",
  note: "",
});

const greeting = computed(() => getGreetingByHour());
const displayName = computed(
  () => scopeStore.user?.username || scopeStore.user?.email || "同事",
);

const canQuery = computed(() => scopeStore.can(PERM_PROJECT_QA_QUERY));
const canKbRead = computed(() => scopeStore.can(PERM_PROJECT_KB_READ));
const canUploadDoc = computed(() => scopeStore.can(PERM_PROJECT_DOC_UPLOAD));
const canApprove = computed(() => scopeStore.can(PERM_PROJECT_AGENT_APPROVAL_DECIDE));
const canReadAudit = computed(() => scopeStore.can(PERM_PROJECT_AUDIT_READ));
const rightPanelVisible = computed(() => scopeStore.isAdmin || canReadAudit.value);
const unreadInboxCount = computed(() => inbox.data?.unread ?? 0);
const dashboardTarget = computed(() =>
  canQuery.value || scopeStore.can(PERM_TENANT_AUDIT_READ) ? "/dashboard" : "/analytics",
);
const stockTarget = computed(() =>
  scopeStore.can(PERM_PROJECT_DISPOSITION_READ) ? "/vehicle-disposition" : "/analytics",
);

const QUICK_ENTRY_DEFS: ReadonlyArray<{
  title: string;
  desc: string;
  path: string;
  icon: AmIconName;
  tone: "indigo" | "amber" | "emerald" | "sky" | "rose" | "violet" | "cyan";
  perms: readonly Permission[];
}> = [
  {
    title: "跨模块 AI 助手",
    desc: "自然语言规划跨模块查询、多目标推进与主动巡检",
    path: "/assistant",
    icon: "sparkles",
    tone: "indigo",
    perms: [PERM_PROJECT_QA_QUERY],
  },
  {
    title: "库存处置",
    desc: "压库与流拍车辆评估调价",
    path: "/vehicle-disposition",
    icon: "car",
    tone: "amber",
    perms: [PERM_PROJECT_DISPOSITION_READ],
  },
  {
    title: "交割台账",
    desc: "成交过户进度与材料核对",
    path: "/delivery",
    icon: "truck",
    tone: "emerald",
    perms: [PERM_PROJECT_DELIVERY],
  },
  {
    title: "售后接待",
    desc: "按车架号查历史并提工单",
    path: "/after-sales",
    icon: "wrench",
    tone: "sky",
    perms: [PERM_PROJECT_AGENT_WORK_ORDER_CREATE],
  },
  {
    title: "质保理赔",
    desc: "理赔核查、政策匹配与复核",
    path: "/claims",
    icon: "shield-check",
    tone: "rose",
    perms: [PERM_PROJECT_AGENT_WORK_ORDER_CREATE],
  },
  {
    title: "经营驾驶舱",
    desc: "成交、库存与成本全景监控",
    path: "/dashboard",
    icon: "gauge",
    tone: "violet",
    perms: [PERM_PROJECT_QA_QUERY, PERM_TENANT_AUDIT_READ],
  },
  {
    title: "经营报告",
    desc: "周报/月报生成、审核与导出",
    path: "/reports",
    icon: "file-text",
    tone: "cyan",
    perms: [PERM_PROJECT_QA_QUERY],
  },
];

const quickEntries = computed(() =>
  QUICK_ENTRY_DEFS.filter((entry) => scopeStore.canAny(entry.perms)),
);

const visibleTodoItems = computed(() => {
  if (canApprove.value) {
    return pendingApprovals.value.slice(0, 5);
  }
  const currentUid = scopeStore.user?.id;
  if (!currentUid) {
    return pendingApprovals.value.slice(0, 5);
  }
  const mine = pendingApprovals.value.filter((item) => item.requester_user_id === currentUid);
  return (mine.length > 0 ? mine : pendingApprovals.value).slice(0, 5);
});

const visibleKnowledgeBases = computed(() => {
  if (isPilotEnv) {
    return knowledgeBases.value;
  }
  return knowledgeBases.value.filter((kb) => !kb.name.includes("开发实验"));
});

const faqItems = computed(() => {
  const analyticsFirst = analyticsStarterQuestions.value[0];
  const items: Array<{ tag: string; text: string; target: "/qa" | "/analytics" }> = [
    { tag: "制度", text: "AM-X7 过户需要准备哪些材料？", target: "/qa" },
    { tag: "规则", text: "拍卖交割保证金和过户时限有什么要求？", target: "/qa" },
  ];
  if (analyticsFirst) {
    items.push({
      tag: "数据",
      text: analyticsFirst.replace(/（completed）/g, ""),
      target: "/analytics",
    });
  } else {
    items.push({ tag: "数据", text: "统计各城市拍卖成交的台次与平均成交价", target: "/analytics" });
  }
  items.push({ tag: "售后", text: "电池健康度低于多少需要安排复检？", target: "/qa" });
  return items;
});

const dataSecurityLabel = computed(() => {
  if (!aiSettings.value) {
    return "按项目安全策略隔离保护";
  }
  return `${getLabel("dataClass", aiSettings.value.max_data_class)}以上资料不外发`;
});

const usagePercent = computed(() => {
  const summary = usageSummary.value;
  if (!summary || !summary.limit_tokens || summary.limit_tokens <= 0) {
    return null;
  }
  return Math.min(100, Math.round((summary.spent_tokens / summary.limit_tokens) * 100));
});

function jumpToKb(targetPath: string, kbId: string): void {
  scopeStore.setActiveKnowledgeBase(kbId);
  void router.push(targetPath);
}

function askFromHome(questionText: string, target: "/qa" | "/analytics"): void {
  void router.push({ path: target, query: { q: questionText } });
}

function submitQuickAsk(): void {
  const trimmed = quickQuestion.value.trim();
  if (!trimmed) return;
  void router.push({ path: "/qa", query: { q: trimmed } });
}

function openDecisionModal(item: ApprovalItem, decision: "approve" | "reject"): void {
  decisionModal.item = item;
  decisionModal.decision = decision;
  decisionModal.note = decision === "approve" ? "同意执行" : "";
  decisionModal.open = true;
}

async function submitQuickDecision(): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.projectId || !decisionModal.item) {
    return;
  }
  deciding.value = true;
  try {
    await decideAgentApproval(
      scopeStore.tenantId,
      scopeStore.projectId,
      decisionModal.item.id,
      {
        decision: decisionModal.decision,
        note: decisionModal.note.trim() || null,
      },
    );
    ElMessage.success(
      decisionModal.decision === "approve" ? "已批准，变更已生效" : "已驳回该申请",
    );
    decisionModal.open = false;
    await loadApprovalsOnly();
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "审批提交失败"));
  } finally {
    deciding.value = false;
  }
}

async function loadApprovalsOnly(): Promise<void> {
  const tid = scopeStore.tenantId;
  const pid = scopeStore.projectId;
  if (!tid || !pid || !canQuery.value) {
    pendingApprovals.value = [];
    scopeStore.setPendingApprovalsCount(0);
    return;
  }
  loadingApprovals.value = true;
  try {
    const page = await listAgentApprovals(tid, pid, "pending_approval");
    pendingApprovals.value = page.items;
    scopeStore.setPendingApprovalsCount(page.items.length);
  } catch {
    pendingApprovals.value = [];
  } finally {
    loadingApprovals.value = false;
  }
}

async function loadOverview(): Promise<void> {
  overview.value = null;
  pendingApprovals.value = [];
  openWorkOrdersCount.value = 0;
  knowledgeBases.value = [];
  aiSettings.value = null;
  usageSummary.value = null;
  recentAudits.value = [];

  const tid = scopeStore.tenantId;
  const pid = scopeStore.projectId;
  if (!tid) {
    return;
  }

  if (scopeStore.can(PERM_TENANT_AUDIT_READ)) {
    loadingUsage.value = true;
    void getTenantUsageSummary(tid)
      .then((res) => {
        usageSummary.value = res;
      })
      .catch((err) => {
        if (!(err instanceof ApiRequestError && (err.isAborted || err.isStaleScope))) {
          usageSummary.value = null;
        }
      })
      .finally(() => {
        loadingUsage.value = false;
      });
  }

  if (!pid) {
    return;
  }

  if (canQuery.value) {
    loadingOverview.value = true;
    void getAnalyticsOverview(tid, pid)
      .then((res) => {
        overview.value = res;
      })
      .catch(() => {
        overview.value = null;
      })
      .finally(() => {
        loadingOverview.value = false;
      });

    void listAnalyticsViews(tid, pid)
      .then((catalog) => {
        analyticsStarterQuestions.value = catalog.starter_questions;
      })
      .catch(() => {
        analyticsStarterQuestions.value = [];
      });

    void loadApprovalsOnly();

    void listWorkOrders(tid, pid)
      .then((page) => {
        openWorkOrdersCount.value = page.items.filter((w) => w.status !== "closed").length;
      })
      .catch(() => {
        openWorkOrdersCount.value = 0;
      });
  }

  if (canKbRead.value) {
    loadingKbs.value = true;
    void listKnowledgeBases(tid, pid)
      .then((page) => {
        knowledgeBases.value = page.items;
      })
      .catch(() => {
        knowledgeBases.value = [];
      })
      .finally(() => {
        loadingKbs.value = false;
      });

    if (scopeStore.isAdmin) {
      loadingAi.value = true;
      void getProjectAiSettings(tid, pid)
        .then((settings) => {
          aiSettings.value = settings;
        })
        .catch(() => {
          aiSettings.value = null;
        })
        .finally(() => {
          loadingAi.value = false;
        });
    }
  }

  if (!scopeStore.isAdmin && canReadAudit.value) {
    loadingAudit.value = true;
    void listProjectAuditEvents(tid, pid, { pageSize: 5 })
      .then((page) => {
        recentAudits.value = page.items;
      })
      .catch(() => {
        recentAudits.value = [];
      })
      .finally(() => {
        loadingAudit.value = false;
      });
  }
}

watch(
  () => [scopeStore.tenantId, scopeStore.projectId],
  () => {
    void loadOverview();
  },
);

onMounted(() => {
  void loadOverview();
});
</script>

<style scoped>
.workspace-page {
  display: flex;
  flex-direction: column;
  gap: 18px;
  max-width: 1440px;
  width: 100%;
  margin: 0 auto;
}

.welcome-banner {
  position: relative;
  overflow: hidden;
  background: var(--am-gradient-hero);
  border: 1px solid #dbeafe;
  border-radius: 16px;
  padding: 22px 24px 18px;
  box-shadow: var(--am-shadow-card);
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.welcome-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 14px 20px;
}

.welcome-eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 3px 10px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.85);
  border: 1px solid #dbeafe;
  font-size: 12px;
  font-weight: 600;
  color: var(--am-primary);
  margin-bottom: 8px;
}

.eyebrow-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--am-primary);
}

.welcome-title {
  margin: 0;
  font-size: 24px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: var(--am-text-strong);
}

.welcome-sub {
  margin: 10px 0 0;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--am-text-muted);
}

.status-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
  border: 1px solid transparent;
}

.status-chip--warn {
  background: var(--am-warning-soft);
  border-color: #fde68a;
  color: #b45309;
}

.status-chip--blue {
  background: var(--am-primary-soft);
  border-color: #bfdbfe;
  color: #1d4ed8;
}

.status-chip--green {
  background: var(--am-success-soft);
  border-color: #a7f3d0;
  color: #047857;
}

.welcome-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.btn-icon {
  margin-right: 5px;
}

.hero-quickbar {
  background: rgba(255, 255, 255, 0.9);
  border: 1px solid #dbeafe;
  border-radius: 12px;
  padding: 6px 8px 6px 14px;
  box-shadow: 0 2px 10px rgba(37, 99, 235, 0.06);
}

.hero-quickbar-form {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.hero-quickbar-icon {
  color: var(--am-primary);
  flex-shrink: 0;
}

.hero-quickbar-input {
  flex: 1;
  min-width: 220px;
  border: none;
  background: transparent;
  font: inherit;
  font-size: 13.5px;
  color: var(--am-text-strong);
  outline: none;
  padding: 6px 0;
}

.hero-quickbar-input::placeholder {
  color: var(--am-text-subtle);
}

.hero-quickbar-btns,
.hero-vin-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.hero-vin-badge {
  padding: 3px 8px;
  border-radius: 6px;
  background: var(--am-primary-soft);
  color: var(--am-primary);
  font-size: 12px;
  font-weight: 700;
}

.hero-vin-btn {
  appearance: none;
  border: 1px solid #93c5fd;
  background: #ffffff;
  color: #1d4ed8;
  border-radius: 999px;
  padding: 4px 10px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.hero-vin-btn:hover {
  background: var(--am-primary);
  border-color: var(--am-primary);
  color: #ffffff;
}

.quick-entries-wrap {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.quick-entries-head {
  font-size: 13px;
  font-weight: 700;
  color: var(--am-text-muted);
}

.quick-entries-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(186px, 1fr));
  gap: 12px;
}

.quick-entry-card {
  appearance: none;
  background: var(--am-surface);
  border: 1px solid var(--am-border);
  border-radius: var(--am-radius-panel);
  padding: 14px;
  text-align: left;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 6px;
  box-shadow: var(--am-shadow-xs);
  transition: border-color 0.16s ease, box-shadow 0.16s ease, transform 0.16s ease;
}

.quick-entry-card:hover {
  border-color: #93c5fd;
  box-shadow: var(--am-shadow-hover);
  transform: translateY(-2px);
}

.quick-entry-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 2px;
}

.entry-icon-badge {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.entry-tone--indigo { background: #eef2ff; color: #4f46e5; }
.entry-tone--amber { background: #fffbeb; color: #d97706; }
.entry-tone--emerald { background: #ecfdf5; color: #059669; }
.entry-tone--sky { background: #f0f9ff; color: #0284c7; }
.entry-tone--rose { background: #fff1f2; color: #e11d48; }
.entry-tone--violet { background: #f5f3ff; color: #7c3aed; }
.entry-tone--cyan { background: #ecfeff; color: #0891b2; }

.entry-arrow {
  color: var(--am-text-subtle);
  opacity: 0;
  transform: translate(-3px, 3px);
  transition: opacity 0.15s ease, transform 0.15s ease, color 0.15s ease;
}

.quick-entry-card:hover .entry-arrow {
  opacity: 1;
  transform: translate(0, 0);
  color: var(--am-primary);
}

.quick-entry-title {
  font-size: 14px;
  font-weight: 700;
  color: var(--am-text-strong);
}

.quick-entry-desc {
  font-size: 12px;
  color: var(--am-text-muted);
  line-height: 1.45;
}

.quick-note-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
}

.quick-note-chip {
  appearance: none;
  border: 1px solid var(--am-border);
  background: var(--am-surface-muted);
  color: var(--am-text);
  border-radius: 999px;
  padding: 3px 10px;
  font-size: 12px;
  cursor: pointer;
}

.quick-note-chip:hover {
  border-color: #93c5fd;
  color: var(--am-primary);
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

.kpi-card {
  background: var(--am-surface);
  border: 1px solid var(--am-border);
  border-radius: var(--am-radius-card);
  padding: 18px 20px;
  cursor: pointer;
  box-shadow: var(--am-shadow-card);
  transition: box-shadow 0.16s ease, border-color 0.16s ease, transform 0.16s ease;
}

.kpi-card:hover {
  box-shadow: var(--am-shadow-hover);
  border-color: #93c5fd;
  transform: translateY(-2px);
}

.kpi-card--warn {
  border-color: #fcd34d;
  background: linear-gradient(180deg, #fffdf5 0%, #ffffff 45%);
}

.kpi-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.kpi-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--am-text-muted);
}

.kpi-icon {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.kpi-icon--blue { background: var(--am-primary-soft); color: var(--am-primary); }
.kpi-icon--green { background: var(--am-success-soft); color: #059669; }
.kpi-icon--amber { background: var(--am-warning-soft); color: #d97706; }
.kpi-icon--slate { background: var(--am-info-soft); color: #64748b; }
.kpi-icon--indigo { background: #eef2ff; color: #4f46e5; }

.kpi-value-row {
  display: flex;
  align-items: baseline;
  gap: 6px;
  margin-top: 10px;
}

.kpi-value {
  font-size: 30px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: var(--am-text-strong);
  font-variant-numeric: tabular-nums;
}

.kpi-value--warn {
  color: var(--am-warning);
}

.kpi-unit {
  font-size: 13px;
  color: var(--am-text-subtle);
}

.kpi-foot {
  margin-top: 10px;
  font-size: 12px;
  color: var(--am-text-muted);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.kpi-foot--success {
  color: #059669;
  font-weight: 500;
}

.kpi-drill {
  color: var(--am-text-subtle);
  flex-shrink: 0;
  transition: transform 0.15s ease, color 0.15s ease;
}

.kpi-card:hover .kpi-drill {
  color: var(--am-primary);
  transform: translate(1px, -1px);
}

.todo-list {
  display: flex;
  flex-direction: column;
}

.todo-item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 6px;
  border-radius: 8px;
  border-bottom: 1px solid #eef0f5;
  transition: background-color 0.14s ease;
}

.todo-item:hover {
  background: var(--am-surface-muted);
}

.todo-item:last-child {
  border-bottom: none;
}

.todo-body {
  flex: 1;
  min-width: 0;
}

.todo-title {
  font-size: 13px;
  color: var(--am-text-strong);
  display: flex;
  align-items: center;
  gap: 6px;
}

.todo-type {
  font-weight: 600;
  flex-shrink: 0;
}

.todo-summary {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.todo-meta {
  font-size: 12px;
  color: var(--am-text-subtle);
  margin-top: 3px;
}

.todo-expire {
  color: var(--am-warning);
  font-weight: 500;
}

.todo-actions {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}

.faq-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.faq-item {
  appearance: none;
  border: 1px solid var(--am-border);
  background: var(--am-surface-muted);
  border-radius: 10px;
  padding: 10px 12px;
  display: flex;
  align-items: center;
  gap: 8px;
  text-align: left;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease, transform 0.14s ease;
}

.faq-item:hover {
  background: var(--am-primary-soft);
  border-color: #93c5fd;
  transform: translateX(2px);
}

.faq-tag {
  flex-shrink: 0;
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 5px;
  background: #e0ecff;
  color: #1d4ed8;
  font-weight: 600;
}

.faq-text {
  flex: 1;
  font-size: 13px;
  color: var(--am-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.faq-chevron {
  color: var(--am-text-subtle);
  flex-shrink: 0;
}

.faq-item:hover .faq-chevron {
  color: var(--am-primary);
}

.quick-ask-form {
  display: flex;
  gap: 8px;
  margin-top: 12px;
}

.kb-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.kb-card {
  border: 1px solid var(--am-border);
  border-radius: 12px;
  padding: 15px;
  background: var(--am-surface);
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 8px;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.kb-card:hover {
  border-color: #93c5fd;
  box-shadow: var(--am-shadow-xs);
}

.kb-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.kb-title-wrap {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.kb-icon {
  color: var(--am-primary);
}

.kb-name {
  font-size: 14px;
  font-weight: 700;
  color: var(--am-text-strong);
}

.kb-desc {
  margin: 0;
  font-size: 12px;
  color: var(--am-text-muted);
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.kb-actions {
  display: flex;
  gap: 8px;
  margin-top: 4px;
}

.kb-create-card {
  appearance: none;
  border: 1px dashed #cbd5e1;
  background: var(--am-surface-muted);
  border-radius: 12px;
  padding: 16px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: var(--am-text-muted);
  cursor: pointer;
  min-height: 118px;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}

.kb-create-card:hover {
  background: var(--am-primary-soft);
  border-color: var(--am-primary);
  color: var(--am-primary);
}

.kb-plus {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  background: var(--am-surface);
  border: 1px solid var(--am-border);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.kb-create-title {
  font-size: 13px;
  font-weight: 600;
  margin-top: 8px;
}

.kb-create-sub {
  font-size: 12px;
  color: var(--am-text-subtle);
  margin-top: 2px;
}

.ai-status-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
  font-size: 13px;
}

.ai-status-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.ai-status-label {
  color: var(--am-text-muted);
}

.ai-status-ok {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: #059669;
  font-weight: 600;
}

.ok-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--am-success);
  box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.2);
}

.ai-sec-pill {
  padding: 2px 9px;
  border-radius: 999px;
  background: var(--am-surface-soft);
  font-size: 12px;
  font-weight: 500;
  color: var(--am-text);
}

.budget-hint {
  font-size: 12px;
  color: var(--am-text-subtle);
}

.audit-mini-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.audit-mini-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid #eef0f5;
  font-size: 13px;
}

.audit-mini-row:last-child {
  border-bottom: none;
  padding-bottom: 0;
}

.audit-mini-main {
  display: flex;
  align-items: center;
  gap: 8px;
}

.audit-mini-action {
  font-weight: 600;
  color: var(--am-text-strong);
}

.audit-mini-res {
  font-size: 12px;
  color: var(--am-text-muted);
}

.audit-mini-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.audit-mini-time {
  font-size: 12px;
  color: var(--am-text-subtle);
}

.decision-preview {
  padding: 12px 14px;
  background: var(--am-surface-muted);
  border: 1px solid var(--am-border);
  border-radius: 10px;
  margin-bottom: 12px;
}

.decision-summary {
  font-size: 13px;
  font-weight: 600;
  color: var(--am-text-strong);
}

.decision-meta {
  font-size: 12px;
  color: var(--am-text-muted);
  margin-top: 4px;
}

@media (max-width: 1100px) {
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .kpi-grid,
  .kb-grid {
    grid-template-columns: 1fr;
  }
  .welcome-banner {
    padding: 16px;
  }
}
</style>
