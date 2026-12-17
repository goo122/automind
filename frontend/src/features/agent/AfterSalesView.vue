<template>
  <div>
    <ModuleHubBar hub="operations" />
    <PageHeader title="售后接待" description="按 VIN 查工单与理赔记录，补齐报修信息后提交审批。">
      <template #actions><el-button v-if="history" plain @click="refreshHistory">刷新办理状态</el-button></template>
    </PageHeader>
    <el-alert v-if="error" class="mb-4" type="error" :title="error" show-icon @close="error = ''" />
    <SectionCard title="售后会话" :loading="loading">
      <form class="search-row" @submit.prevent="findVehicle">
        <el-input v-model="vinInput" clearable maxlength="200" placeholder="输入 VIN、工单号、成交单号，或追问这辆车的理赔和费用" aria-label="车架号" />
        <el-button native-type="submit" type="primary" :disabled="!vinInput.trim() || submitting">查车辆</el-button>
      </form>
      <div class="vehicle-line">
        <el-button v-for="action in actions" :key="action" plain size="small" :disabled="submitting"
          @click="ask(action)">{{ steps[action] }}</el-button>
        <el-button v-if="history || prompt" link :disabled="submitting" @click="reset">清除会话</el-button>
      </div>
      <el-alert v-if="prompt" type="warning" :closable="false" :title="prompt" />
      <div v-if="choices.length" class="vehicle-line">
        <el-button v-for="item in choices" :key="item.type + item.number" @click="select(item, pending)">
          {{ item.number }}
        </el-button>
      </div>
      <div v-if="history" class="vehicle-line" data-testid="intake-vehicle">
        <strong>{{ history.vehicle.brand }} {{ history.vehicle.model_name }}</strong>
        <span>{{ history.vehicle.vin }} · {{ getLabel("vehicleStatus", history.vehicle.status) }}</span>
        <el-tag v-if="context && context.source.type !== 'vin'">{{ context.source.number }}</el-tag>
      </div>
      <VehicleQuickLinks v-if="history" :vin="history.vehicle.vin" current="after-sales" />
      <p v-if="history && context" data-testid="intake-answer">
        <strong>{{ steps[context.step] }} · </strong>{{ answer }}
      </p>
      <details class="preferences">
        <summary>查看和设置偏好</summary>
        <div class="vehicle-line">
          <span>默认查看</span>
          <el-radio-group v-model="dimension">
            <el-radio-button value="orders">历史工单</el-radio-button>
            <el-radio-button value="claims">理赔记录</el-radio-button>
            <el-radio-button value="requests">我的申请</el-radio-button>
          </el-radio-group>
          <el-checkbox v-model="compact">紧凑表格</el-checkbox>
          <el-button @click="savePreferences">保存偏好</el-button>
          <el-button link @click="clearPreferences">清除偏好</el-button>
        </div>
        <small>仅在本浏览器中对当前账号和业务线生效。清除会话不会删除偏好。</small>
      </details>
    </SectionCard>

    <template v-if="history">
      <SectionCard title="车辆历史与办理状态" class="mt-4">
        <el-config-provider :size="compact ? 'small' : 'default'">
        <el-tabs v-model="historyTab">
          <el-tab-pane label="历史工单" name="orders">
            <el-table :data="history.orders" empty-text="暂无工单记录" data-testid="intake-orders">
              <el-table-column prop="order_no" label="工单编号" min-width="150" />
              <el-table-column label="分类与优先级" min-width="170">
                <template #default="{ row }">{{ getLabel("issueType", row.issue_type) }} · {{ getLabel("priority", row.priority) }}</template>
              </el-table-column>
              <el-table-column label="状态" min-width="105">
                <template #default="{ row }"><StatusTag kind="workOrder" :value="row.status" /></template>
              </el-table-column>
              <el-table-column prop="description" label="故障说明" min-width="210" show-overflow-tooltip />
              <el-table-column label="预估费用" min-width="110">
                <template #default="{ row }">{{ formatYuanExact(row.estimated_cost_yuan) }}</template>
              </el-table-column>
            </el-table>
          </el-tab-pane>
          <el-tab-pane label="理赔记录" name="claims">
            <el-table :data="history.claims" empty-text="暂无理赔记录" data-testid="intake-claims">
              <el-table-column prop="claim_no" label="理赔单号" min-width="150" />
              <el-table-column label="理赔分类" min-width="150">
                <template #default="{ row }">{{ getLabel("claimCategory", row.claim_category) }}</template>
              </el-table-column>
              <el-table-column label="金额" min-width="120">
                <template #default="{ row }">{{ formatYuanExact(row.claim_amount_yuan) }}</template>
              </el-table-column>
              <el-table-column label="状态" min-width="95">
                <template #default="{ row }">{{ getLabel("claimStatus", row.status) }}</template>
              </el-table-column>
              <el-table-column prop="reported_at" label="报案日期" min-width="120" />
            </el-table>
          </el-tab-pane>
          <el-tab-pane label="我的申请" name="requests">
            <el-table :data="history.my_requests" empty-text="当前车辆暂无我的申请" data-testid="intake-requests">
              <el-table-column label="申请编号" min-width="115">
                <template #default="{ row }"><span :title="row.approval_id">{{ row.approval_id.slice(0, 8).toUpperCase() }}</span></template>
              </el-table-column>
              <el-table-column label="申请内容" min-width="150">
                <template #default="{ row }">{{ getLabel("issueType", row.issue_type) }}</template>
              </el-table-column>
              <el-table-column label="审批状态" min-width="105">
                <template #default="{ row }"><StatusTag kind="approval" :value="row.status" /></template>
              </el-table-column>
              <el-table-column label="到期时间" min-width="155">
                <template #default="{ row }">{{ formatDateTime(row.expires_at) }}</template>
              </el-table-column>
              <el-table-column prop="order_no" label="已生成工单" min-width="150" />
              <el-table-column prop="decision_note" label="审批意见" min-width="160" />
            </el-table>
          </el-tab-pane>
        </el-tabs>
        </el-config-provider>
      </SectionCard>

      <SectionCard title="售后工单草稿" class="mt-4">
        <el-alert v-if="history.vehicle.status === 'withdrawn'" type="warning" show-icon :closable="false" title="该车辆已撤下，可查阅历史记录。" />
        <el-form v-else label-position="top" class="intake-form" @submit.prevent="submit">
          <el-form-item label="故障现象">
            <el-input v-model="symptoms" type="textarea" :rows="2" maxlength="260" show-word-limit placeholder="例如：仪表提示充电异常，换桩后仍可复现" data-testid="intake-symptoms" />
          </el-form-item>
          <el-form-item label="首次发现时间或发生时的场景">
            <el-input v-model="observed" maxlength="80" placeholder="例如：今早接车后，连接直流充电桩时" data-testid="intake-observed" />
          </el-form-item>
          <el-form-item label="已有检查结果">
            <el-input v-model="checks" maxlength="120" placeholder="如尚未安排检查，请填写‘尚未检查’" data-testid="intake-checks" />
          </el-form-item>
          <div class="fields-row">
            <el-form-item label="故障分类">
              <el-select v-model="issue" placeholder="请选择" aria-label="故障分类" data-testid="intake-issue">
                <el-option v-for="kind in issueOptions" :key="kind" :label="getLabel('issueType', kind)" :value="kind" />
              </el-select>
            </el-form-item>
            <el-form-item label="优先级">
              <el-select v-model="priority" aria-label="优先级">
                <el-option v-for="level in priorityOptions" :key="level" :label="getLabel('priority', level)" :value="level" />
              </el-select>
            </el-form-item>
            <el-form-item label="预估费用（元）">
              <el-input v-model="cost" placeholder="请填写估算金额" inputmode="decimal" data-testid="intake-cost" />
            </el-form-item>
          </div>
          <p v-if="suggestedIssue && !issue" class="form-note">
            根据描述可考虑「{{ getLabel("issueType", suggestedIssue) }}」。
            <el-button link type="primary" @click="issue = suggestedIssue">使用这个分类</el-button>
          </p>
          <el-alert v-if="relatedOrder || relatedPending" type="warning" show-icon :closable="false" class="mb-3" data-testid="intake-duplicate-hint"
            :title="relatedOrder ? `已有同类未结工单 ${relatedOrder.order_no}，请核对是否为同一次报修。` : '已有同类申请待审批，请核对是否为同一次报修。'" />
          <p v-if="missing.length" class="form-note">还需补齐 {{ missing.join('、') }}。</p>
          <el-button type="primary" native-type="submit" :loading="submitting" :disabled="!!missing.length || alreadySent" data-testid="intake-submit">提交工单审批</el-button>
          <p v-if="receipt" class="form-note" data-testid="intake-receipt">申请 {{ receipt.approval_id.slice(0, 8).toUpperCase() }} · {{ getLabel("approval", receipt.status) }}</p>
        </el-form>
      </SectionCard>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { parseFollowUp, readContext, steps, type IntakeContext, type Step } from "./intakeContext";
