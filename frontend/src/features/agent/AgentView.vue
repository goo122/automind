<template>
  <div class="agent-page">
    <ModuleHubBar hub="operations" />
    <PageHeader
      title="业务办理"
      description="查车况与成交统计可立即返回结果；车辆调价、创建售后工单等事项需审批通过后生效。"
    >
      <template #actions>
        <el-button v-if="scopeStore.can(PERM_PROJECT_DISPOSITION_READ)" plain @click="router.push('/vehicle-disposition')">库存处置</el-button>
        <el-button plain :loading="loadingLists" @click="loadQueues">刷新</el-button>
      </template>
    </PageHeader>

    <el-tabs v-model="activeTab" class="agent-tabs">
      <!-- Tab 1: 待我审批 -->
      <el-tab-pane v-if="canApprove" name="pending">
        <template #label>
          <span>待我审批 ({{ pendingApprovals.length }})</span>
        </template>

        <SectionCard title="待审批事项" :loading="loadingLists" data-testid="agent-approvals-card">
          <el-table :data="pendingApprovals" size="small" empty-text="当前暂无待审批申请">
            <el-table-column label="办理事项与车辆" width="220">
              <template #default="{ row }">
                <div class="cell-title">{{ getLabel("tool", row.tool_name) }}</div>
                <div v-if="row.review_summary?.vin" class="sub-muted">
                  车架号：{{ row.review_summary.vin }}
                </div>
                <div v-if="row.review_summary?.vehicle_label" class="sub-muted">
                  {{ row.review_summary.vehicle_label }}
                </div>
              </template>
            </el-table-column>

            <el-table-column label="申请内容" min-width="270">
              <template #default="{ row }">
                <div class="cell-summary">{{ row.summary }}</div>
                <div
                  v-if="
                    row.tool_name === 'adjust_vehicle_reserve_price' &&
                    row.review_summary?.new_reserve_price_yuan != null
                  "
                  class="diff-row"
                >
                  <span>
                    原保留价
                    <strong>{{ formatYuanExact(row.review_summary.previous_reserve_price_yuan) }}</strong>
                  </span>
                  <span class="diff-arrow">→</span>
                  <span>
                    新保留价
                    <strong>{{ formatYuanExact(row.review_summary.new_reserve_price_yuan) }}</strong>
                  </span>
                  <el-tag
                    v-if="row.review_summary.price_change_pct != null"
                    size="small"
                    :type="Math.abs(row.review_summary.price_change_pct) >= 15 ? 'danger' : 'warning'"
                  >
                    {{ formatChangePct(row.review_summary.price_change_pct) }}
                  </el-tag>
                </div>
                <div v-else-if="row.tool_name === 'create_after_sales_work_order'" class="diff-row">
                  <span>
                    预估费用
                    <strong>{{ formatYuanExact(row.review_summary?.estimated_cost_yuan) }}</strong>
                  </span>
                  <StatusTag
                    v-if="row.review_summary?.priority"
                    kind="priority"
                    :value="row.review_summary.priority"
                  />
                </div>
                <div v-if="row.review_summary?.reason_or_description" class="sub-muted">
                  说明：{{ row.review_summary.reason_or_description }}
                </div>
              </template>
            </el-table-column>

            <el-table-column label="申请人" width="165">
              <template #default="{ row }">
                <div class="cell-title">
                  {{ row.requester_username || row.requester_email || "未知用户" }}
                </div>
                <div class="sub-muted">{{ formatRelativeTime(row.created_at) }}</div>
              </template>
            </el-table-column>

            <el-table-column label="风险与时效" min-width="190">
              <template #default="{ row }">
                <div class="status-stack">
                  <div class="tag-line">
                    <StatusTag kind="approval" :value="row.status" />
                    <StatusTag
                      v-if="row.review_summary"
                      kind="riskTag"
                      :value="row.review_summary.risk_level_tag"
                    />
                  </div>
                  <div
                    v-for="hint in row.review_summary?.risk_hints ?? []"
                    :key="hint"
                    class="risk-hint-line"
                    :class="{ danger: row.review_summary?.state_drifted }"
                  >
                    • {{ hint }}
                  </div>
                  <div v-if="row.expires_at" class="sub-muted">
                    {{ formatRemainingTime(row.expires_at) }}
                  </div>
                </div>
              </template>
            </el-table-column>

            <el-table-column label="操作" width="190" fixed="right">
              <template #default="{ row }">
                <div class="action-cell">
                  <el-button
                    size="small"
                    type="info"
                    link
                    data-testid="agent-detail-btn"
                    @click="openDetailDialog(row)"
                  >
                    详情
                  </el-button>
                  <template v-if="row.requester_user_id !== scopeStore.user?.id">
                    <el-button
                      size="small"
                      type="primary"
                      link
                      :loading="decidingId === row.id"
                      data-testid="agent-approve-btn"
                      @click="handleDecide(row.id, 'approve')"
                    >
                      通过
                    </el-button>
                    <el-button
                      size="small"
                      type="danger"
                      link
                      :loading="decidingId === row.id"
                      data-testid="agent-reject-btn"
                      @click="handleDecide(row.id, 'reject')"
                    >
                      驳回
                    </el-button>
                  </template>
                  <el-tag v-else size="small" type="info">本人提交 · 需他人审批</el-tag>
                </div>
              </template>
            </el-table-column>
          </el-table>
        </SectionCard>
      </el-tab-pane>

      <!-- Tab 2: 全部申请记录 -->
      <el-tab-pane label="申请记录" name="records">
        <SectionCard title="业务申请记录" :loading="loadingLists">
          <template #extra>
            <el-radio-group v-model="approvalFilter" size="small">
              <el-radio-button value="all">全部</el-radio-button>
              <el-radio-button value="pending_approval">待审批</el-radio-button>
              <el-radio-button value="approved_executed">已生效</el-radio-button>
              <el-radio-button value="rejected">已驳回</el-radio-button>
            </el-radio-group>
          </template>

          <el-table :data="filteredApprovals" size="small" empty-text="暂无申请记录">
            <el-table-column label="办理事项" width="190">
              <template #default="{ row }">
                <div class="cell-title">{{ getLabel("tool", row.tool_name) }}</div>
                <div v-if="row.review_summary?.vin" class="sub-muted">
                  车架号：{{ row.review_summary.vin }}
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="summary" label="申请摘要" min-width="240" />
            <el-table-column label="申请人" width="140">
              <template #default="{ row }">
                {{ row.requester_username || row.requester_email || "未知用户" }}
              </template>
            </el-table-column>
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <StatusTag kind="approval" :value="row.status" />
              </template>
            </el-table-column>
            <el-table-column label="提交时间" width="150">
              <template #default="{ row }">
                {{ formatDateTime(row.created_at) }}
              </template>
            </el-table-column>
            <el-table-column label="结果" min-width="180">
              <template #default="{ row }">
                <span v-if="row.execution_result">{{ formatExecutionSummary(row.execution_result) }}</span>
                <span v-else class="sub-muted">{{ row.decision_note || "-" }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="90" fixed="right">
              <template #default="{ row }">
                <el-button size="small" type="primary" link @click="openDetailDialog(row)">
                  查看详情
                </el-button>
              </template>
            </el-table-column>
          </el-table>
        </SectionCard>
      </el-tab-pane>

      <!-- Tab 3: 售后工单 -->
      <el-tab-pane name="workOrders">
        <template #label>
          <span>售后工单 ({{ workOrders.length }})</span>
        </template>

        <SectionCard title="售后工单" :loading="loadingLists" data-testid="agent-work-orders-card">
          <template #extra>
            <el-radio-group v-model="workOrderFilter" size="small">
              <el-radio-button value="all">全部</el-radio-button>
              <el-radio-button value="open">待处理</el-radio-button>
              <el-radio-button value="in_progress">处理中</el-radio-button>
              <el-radio-button value="closed">已关闭</el-radio-button>
            </el-radio-group>
          </template>

          <el-table :data="filteredWorkOrders" size="small" empty-text="暂无售后工单">
            <el-table-column prop="order_no" label="工单编号" width="165" />
            <el-table-column prop="vin" label="车架号" width="180" />
            <el-table-column label="问题类型" width="140">
              <template #default="{ row }">
                {{ getLabel("issueType", row.issue_type) }}
              </template>
            </el-table-column>
            <el-table-column label="优先级" width="95">
              <template #default="{ row }">
                <StatusTag kind="priority" :value="row.priority" />
              </template>
            </el-table-column>
            <el-table-column label="状态" width="105">
              <template #default="{ row }">
                <StatusTag kind="workOrder" :value="row.status" />
              </template>
            </el-table-column>
            <el-table-column label="预估费用" width="120">
              <template #default="{ row }">
                {{ formatYuanExact(row.estimated_cost_yuan) }}
              </template>
            </el-table-column>
            <el-table-column prop="description" label="工单说明" min-width="200" />
          </el-table>
        </SectionCard>
      </el-tab-pane>

      <el-tab-pane label="智能协同" name="planner">
        <VehiclePlanner
          v-if="scopeStore.tenantId && scopeStore.projectId"
          ref="planner"
          :key="scopeStore.tenantId + scopeStore.projectId"
          :tenant="scopeStore.tenantId"
          :project="scopeStore.projectId"
          @submitted="loadQueues"
        />
      </el-tab-pane>

      <!-- Tab 4: 发起业务 -->
      <el-tab-pane label="发起业务" name="launch">
        <SectionCard title="填写业务办理需求">
          <SuggestionChips
            title="常见办理指令："
            :items="STARTER_INSTRUCTIONS"
            class="mb-3"
            @select="handleStarter"
          />

          <div class="query-bar">
            <el-input
              v-model="instructionInput"
              placeholder="例如：为车架号 LSVAM2026E9000102 创建高优先级三电电池检测售后工单，预估费用 3500 元"
              :disabled="runningAgent"
              data-testid="agent-instruction-input"
              @keyup.enter="handleRunAgent"
            />
            <el-button
              type="primary"
              :loading="runningAgent"
              :disabled="!instructionInput.trim()"
              data-testid="agent-run-btn"
              @click="handleRunAgent"
            >
              提交办理
            </el-button>
          </div>

          <el-alert
            v-if="lastRun"
            class="mt-3"
            :type="
              lastRun.status === 'executed'
                ? 'success'
                : lastRun.status === 'pending_approval'
                  ? 'warning'
                  : 'error'
            "
            show-icon
            :closable="false"
            data-testid="agent-run-banner"
          >
            <template #title>
              <div class="run-banner-title">
                <span>{{ lastRun.summary }}</span>
                <StatusTag kind="agentRun" :value="lastRun.status" />
              </div>
            </template>
            <template #default>
              <div class="agent-answer">{{ lastRun.answer }}</div>
              <div v-if="lastRun.result_data" class="mt-2">
                <KeyValueList :data="lastRun.result_data" :column="2" />
                <TechDetails title="查看原始返回数据（仅管理员可见）">
                  <pre class="json-box"><code>{{ JSON.stringify(lastRun.result_data, null, 2) }}</code></pre>
                </TechDetails>
              </div>
            </template>
          </el-alert>
        </SectionCard>

        <SectionCard title="支持办理的业务事项" class="mt-4">
          <div class="tool-grid">
            <div v-for="tool in tools" :key="tool.name" class="tool-card">
              <div class="tool-top">
                <strong>{{ tool.title }}</strong>
                <StatusTag kind="riskLevel" :value="tool.risk_level" />
              </div>
              <p class="tool-desc">{{ cleanToolDesc(tool.description) }}</p>
              <small>输入 · {{ Object.values(tool.parameters_hint).join("、") }}</small><br />
              <small>输出 · {{ tool.output_hint }}</small>
            </div>
          </div>
        </SectionCard>
      </el-tab-pane>
    </el-tabs>

    <!-- 审批核对详情弹窗 -->
    <el-dialog v-model="detailDialogVisible" title="业务审批详情" width="660px" destroy-on-close>
      <template v-if="selectedApproval">
        <el-alert
          v-if="selectedApproval.review_summary?.state_drifted"
          type="error"
          show-icon
          :closable="false"
          class="mb-3"
          title="车辆当前状态或保留价已与申请时不一致，系统将禁止直接生效，请驳回后重新发起"
        />
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item label="申请编号">
            {{ selectedApproval.id.slice(0, 8).toUpperCase() }}
          </el-descriptions-item>
          <el-descriptions-item label="当前状态">
            <StatusTag kind="approval" :value="selectedApproval.status" />
          </el-descriptions-item>
          <el-descriptions-item label="操作类型">
            {{ getLabel("tool", selectedApproval.tool_name) }}
          </el-descriptions-item>
          <el-descriptions-item label="目标车辆">
            {{
              selectedApproval.review_summary?.vehicle_label
                ? `${selectedApproval.review_summary.vin} · ${selectedApproval.review_summary.vehicle_label}`
                : selectedApproval.review_summary?.vin ?? "-"
            }}
          </el-descriptions-item>
          <el-descriptions-item label="申请人">
            {{
              selectedApproval.requester_username ||
              selectedApproval.requester_email ||
              "未知用户"
            }}
          </el-descriptions-item>
          <el-descriptions-item label="有效期至">
            {{ selectedApproval.expires_at ? formatDateTime(selectedApproval.expires_at) : "-" }}
          </el-descriptions-item>
          <el-descriptions-item
            v-if="selectedApproval.tool_name === 'adjust_vehicle_reserve_price'"
            label="保留价变更"
            :span="2"
          >
            原价
            <strong>{{ formatYuanExact(selectedApproval.review_summary?.previous_reserve_price_yuan) }}</strong>
            → 新价
            <strong>{{ formatYuanExact(selectedApproval.review_summary?.new_reserve_price_yuan) }}</strong>
            <span v-if="selectedApproval.review_summary?.price_change_pct != null">
              （幅度 {{ formatChangePct(selectedApproval.review_summary.price_change_pct) }}，当前保留价
              {{ formatYuanExact(selectedApproval.review_summary?.current_reserve_price_yuan) }}）
            </span>
          </el-descriptions-item>
          <el-descriptions-item
            v-if="selectedApproval.tool_name === 'create_after_sales_work_order'"
            label="费用与优先级"
            :span="2"
          >
            预估费用
            <strong>{{ formatYuanExact(selectedApproval.review_summary?.estimated_cost_yuan) }}</strong>
            · 优先级：
            <StatusTag
              v-if="selectedApproval.review_summary?.priority"
              kind="priority"
              :value="selectedApproval.review_summary.priority"
            />
          </el-descriptions-item>
          <el-descriptions-item label="申请理由" :span="2">
            {{ selectedApproval.review_summary?.reason_or_description ?? selectedApproval.summary }}
          </el-descriptions-item>
          <el-descriptions-item label="风险提示" :span="2">
            <template v-if="selectedApproval.review_summary?.risk_hints?.length">
              <div v-for="hint in selectedApproval.review_summary.risk_hints" :key="hint">
                • {{ hint }}
              </div>
            </template>
            <span v-else>常规风险（请核对内容后审批）</span>
          </el-descriptions-item>
          <el-descriptions-item v-if="selectedApproval.approver_user_id" label="审批人">
            {{
              selectedApproval.approver_username ||
              selectedApproval.approver_email ||
              "未知用户"
            }}
          </el-descriptions-item>
          <el-descriptions-item v-if="selectedApproval.decision_note" label="审批备注">
            {{ selectedApproval.decision_note }}
          </el-descriptions-item>
        </el-descriptions>

        <div v-if="selectedApproval.disposition_evidence" class="mt-3" data-testid="approval-disposition-evidence">
          <h3>申请时的成交依据</h3>
          <p>
            批次 {{ selectedApproval.disposition_evidence.batch_ref }} ·
            库龄 {{ selectedApproval.disposition_evidence.inventory_days }} 天 ·
            流拍 {{ selectedApproval.disposition_evidence.unsold_count ?? "待核对" }} 次
          </p>
          <p>
            {{ selectedApproval.disposition_evidence.window_start }} 至 {{ selectedApproval.disposition_evidence.business_date }} ·
            {{ selectedApproval.disposition_evidence.comparables.count }} 条有效样本
          </p>
          <p v-if="selectedApproval.disposition_evidence.comparables.median_yuan != null">
            最低 {{ formatYuanExact(selectedApproval.disposition_evidence.comparables.minimum_yuan) }} ·
            中位 {{ formatYuanExact(selectedApproval.disposition_evidence.comparables.median_yuan) }} ·
            最高 {{ formatYuanExact(selectedApproval.disposition_evidence.comparables.maximum_yuan) }}
          </p>
          <p v-else>成交样本不足，请核对申请人的定价依据。</p>
          <p v-if="selectedApproval.disposition_evidence.policy">
            制度引用 <PolicyReferenceButton :reference="selectedApproval.disposition_evidence.policy" />
          </p>
          <ul v-if="selectedApproval.disposition_evidence.comparables.samples.length" class="snapshot-deals">
            <li v-for="sample in selectedApproval.disposition_evidence.comparables.samples" :key="sample.deal_no">
              <el-button link type="primary" @click="router.push({ path: '/vehicle-disposition', query: { deal: sample.deal_no } })">
                {{ sample.deal_no }}
              </el-button>
              {{ sample.deal_date }} · {{ formatYuanExact(sample.final_price_yuan) }}
            </li>
          </ul>
          <el-button v-if="selectedApproval.review_summary?.vin" link type="primary" @click="router.push({ path: '/vehicle-disposition', query: { vin: selectedApproval.review_summary.vin } })">
            查看当前车辆证据
          </el-button>
        </div>

        <div v-if="selectedApproval.execution_result" class="mt-3">
          <div class="detail-sub-title">执行结果</div>
          <KeyValueList :data="selectedApproval.execution_result" :column="2" />
        </div>

        <TechDetails>
          <div>完整编号：{{ selectedApproval.id }}</div>
        </TechDetails>

        <div
          v-if="
            selectedApproval.status === 'pending_approval' &&
            canApprove &&
            selectedApproval.requester_user_id !== scopeStore.user?.id
          "
          class="mt-3"
        >
          <div class="quick-note-chips">
            <button
              v-for="chip in QUICK_APPROVAL_NOTES"
              :key="chip"
              type="button"
              class="quick-note-chip"
              @click="decisionNoteInput = chip"
            >
              {{ chip }}
            </button>
          </div>
          <el-input
            v-model="decisionNoteInput"
            type="textarea"
            :rows="2"
            :maxlength="500"
            placeholder="可选填写审批意见或驳回原因"
          />
        </div>
      </template>

      <template #footer>
        <el-button @click="detailDialogVisible = false">关闭</el-button>
        <template
          v-if="
            selectedApproval &&
            selectedApproval.status === 'pending_approval' &&
            canApprove &&
            selectedApproval.requester_user_id !== scopeStore.user?.id
          "
        >
          <el-button
            type="danger"
            plain
            :loading="decidingId === selectedApproval.id"
            @click="handleDecideFromDialog('reject')"
          >
            驳回申请
          </el-button>
          <el-button
            type="primary"
            :loading="decidingId === selectedApproval.id"
            @click="handleDecideFromDialog('approve')"
          >
            确认通过
          </el-button>
        </template>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import ModuleHubBar from "@/components/ModuleHubBar.vue";
import VehiclePlanner from "./VehiclePlanner.vue";
import {
  decideAgentApproval,
  getAgentApproval,
  listAgentApprovals,
  listAgentTools,
  listWorkOrders,
  runAgent,
} from "@/api/agent";
import type {
  AgentRunResponse,
  ApprovalItem,
  ToolSpec,
  WorkOrderItem,
} from "@/api/types";
import KeyValueList from "@/components/KeyValueList.vue";
import PageHeader from "@/components/PageHeader.vue";
import SectionCard from "@/components/SectionCard.vue";
import StatusTag from "@/components/StatusTag.vue";
import SuggestionChips from "@/components/SuggestionChips.vue";
import TechDetails from "@/components/TechDetails.vue";
import PolicyReferenceButton from "@/features/disposition/PolicyReferenceButton.vue";
import { inventoryTasks } from "@/api/disposition";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import {
  formatDateTime,
  formatRelativeTime,
  formatRemainingTime,
  formatYuanExact,
} from "@/utils/format";
import { getLabel } from "@/utils/labels";
import {
  PERM_PROJECT_AGENT_APPROVAL_DECIDE,
  PERM_PROJECT_DISPOSITION_READ,
} from "@/utils/permissions";

const STARTER_INSTRUCTIONS = [
  "找出库存超过 30 天、电池健康度低于 85% 的新能源车辆，结合历史成交给出处理建议",
  "查看库龄 30 天及以上的车辆",
  "查询车架号 LSVAM2026E9000101 的查定车况与电池健康度",
  "查询当前逾期或缺件的交割单",
  "汇总上海地区拍卖成交情况",
  "为车架号 LSVAM2026E9000102 创建高优先级三电电池检测售后工单，预估费用 3500 元",
] as const;

const QUICK_APPROVAL_NOTES = [
  "核对依据充分，同意执行",
  "价格调整合理，批准生效",
  "调价幅度偏大，请补充可比成交依据",
  "请先核实车辆检测与电池报告",
] as const;

const scopeStore = useScopeStore();
const router = useRouter();
const route = useRoute();

const canApprove = computed(() => scopeStore.can(PERM_PROJECT_AGENT_APPROVAL_DECIDE));
const planner = ref<InstanceType<typeof VehiclePlanner>>();
const activeTab = ref<"pending" | "records" | "workOrders" | "launch" | "planner">(
  canApprove.value ? "pending" : "launch",
);
const approvalFilter = ref("all");
const workOrderFilter = ref("all");

const tools = ref<ToolSpec[]>([]);
const approvals = ref<ApprovalItem[]>([]);
const workOrders = ref<WorkOrderItem[]>([]);
const instructionInput = ref("");
const runningAgent = ref(false);
const loadingLists = ref(false);
const decidingId = ref<string | null>(null);
const lastRun = ref<AgentRunResponse | null>(null);
const detailDialogVisible = ref(false);
const selectedApproval = ref<ApprovalItem | null>(null);
const decisionNoteInput = ref("");

const pendingApprovals = computed(() =>
  approvals.value.filter((item) => item.status === "pending_approval"),
);

const filteredApprovals = computed(() => {
  if (approvalFilter.value === "all") return approvals.value;
  return approvals.value.filter((item) => item.status === approvalFilter.value);
});

const filteredWorkOrders = computed(() => {
  if (workOrderFilter.value === "all") return workOrders.value;
  return workOrders.value.filter((item) => item.status === workOrderFilter.value);
});

function cleanToolDesc(desc: string): string {
  return desc
    .replace(/（写操作：.*?）/g, "（需审批后生效）")
    .replace(/（region）|（ev\/phev\/ice）/g, "");
}

function formatExecutionSummary(res: Record<string, unknown>): string {
  if (typeof res.order_no === "string") {
    return `已生成工单 ${res.order_no}`;
  }
  if (typeof res.new_reserve_price_yuan === "number") {
    return `新保留价 ${formatYuanExact(res.new_reserve_price_yuan)}`;
  }
  return "已执行 · 点击详情查看";
}

async function loadAll(): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.projectId) {
    return;
  }
  loadingLists.value = true;
  try {
    const [toolList, approvalPage, woPage] = await Promise.all([
      listAgentTools(scopeStore.tenantId, scopeStore.projectId),
      listAgentApprovals(scopeStore.tenantId, scopeStore.projectId),
      listWorkOrders(scopeStore.tenantId, scopeStore.projectId),
    ]);
    tools.value = toolList;
    approvals.value = approvalPage.items;
    workOrders.value = woPage.items;
    scopeStore.setPendingApprovalsCount(
      approvalPage.items.filter((item) => item.status === "pending_approval").length,
    );
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "加载业务办理数据失败"));
  } finally {
    loadingLists.value = false;
  }
}

async function loadQueues(): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.projectId) {
    return;
  }
  loadingLists.value = true;
  try {
    const [approvalPage, woPage] = await Promise.all([
      listAgentApprovals(scopeStore.tenantId, scopeStore.projectId),
      listWorkOrders(scopeStore.tenantId, scopeStore.projectId),
    ]);
    approvals.value = approvalPage.items;
    workOrders.value = woPage.items;
    scopeStore.setPendingApprovalsCount(
      approvalPage.items.filter((item) => item.status === "pending_approval").length,
    );
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "刷新列表失败"));
  } finally {
    loadingLists.value = false;
  }
}

function handleStarter(s: string): void {
  instructionInput.value = s;
  void handleRunAgent();
}

async function handleRunAgent(): Promise<void> {
  const inst = instructionInput.value.trim();
  if (!inst || !scopeStore.tenantId || !scopeStore.projectId || runningAgent.value) {
    return;
  }
  runningAgent.value = true;
  try {
    if (planner.value && /综合评估|协同办理|先.+再|若|如果|低于.+工单|理赔.+工单|成交.+调价/.test(inst)
      && !/库存|库龄|压库/.test(inst)) {
      activeTab.value = "planner";
      await planner.value.start(inst);
      return;
    }
    if (/(库存|库龄|压库|在库|在拍)/.test(inst) && !/(工单|批准|理赔)/.test(inst)) {
      const task = await inventoryTasks(scopeStore.tenantId, scopeStore.projectId).start(inst);
      await router.push({ path: "/vehicle-disposition", query: { workflow: task.id } });
      return;
    }
    lastRun.value = await runAgent(scopeStore.tenantId, scopeStore.projectId, {
      instruction: inst,
    });
    await loadQueues();
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "办理请求未成功"));
  } finally {
    runningAgent.value = false;
  }
}