import { createIdempotencyKey } from "@/api/client";
import {
  getIntakeHistory, submitWorkOrder,
  type ApprovalSubmission, type IntakeHistory, type WorkOrderRequest, type IntakeReference,
} from "@/api/afterSales";
import { ApiRequestError } from "@/api/types";
import ModuleHubBar from "@/components/ModuleHubBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import SectionCard from "@/components/SectionCard.vue";
import StatusTag from "@/components/StatusTag.vue";
import VehicleQuickLinks from "@/components/VehicleQuickLinks.vue";
import { useScopeStore } from "@/stores/scope";
import { useInboxLink } from "@/features/workspace/inboxLink";
import { formatApiErrorMessage } from "@/utils/errors";
import { formatDateTime, formatYuanExact } from "@/utils/format";
import { getLabel } from "@/utils/labels";

const scope = useScopeStore();
const issueOptions: WorkOrderRequest["issue_type"][] = ["battery_check", "structural_recheck", "reconditioning", "warranty_repair", "general_inspection"];
const priorityOptions = ["low", "normal", "high", "urgent"] as const;
const vinInput = ref("");
const history = ref<IntakeHistory | null>(null);
const historyTab = ref("orders");
const symptoms = ref("");
const observed = ref("");
const checks = ref("");
const issue = ref<WorkOrderRequest["issue_type"] | "">("");
const priority = ref<WorkOrderRequest["priority"]>("normal");
const cost = ref("");
const receipt = ref<ApprovalSubmission | null>(null);
const loading = ref(false);
const submitting = ref(false);
const error = ref("");
let request = 0;
let fingerprint = "";
let idempotencyKey = "";
const description = computed(() => `现象：${symptoms.value.trim()}。发生时间或场景：${observed.value.trim()}。检查结果：${checks.value.trim()}。`);
const suggestedIssue = computed<WorkOrderRequest["issue_type"] | "">(() => {
  if (/电池|充电|三电|SOH/i.test(symptoms.value)) return "battery_check";
  if (/纵梁|结构|焊接/.test(symptoms.value)) return "structural_recheck";
  return "";
});
const relatedOrder = computed(() => history.value?.orders.find((order) => order.status !== "closed" && order.issue_type === issue.value));
const relatedPending = computed(() => !!issue.value && history.value?.pending_issue_types.includes(issue.value));
const missing = computed(() => [
  symptoms.value.trim().length >= 5 ? "" : "具体故障现象",
  observed.value.trim() ? "" : "首次发现时间或场景",
  checks.value.trim() ? "" : "检查说明",
  issue.value ? "" : "故障分类",
  /^\d{1,10}(\.\d{1,2})?$/.test(cost.value.trim()) ? "" : "预估费用",
].filter(Boolean));
const alreadySent = computed(() => Boolean(receipt.value && fingerprint === draftKey()));

function draftKey() {
  return JSON.stringify([history.value?.vehicle.vin, issue.value, priority.value, description.value, cost.value.trim()]);
}

function clearDraft() {
  symptoms.value = "";
  observed.value = "";
  checks.value = "";
  issue.value = "";
  priority.value = "normal";
  cost.value = "";
  receipt.value = null;
  fingerprint = "";
  idempotencyKey = "";
  historyTab.value = "orders";
}

const actions = ["claims", "cost", "battery"] as const;
const context = ref<IntakeContext | null>(null);
const prompt = ref("");
const pending = ref<Step>();
const choices = ref<IntakeReference[]>([]);
const dimension = ref<"orders" | "claims" | "requests">("orders");
const compact = ref(false);
const key = computed(() => ["intake", scope.tenantId, scope.projectId, scope.user?.id].join("."));
const answer = computed(() => {
  const data = history.value;
  if (!data) return "";
  switch (context.value?.step) {
    case "claims": return `最近的理赔记录共 ${data.claims.length} 条（最多显示 30 条）。`;
    case "requests": return `当前可查看 ${data.my_requests.length} 条本人申请。`;
    case "battery": return data.vehicle.status === "withdrawn" ? "车辆已撤下，不能申请。"
      : receipt.value ? "已提交申请，请查看我的申请。" : "已定位到售后工单草稿，请核对电池检查分类并补齐报修信息，尚未提交。";
    case "cost": {
      const latest = data.orders[0];
      return latest ? `${formatDateTime(latest.created_at)} · 工单 ${latest.order_no} 预估费用 ${formatYuanExact(latest.estimated_cost_yuan)}。暂无实际结算金额。`
        : "暂无维修工单，无法确认费用。";
    }
    default: return "按创建时间从新到旧展示最近 30 条工单。";
  }
});