async function handleDecide(
  approvalId: string,
  decision: "approve" | "reject",
  customNote?: string,
): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.projectId) {
    return;
  }
  if (customNote === undefined) {
    try {
      await ElMessageBox.confirm(
        decision === "approve" ? "确认通过该业务审批并立即执行吗？" : "确认驳回该业务申请吗？",
        decision === "approve" ? "确认通过" : "确认驳回",
        { type: "warning" },
      );
    } catch {
      return;
    }
  }
  decidingId.value = approvalId;
  const resolvedNote = customNote?.trim() || (decision === "approve" ? "同意执行" : "审批驳回");
  try {
    await decideAgentApproval(scopeStore.tenantId, scopeStore.projectId, approvalId, {
      decision,
      note: resolvedNote,
    });
    await loadQueues();
    detailDialogVisible.value = false;
    ElMessage.success(decision === "approve" ? "已批准，变更已生效" : "已驳回该申请");
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "审批提交失败"));
  } finally {
    decidingId.value = null;
  }
}

function openDetailDialog(item: ApprovalItem): void {
  selectedApproval.value = item;
  decisionNoteInput.value = "";
  detailDialogVisible.value = true;
}

async function handleDecideFromDialog(decision: "approve" | "reject"): Promise<void> {
  if (!selectedApproval.value) {
    return;
  }
  await handleDecide(selectedApproval.value.id, decision, decisionNoteInput.value);
}

function formatChangePct(pct: number): string {
  const sign = pct > 0 ? "+" : "";
  return `${sign}${pct.toFixed(2)}%`;
}

watch(
  () => [scopeStore.tenantId, scopeStore.projectId],
  () => {
    lastRun.value = null;
    selectedApproval.value = null;
    detailDialogVisible.value = false;
    activeTab.value = canApprove.value ? "pending" : "launch";
    void loadAll();
  },
);

watch(() => route.query.approval, async (id) => {
  const { tenantId, projectId } = scopeStore;
  if (typeof id !== "string" || !tenantId || !projectId) return;
  await router.replace({ path: "/agent", query: { ...route.query, approval: undefined } });
  try {
    const item = await getAgentApproval(tenantId, projectId, id);
    if (scopeStore.tenantId === tenantId && scopeStore.projectId === projectId) openDetailDialog(item);
  } catch (error) {
    if (scopeStore.tenantId === tenantId && scopeStore.projectId === projectId) {
      ElMessage.error(formatApiErrorMessage(error, "审批详情加载失败"));
    }
  }
}, { immediate: true });

onMounted(() => {
  void loadAll();
});
</script>

<style scoped>
.snapshot-deals {
  padding-left: 20px;
}

.agent-tabs :deep(.el-tabs__header) {
  margin-bottom: 14px;
}