function loadPreferences() {
  const [tab, size] = (localStorage.getItem(key.value) || "").split(".");
  dimension.value = tab === "claims" || tab === "requests" ? tab : "orders";
  compact.value = size === "small";
}
function savePreferences() {
  localStorage.setItem(key.value, dimension.value + (compact.value ? ".small" : ".default"));
  historyTab.value = dimension.value;
  ElMessage.success("已保存当前业务线的偏好");
}
function clearPreferences() {
  localStorage.removeItem(key.value);
  loadPreferences();
  historyTab.value = dimension.value;
  ElMessage.success("已清除偏好");
}
function reset() {
  ++request;
  loading.value = false;
  history.value = context.value = null;
  vinInput.value = error.value = prompt.value = "";
  choices.value = [];
  pending.value = undefined;
  sessionStorage.removeItem(key.value);
  clearDraft();
}

async function select(source: IntakeReference, step: Step = dimension.value, expectedVin?: string) {
  const { tenantId, projectId } = scope;
  if (!tenantId || !projectId) return;
  const id = ++request;
  loading.value = true;
  error.value = prompt.value = vinInput.value = "";
  choices.value = [];
  pending.value = undefined;
  try {
    const result = await getIntakeHistory(tenantId, projectId, source);
    if (id !== request) return;
    const vin = result.vehicle.vin;
    if (expectedVin && expectedVin !== vin) {
      reset();
      prompt.value = "单据关联车辆已变化，请重新选择。";
      return;
    }
    if (vin !== history.value?.vehicle.vin) clearDraft();
    history.value = result;
    context.value = { source, vin, step, expires: Date.now() + 15 * 60_000 };
    sessionStorage.setItem(key.value, JSON.stringify(context.value));
    historyTab.value = step === "cost" || step === "battery" ? "orders" : step;
    if (step === "battery" && result.vehicle.status !== "withdrawn") {
      if (issue.value && issue.value !== "battery_check") {
        prompt.value = "已有其他分类的草稿，请先核对并手动切换故障分类。";
      } else issue.value = "battery_check";
    }
  } catch (err) {
    if (id !== request) return;
    if (err instanceof ApiRequestError && [401, 403, 404].includes(err.status)) {
      reset();
    }
    history.value = context.value = null;
    choices.value = [];
    pending.value = undefined;
    error.value = formatApiErrorMessage(err, "无法读取当前车辆，请核对单号和授权。");
  } finally {
    if (id === request) loading.value = false;
  }
}

function clarify(step: Step, sources: IntakeReference[], expires = Date.now() + 15 * 60_000) {
  reset();
  choices.value = sources;
  pending.value = step;
  prompt.value = sources.length > 1
    ? "涉及多辆车或多个单号，请选定一个，或输入完整 VIN。"
    : `要查看哪辆车的「${steps[step]}」？请补充 VIN、工单号或成交单号。`;
  sessionStorage.setItem(key.value, JSON.stringify({ step, expires, choices: sources }));
}