.query-bar {
  display: flex;
  gap: 10px;
}

.run-banner-title {
  display: flex;
  align-items: center;
  gap: 8px;
}

.agent-answer {
  margin-top: 6px;
  font-size: 13px;
  color: var(--am-text-strong);
}

.json-box {
  margin: 0;
  padding: 10px;
  background: #0f172a;
  color: #e2e8f0;
  border-radius: 6px;
  font-size: 12px;
  overflow-x: auto;
}

.tool-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
  gap: 12px;
}

.tool-card {
  padding: 12px 14px;
  border: 1px solid var(--am-border);
  border-radius: 8px;
  background: var(--am-surface-muted);
}

.tool-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.tool-desc {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--am-text-muted);
  line-height: 1.5;
}

.sub-muted {
  margin-top: 2px;
  font-size: 11px;
  color: var(--am-text-muted);
}

.cell-title {
  font-weight: 600;
  color: var(--am-text-strong);
}

.cell-summary {
  color: var(--am-text-strong);
}

.diff-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 4px;
  font-size: 12px;
  color: var(--am-text);
}

.diff-arrow {
  color: var(--am-text-subtle);
}

.status-stack {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.tag-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.risk-hint-line {
  font-size: 11px;
  color: #b45309;
  line-height: 1.4;
}

.risk-hint-line.danger {
  color: #b91c1c;
  font-weight: 600;
}

.action-cell {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.detail-sub-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--am-text-strong);
  margin-bottom: 6px;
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
  padding: 2px 10px;
  font-size: 12px;
  cursor: pointer;
}

.quick-note-chip:hover {
  border-color: #93c5fd;
  color: var(--am-primary);
}
</style>