function ask(step?: Step) {
  if (submitting.value || loading.value) return;
  const input = vinInput.value.trim();
  const parsed = parseFollowUp(input);
  const action = step ?? parsed.step ?? pending.value;
  if (parsed.sources.length > 1 || /两辆|多辆|哪辆|这些车/.test(input)) {
    return clarify(action ?? dimension.value, parsed.sources);
  }
  const source = parsed.sources[0];
  if (source) return select(source, action);
  if (input.toUpperCase() !== "VIN" && /^[a-z0-9-]{1,32}$/i.test(input)) {
    return select({ type: "vin", number: input.toUpperCase() }, action);
  }
  if (/VIN|车架号|成交单号|工单号|另一个|另一辆|换辆|换车/i.test(input)) {
    return clarify(action ?? dimension.value, []);
  }
  if (!action) {
    prompt.value = "请写明完整 VIN、工单号或成交单号，再选择需要查询的内容。";
    return;
  }
  const current = context.value;
  if (!current || current.expires <= Date.now()) {
    return clarify(action, choices.value);
  }
  return select(current.source, action, current.vin);
}
function findVehicle() { void ask(); }
function refreshHistory() {
  const item = context.value;
  if (item && !submitting.value) void select(item.source, item.step, item.vin);
}

const order = useInboxLink("order");
const requestVin = useInboxLink("requestVin");
const incomingVin = useInboxLink("vin");
onMounted(() => {
  loadPreferences();
  if (order) return void select({ type: "order", number: order }, "orders");
  if (requestVin) return void select({ type: "vin", number: requestVin }, "requests");
  if (incomingVin) return void select({ type: "vin", number: incomingVin }, "orders");
  const item = readContext(key.value);
  if (!item) return;
  if ("choices" in item) clarify(item.step, item.choices, item.expires);
  else void select(item.source, item.step, item.vin);
});
onBeforeUnmount(() => { ++request; });

async function submit() {
  const { tenantId, projectId, scopeEpoch } = scope;
  const vehicle = history.value?.vehicle;
  if (!tenantId || !projectId || !vehicle || loading.value || vehicle.status === "withdrawn" || !issue.value || missing.value.length || submitting.value || alreadySent.value) return;
  const key = draftKey();
  if (key !== fingerprint) {
    fingerprint = key;
    idempotencyKey = createIdempotencyKey();
    receipt.value = null;
  }
  const body: WorkOrderRequest = {
    vin: vehicle.vin, issue_type: issue.value, priority: priority.value,
    description: description.value, estimated_cost_yuan: cost.value.trim(),
  };
  submitting.value = true;
  error.value = "";
  try {
    const result = await submitWorkOrder(tenantId, projectId, body, idempotencyKey);
    if (scope.scopeEpoch === scopeEpoch) {
      receipt.value = result;
      historyTab.value = "requests";
      if (context.value) await select(context.value.source, "requests", vehicle.vin);
    }
  } catch (err) {
    if (scope.scopeEpoch === scopeEpoch) {
      if (err instanceof ApiRequestError && err.code === "WORK_ORDER_DUPLICATE" && context.value) {
        await select(context.value.source, "requests", vehicle.vin);
      }
      error.value = formatApiErrorMessage(err, "工单申请提交失败，可用相同内容重试。");
    }
  } finally {
    if (scope.scopeEpoch === scopeEpoch) submitting.value = false;
  }
}

watch(key, (_, previous) => {
  sessionStorage.removeItem(previous);
  reset();
  loadPreferences();
  submitting.value = false;
});
</script>

<style scoped>
.search-row, .vehicle-line { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.search-row :deep(.el-input) { flex: 1; min-width: 160px; max-width: 650px; }
.preferences { margin-top: 16px; color: var(--el-text-color-secondary); }
.preferences summary { cursor: pointer; }
.vehicle-line { margin-top: 14px; }
.intake-form { max-width: 710px; }
.fields-row { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.form-note { color: var(--el-text-color-secondary); }
@media (max-width: 590px) { .fields-row { grid-template-columns: 1fr; gap: 0; } }
</style>
