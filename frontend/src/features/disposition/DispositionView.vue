<template>
  <div class="disposition-page">
    <ModuleHubBar hub="operations" />
    <PageHeader title="库存处置" description="查看库龄 30 天及以上的车辆，核对成交依据后发起调价审批。">
      <template #actions>
        <el-button v-if="canConfirmBatch" data-testid="open-batch" @click="openBatch">登记数据批次</el-button>
        <el-button plain @click="refresh">刷新</el-button>
      </template>
    </PageHeader>
    <InventoryTask v-if="scope.tenantId && scope.projectId && scope.user" :key="scope.scopeEpoch"
      :tenant="scope.tenantId" :project="scope.projectId" :user="scope.user.id" :vin="selectedVin"
      :can-request="canRequest" @inspect="selectVehicle" @deal="openDeal" @draft="useDraft" />

    <el-alert v-if="errorMessage" type="error" :title="errorMessage" show-icon class="mb-4" @close="errorMessage = ''" />
    <el-alert
      v-if="list && (!list.coverage.inventory_current || !list.coverage.deals_complete)"
      type="warning" title="库存快照或近 90 天的成交覆盖范围待核对，登记完整批次后可发起调价。"
      :closable="false" show-icon class="mb-4" data-testid="disposition-coverage-warning"
    />
    <SectionCard title="待处置车辆" :loading="loadingList">
      <form class="filters" @submit.prevent="searchCandidates">
        <el-input v-model="search" placeholder="车型或 VIN" aria-label="车型或 VIN" clearable />
        <el-input v-model="region" placeholder="区域" aria-label="区域" clearable />
        <el-select v-model="status" aria-label="车辆状态" placeholder="车辆状态" clearable>
          <el-option label="在库" value="in_stock" />
          <el-option label="在拍" value="in_auction" />
        </el-select>
        <el-button native-type="submit" type="primary">查询</el-button>
      </form>

      <p v-if="list" class="source-line">
        统计窗口 {{ list.coverage.window_start }} 至 {{ list.coverage.business_date }}
        · 库存快照 {{ list.coverage.batch?.inventory_as_of ?? "待确认" }}
        <template v-if="list.coverage.batch"> · 批次 {{ list.coverage.batch.batch_ref }}</template>
      </p>
      <el-table :data="list?.items ?? []" data-testid="disposition-candidates" empty-text="当前筛选无符合的车辆">
        <el-table-column label="车辆" min-width="225">
          <template #default="{ row }">
            <strong>{{ row.brand }} {{ row.model_name }}</strong>
            <span class="cell-note">{{ row.vin }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="region" label="区域" min-width="75" />
        <el-table-column label="库龄" min-width="75">
          <template #default="{ row }">{{ row.inventory_days }} 天</template>
        </el-table-column>
        <el-table-column label="近 90 天流拍" min-width="120">
          <template #default="{ row }">{{ row.unsold_count ?? "待核对" }}</template>
        </el-table-column>
        <el-table-column label="最近拍卖" min-width="120">
          <template #default="{ row }">{{ row.latest_deal_date ?? "暂无记录" }}</template>
        </el-table-column>
        <el-table-column label="状态" min-width="90">
          <template #default="{ row }">{{ vehicleStatus(row.status) }}</template>
        </el-table-column>
        <el-table-column label="操作" min-width="105">
          <template #default="{ row }">
            <el-button link type="primary" data-testid="view-disposition-evidence" @click="selectVehicle(row.vin)">查看证据</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="pager" v-if="page > 0 || list?.has_more">
        <el-button :disabled="page === 0 || loadingList" @click="changePage(-1)">上一页</el-button>
        <span>第 {{ page + 1 }} 页</span>
        <el-button :disabled="!list?.has_more || loadingList" @click="changePage(1)">下一页</el-button>
      </div>
    </SectionCard>

    <SectionCard v-if="selectedVin" id="disposition-evidence" title="车辆处置证据" :loading="loadingEvidence" class="mt-4">
      <template v-if="evidence">
        <div class="vehicle-title" data-testid="disposition-vehicle">
          <strong>{{ evidence.vehicle.brand }} {{ evidence.vehicle.model_name }}</strong>
          <span>{{ evidence.vehicle.vin }}</span>
        </div>
        <VehicleQuickLinks :vin="evidence.vehicle.vin" current="disposition" />
        <el-descriptions border :column="1">
          <el-descriptions-item label="车辆状态">{{ vehicleStatus(evidence.vehicle.status) }}</el-descriptions-item>
          <el-descriptions-item label="当前保留价"><span data-testid="current-reserve-price">{{ formatYuanExact(evidence.vehicle.reserve_price_yuan) }}</span></el-descriptions-item>
          <el-descriptions-item label="查定信息">{{ evidence.vehicle.model_year }} 年款 · {{ evidence.vehicle.mileage_km }} km · {{ evidence.vehicle.condition_grade }} 级<span v-if="evidence.vehicle.battery_soh !== null"> · 电池 SOH {{ evidence.vehicle.battery_soh }}%</span></el-descriptions-item>
          <el-descriptions-item label="记录更新时间">{{ formatDateTime(evidence.vehicle.updated_at) }}</el-descriptions-item>
        </el-descriptions>

        <h3>同类成交</h3>
        <p>{{ evidence.vehicle.region }}同品牌、车型及燃料类型，近 90 天共 {{ evidence.comparables.count }} 条有效成交。</p>
        <p v-if="evidence.comparables.median_yuan != null" data-testid="comparable-price-range">
          最低 {{ formatYuanExact(evidence.comparables.minimum_yuan) }} · 中位 {{ formatYuanExact(evidence.comparables.median_yuan) }} · 最高 {{ formatYuanExact(evidence.comparables.maximum_yuan) }}
        </p>
        <p v-else class="source-line">{{ evidence.coverage.deals_complete ? "有效样本少于 5 条。填写申请时请补充独立定价依据。" : "成交覆盖待确认，暂无法计算可比价格。" }}</p>
        <p class="source-line">样本按成交时的车型和区域筛选，成交记录暂缺年款、里程与车况快照。</p>

        <div v-for="group in dealGroups" :key="group.title" class="deal-group">
          <h3>{{ group.title }}</h3>
          <el-table :data="group.rows" size="small" empty-text="当前范围暂无记录">
            <el-table-column label="拍卖单号" min-width="130">
              <template #default="{ row }"><el-button link type="primary" @click="openDeal(row.deal_no)">{{ row.deal_no }}</el-button></template>
            </el-table-column>
            <el-table-column prop="masked_vin" label="车辆尾号" min-width="90" />
            <el-table-column prop="deal_date" label="拍卖日期" min-width="110" />
            <el-table-column label="结果" min-width="80">
              <template #default="{ row }">{{ dealStatus(row.deal_status) }}</template>
            </el-table-column>
            <el-table-column label="成交价" min-width="120">
              <template #default="{ row }">{{ formatYuanExact(row.final_price_yuan) }}</template>
            </el-table-column>
          </el-table>
        </div>

        <div v-if="canQuery" class="mt-4">
          <el-button plain :loading="loadingPolicy" @click="askPolicy">查阅拍卖调价制度</el-button>
          <p v-if="policyMessage" class="source-line">{{ policyMessage }}</p>
          <ul v-if="policyOptions.length" class="policy-options">
            <li v-for="reference in policyOptions" :key="reference.chunk_id">
              <PolicyReferenceButton :reference="reference" />
              <el-button v-if="canRequest && evidence.can_submit" link @click="policy = reference">采为审批依据</el-button>
            </li>
          </ul>
        </div>

        <div v-if="canRequest && evidence.can_submit" class="price-draft">
          <h3>调价申请</h3>
          <p v-if="policy">审批依据 <PolicyReferenceButton :reference="policy" /> <el-button link @click="policy = null">移除</el-button></p>
          <el-form label-position="top" @submit.prevent="submit">
            <el-form-item label="申请保留价（元）">
              <el-input v-model="newPrice" inputmode="decimal" placeholder="请输入目标价格" data-testid="disposition-new-price" />
              <div class="price-helpers">
                <button
                  v-if="evidence.comparables.median_yuan != null"
                  type="button"
                  class="price-chip"
                  @click="applyReferencePrice(Number(evidence.comparables.median_yuan))"
                >
                  参考中位价 {{ formatYuanExact(evidence.comparables.median_yuan) }}
                </button>
                <button
                  type="button"
                  class="price-chip"
                  @click="applyDiscountPrice(0.95)"
                >
                  当前价 -5%
                </button>
                <button
                  type="button"
                  class="price-chip"
                  @click="applyDiscountPrice(0.92)"
                >
                  当前价 -8%
                </button>
              </div>
              <div v-if="pricePreview" class="price-preview">
                <span>
                  价差 <strong>{{ pricePreview.deltaText }}</strong>（{{ pricePreview.pctText }}）
                </span>
                <el-tag size="small" :type="pricePreview.tagType">{{ pricePreview.riskText }}</el-tag>
              </div>
            </el-form-item>
            <div class="draft-actions">
              <el-button
                v-if="evidence.comparables.median_yuan != null" plain :disabled="submitting"
                @click="draftReason"
              >引用现有证据生成理由</el-button>
            </div>
            <el-form-item label="申请理由">
              <el-input v-model="reason" type="textarea" :rows="3" maxlength="300" show-word-limit data-testid="disposition-reason" />
            </el-form-item>
            <el-button native-type="submit" type="primary" :disabled="!validDraft || !!submission" :loading="submitting" data-testid="submit-disposition-price">提交审批</el-button>
          </el-form>
        </div>
        <div v-if="approvalId" class="submission-result" data-testid="disposition-submission">
          <span>{{ submission ? `申请状态 · ${approvalStatus(submission.status)}` : "该车辆已有待审批的调价申请" }}</span>
          <el-button link type="primary" @click="openApproval">查看审批详情</el-button>
        </div>
      </template>
    </SectionCard>

    <el-dialog v-model="dealOpen" title="拍卖记录" width="min(540px, 92vw)">
      <el-descriptions v-if="deal" border :column="1">
        <el-descriptions-item label="拍卖单号">{{ deal.deal_no }}</el-descriptions-item>
        <el-descriptions-item label="车辆">{{ deal.brand }} {{ deal.model_name }} · {{ deal.masked_vin }}</el-descriptions-item>
        <el-descriptions-item label="日期与区域">{{ deal.deal_date }} · {{ deal.region }}</el-descriptions-item>
        <el-descriptions-item label="结果">{{ dealStatus(deal.deal_status) }}</el-descriptions-item>
        <el-descriptions-item label="保留价">{{ formatYuanExact(deal.reserve_price_yuan) }}</el-descriptions-item>
        <el-descriptions-item label="成交价">{{ formatYuanExact(deal.final_price_yuan) }}</el-descriptions-item>
      </el-descriptions>
    </el-dialog>

    <el-dialog v-model="batchOpen" title="登记数据批次" width="min(540px, 92vw)">
      <el-form label-position="top" @submit.prevent="saveBatch">
        <el-form-item label="来源批次编号">
          <el-input v-model="batch.batch_ref" maxlength="120" data-testid="batch-ref" />
        </el-form-item>
        <el-form-item label="库存快照日期">
          <el-input v-model="batch.inventory_as_of" type="date" data-testid="batch-inventory-date" />
        </el-form-item>
        <el-form-item label="成交覆盖起始日">
          <el-input v-model="batch.deals_from" type="date" data-testid="batch-deals-from" />
        </el-form-item>
        <el-form-item label="成交覆盖截至日">
          <el-input v-model="batch.deals_through" type="date" data-testid="batch-deals-through" />
        </el-form-item>
        <el-form-item label="最近同步时间（北京时间）">
          <el-input v-model="batch.synced_at" type="datetime-local" data-testid="batch-sync-time" />
        </el-form-item>
        <el-alert v-if="batchError" type="error" :title="batchError" :closable="false" class="mb-3" />
        <el-button type="primary" native-type="submit" :disabled="!batchValid" :loading="savingBatch" data-testid="save-batch">确认批次</el-button>
      </el-form>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from "vue";
import InventoryTask from "./InventoryTask.vue";
import { useRoute, useRouter } from "vue-router";
import { createIdempotencyKey } from "@/api/client";
import type { components } from "@/api/generated/schema";
import {
  confirmDispositionBatch, getDispositionDeal, getDispositionEvidence,
  listDispositionCandidates, requestPriceAdjustment,
  type DispositionCandidates, type DispositionDeal, type DispositionEvidence,
  type PriceAdjustmentSubmission, type InventoryRun,
} from "@/api/disposition";
import { listKnowledgeBases } from "@/api/knowledge";
import { queryKnowledgeBase } from "@/api/qa";
import { ApiRequestError } from "@/api/types";
import ModuleHubBar from "@/components/ModuleHubBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import SectionCard from "@/components/SectionCard.vue";
import VehicleQuickLinks from "@/components/VehicleQuickLinks.vue";
import PolicyReferenceButton from "@/features/disposition/PolicyReferenceButton.vue";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import { formatDateTime, formatYuanExact } from "@/utils/format";
import {
  PERM_PROJECT_AGENT_PRICE_ADJUST, PERM_PROJECT_DISPOSITION_BATCH_CONFIRM, PERM_PROJECT_QA_QUERY,
} from "@/utils/permissions";

const scope = useScopeStore();
const router = useRouter();
const route = useRoute();
const canRequest = computed(() => scope.can(PERM_PROJECT_AGENT_PRICE_ADJUST));
const canQuery = computed(() => scope.can(PERM_PROJECT_QA_QUERY));
const canConfirmBatch = computed(() => scope.can(PERM_PROJECT_DISPOSITION_BATCH_CONFIRM));
const list = ref<DispositionCandidates | null>(null);
const evidence = ref<DispositionEvidence | null>(null);
const deal = ref<DispositionDeal | null>(null);
const submission = ref<PriceAdjustmentSubmission | null>(null);
const approvalId = ref("");
const selectedVin = ref("");
const search = ref("");
const region = ref("");
const status = ref("");
const page = ref(0);
const pageSize = 20;
const loadingList = ref(false);
const loadingEvidence = ref(false);
const submitting = ref(false);
const savingBatch = ref(false);
const dealOpen = ref(false);
const batchOpen = ref(false);
const errorMessage = ref("");
const batchError = ref("");
const newPrice = ref("");
const reason = ref("");
type PolicyEvidence = components["schemas"]["DispositionPolicyEvidence"];
const policyOptions = ref<PolicyEvidence[]>([]);
const policy = ref<PolicyEvidence | null>(null);
const policyMessage = ref("");
const loadingPolicy = ref(false);
const batch = reactive({ batch_ref: "", inventory_as_of: "", deals_from: "", deals_through: "", synced_at: "" });
let listRequest = 0;
let evidenceRequest = 0;
let dealRequest = 0;
let submitKey = "";
let submitFingerprint = "";
let taskHash: string | undefined;

const batchValid = computed(() => Boolean(batch.batch_ref.trim() && batch.inventory_as_of && batch.deals_from && batch.deals_through && batch.synced_at));
const validDraft = computed(() => /^\d{1,10}(\.\d{1,2})?$/.test(newPrice.value.trim()) && Number(newPrice.value) > 0 && Number(newPrice.value) !== Number(evidence.value?.vehicle.reserve_price_yuan) && !!reason.value.trim());

const pricePreview = computed(() => {
  const current = evidence.value?.vehicle.reserve_price_yuan;
  if (!current || !/^\d{1,10}(\.\d{1,2})?$/.test(newPrice.value.trim())) return null;
  const base = Number(current);
  const target = Number(newPrice.value);
  if (!(base > 0) || !(target > 0) || target === base) return null;
  const delta = target - base;
  const pct = (delta / base) * 100;
  const absPct = Math.abs(pct);
  const tagType: "danger" | "warning" | "info" = absPct >= 15 ? "danger" : absPct >= 10 ? "warning" : "info";
  const riskText =
    absPct >= 15
      ? "大幅调价（≥15%），审批将标记高风险，请详述依据"
      : absPct >= 10
        ? "较大调价（≥10%），建议补充可比成交与车况说明"
        : "常规调价区间";
  return {
    deltaText: `${delta >= 0 ? "+" : "-"}${formatYuanExact(Math.abs(delta))}`,
    pctText: `${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%`,
    tagType,
    riskText,
  };
});

function applyReferencePrice(val: number): void {
  if (val > 0) newPrice.value = String(val);
}

function applyDiscountPrice(factor: number): void {
  const base = Number(evidence.value?.vehicle.reserve_price_yuan ?? 0);
  if (base > 0) {
    newPrice.value = String(Math.max(100, Math.round((base * factor) / 100) * 100));
  }
}
const dealGroups = computed(() => [
  { title: "可比成交明细（最近 10 条）", rows: evidence.value?.comparables.samples ?? [] },
  { title: "近 90 天拍卖历史（最近 20 条）", rows: evidence.value?.history ?? [] },
]);

function vehicleStatus(value: DispositionEvidence["vehicle"]["status"]) {
  return ({ in_stock: "在库", in_auction: "在拍", sold: "已售", withdrawn: "已撤下" })[value] ?? value;
}

function dealStatus(value: DispositionDeal["deal_status"]) {
  return ({ completed: "已成交", unsold: "流拍", cancelled: "已取消" })[value] ?? value;
}

function approvalStatus(value: PriceAdjustmentSubmission["status"]) {
  return ({ pending_approval: "待审批", approved_executed: "已生效", rejected: "已驳回", failed: "执行失败", expired: "已过期" })[value] ?? value;
}

async function loadList() {
  const { tenantId, projectId } = scope;
  if (!tenantId || !projectId) return;
  const id = ++listRequest;
  loadingList.value = true;
  try {
    const result = await listDispositionCandidates(tenantId, projectId, {
      region: region.value.trim() || undefined, status: status.value || undefined,
      search: search.value.trim() || undefined, offset: page.value * pageSize, limit: pageSize,
    });
    if (id === listRequest) list.value = result;
  } catch (error) {
    if (id === listRequest) errorMessage.value = formatApiErrorMessage(error, "待处置车辆加载失败");
  } finally {
    if (id === listRequest) loadingList.value = false;
  }
}

function resetDraft() {
  taskHash = undefined;
  submission.value = null;
  approvalId.value = "";
  newPrice.value = "";
  reason.value = "";
  policyOptions.value = [];
  policy.value = null;
  policyMessage.value = "";
  loadingPolicy.value = false;
  submitKey = "";
  submitFingerprint = "";
  submitting.value = false;
}

function useDraft(task: InventoryRun, selectedPolicy: number) {
  if (!task.evidence || !task.evidence_hash || !task.draft || submitting.value) return;
  if (Date.parse(task.expires_at) <= Date.now()) {
    errorMessage.value = "任务已过期，请重新核对。";
    return;
  }
  void selectVehicle(task.evidence.vehicle.vin, task, selectedPolicy);
}

async function selectVehicle(vin: string, task?: InventoryRun, selectedPolicy = -1) {
  const { tenantId, projectId } = scope;
  if (!tenantId || !projectId) return;
  const id = ++evidenceRequest;
  evidence.value = null;
  selectedVin.value = vin;
  resetDraft();
  errorMessage.value = "";
  loadingEvidence.value = true;
  try {
    const result = await getDispositionEvidence(tenantId, projectId, vin);
    if (id !== evidenceRequest) return;
    evidence.value = result;
    if (task?.evidence && task.evidence_hash) {
      const snapshot = (item: DispositionEvidence) => JSON.stringify({ ...item, retrieved_at: null });
      if (!result.can_submit || snapshot(result) !== snapshot(task.evidence)) {
        errorMessage.value = "车辆或成交依据已变化，请重新执行库存任务。";
        return;
      }
      taskHash = task.evidence_hash;
      reason.value = task.draft;
      newPrice.value = task.criteria.price ?? "";
      policyOptions.value = task.policies ?? [];
      policy.value = policyOptions.value[selectedPolicy] ?? null;
    }
    await nextTick();
    document.getElementById("disposition-evidence")?.scrollIntoView({ block: "start" });
  } catch (error) {
    if (id === evidenceRequest) errorMessage.value = formatApiErrorMessage(error, "车辆证据加载失败");
  } finally {
    if (id === evidenceRequest) loadingEvidence.value = false;
  }
}

function refresh() {
  errorMessage.value = "";
  if (selectedVin.value && !submitting.value) void selectVehicle(selectedVin.value);
  void loadList();
}

function searchCandidates() {
  page.value = 0;
  errorMessage.value = "";
  void loadList();
}

function changePage(delta: number) {
  page.value += delta;
  void loadList();
}

function draftReason() {
  const current = evidence.value;
  if (!current?.comparables.median_yuan) return;
  const { vehicle, comparables } = current;
  const suffix = pricePreview.value
    ? `拟调整保留价至 ${formatYuanExact(newPrice.value)}（较现价 ${pricePreview.value.pctText}）。`
    : "现根据这些记录申请调整保留价。";
  const full = `车辆库龄 ${vehicle.inventory_days} 天，近 90 天流拍 ${vehicle.unsold_count ?? 0} 次。同区域同车型有 ${comparables.count} 条有效成交，成交价中位数为 ${formatYuanExact(comparables.median_yuan)}。${suffix}`;
  reason.value = full.slice(0, 300);
}

async function submit() {
  const { tenantId, projectId } = scope;
  const current = evidence.value;
  if (!tenantId || !projectId || !canRequest.value || !current?.can_submit || !validDraft.value || submitting.value || submission.value) return;
  const { vehicle } = current;
  if (vehicle.status !== "in_stock" && vehicle.status !== "in_auction") return;
  const id = evidenceRequest;
  const body = {
    evidence_hash: taskHash,
    vin: vehicle.vin, expected_status: vehicle.status,
    expected_reserve_price_yuan: vehicle.reserve_price_yuan,
    new_reserve_price_yuan: newPrice.value.trim(), reason: reason.value.trim(),
    policy_reference: policy.value ? {
      document_id: policy.value.document_id, version_id: policy.value.version_id,
      chunk_id: policy.value.chunk_id,
    } : null,
  } as const;
  const fingerprint = JSON.stringify(body);
  if (fingerprint !== submitFingerprint) {
    submitFingerprint = fingerprint;
    submitKey = createIdempotencyKey();
  }
  const key = submitKey;
  submitting.value = true;
  errorMessage.value = "";
  try {
    let result: PriceAdjustmentSubmission;
    try {
      result = await requestPriceAdjustment(tenantId, projectId, body, key);
    } catch (error) {
      if (!(error instanceof ApiRequestError) || error.code !== "NETWORK_ERROR" || id !== evidenceRequest) throw error;
      result = await requestPriceAdjustment(tenantId, projectId, body, key);
    }
    if (id === evidenceRequest) {
      submission.value = result;
      approvalId.value = result.approval_id;
    }
  } catch (error) {
    if (id !== evidenceRequest) return;
    errorMessage.value = formatApiErrorMessage(error, "申请提交失败，请核对申请状态后重试");
    if (error instanceof ApiRequestError && error.code === "DISPOSITION_APPROVAL_PENDING") {
      const existing = error.details?.approval_id;
      if (typeof existing === "string") approvalId.value = existing;
    }
  } finally {
    if (id === evidenceRequest) submitting.value = false;
  }
}

async function openDeal(dealNo: string) {
  const { tenantId, projectId } = scope;
  if (!tenantId || !projectId) return;
  const id = ++dealRequest;
  try {
    const result = await getDispositionDeal(tenantId, projectId, dealNo);
    if (id === dealRequest) {
      deal.value = result;
      dealOpen.value = true;
    }
  } catch (error) {
    if (id === dealRequest) errorMessage.value = formatApiErrorMessage(error, "拍卖记录加载失败");
  }
}

async function askPolicy() {
  const { tenantId, projectId } = scope;
  if (!tenantId || !projectId || !evidence.value || loadingPolicy.value) return;
  const id = evidenceRequest;
  loadingPolicy.value = true;
  policyMessage.value = "";
  policyOptions.value = [];
  try {
    const bases = await listKnowledgeBases(tenantId, projectId);
    if (id !== evidenceRequest) return;
    const kb = bases.items.find((item) => item.id === scope.activeKnowledgeBaseId) ?? bases.items[0];
    if (!kb) {
      policyMessage.value = "当前项目暂无可查询的知识库。";
      return;
    }
    const result = await queryKnowledgeBase(tenantId, projectId, kb.id, {
      question: "拍卖车辆保留价调整有哪些条件和审批要求？请引用具体条款。",
      answer_mode: "strict_kb", top_k: 5,
    });
    if (id !== evidenceRequest) return;
    policyOptions.value = result.citations.flatMap((citation) => {
      if (!citation.chunk_id || citation.source_state !== "active") return [];
      const { document_id, version_id, chunk_id, display_name, version_no } = citation;
      return [{ document_id, version_id, chunk_id, display_name, version_no }];
    });
    if (!policyOptions.value.length) policyMessage.value = "当前知识库未找到可核对的调价制度。";
  } catch (error) {
    if (id === evidenceRequest) policyMessage.value = formatApiErrorMessage(error, "制度查询暂不可用，可按车辆和成交证据填写申请。");
  } finally {
    if (id === evidenceRequest) loadingPolicy.value = false;
  }
}

function openApproval() {
  void router.push({ path: "/agent", query: { approval: approvalId.value } });
}

function openBatch() {
  const current = list.value?.coverage.batch;
  Object.assign(batch, {
    batch_ref: "", inventory_as_of: current?.inventory_as_of ?? "",
    deals_from: current?.deals_from ?? "", deals_through: current?.deals_through ?? "",
    synced_at: new Date(Date.now() + 8 * 60 * 60 * 1000).toISOString().slice(0, 16),
  });
  batchError.value = "";
  batchOpen.value = true;
}

async function saveBatch() {
  const { tenantId, projectId } = scope;
  if (!tenantId || !projectId || !batchValid.value || savingBatch.value) return;
  const sameProject = () => tenantId === scope.tenantId && projectId === scope.projectId;
  savingBatch.value = true;
  batchError.value = "";
  try {
    await confirmDispositionBatch(tenantId, projectId, {
      ...batch, batch_ref: batch.batch_ref.trim(), synced_at: `${batch.synced_at}:00+08:00`,
    });
    if (sameProject()) {
      batchOpen.value = false;
      refresh();
    }
  } catch (error) {
    if (sameProject()) batchError.value = formatApiErrorMessage(error, "请核对日期覆盖与同步时间");
  } finally {
    if (sameProject()) savingBatch.value = false;
  }
}

watch(() => [scope.tenantId, scope.projectId], () => {
  ++listRequest;
  ++evidenceRequest;
  ++dealRequest;
  list.value = null;
  evidence.value = null;
  deal.value = null;
  selectedVin.value = "";
  search.value = "";
  region.value = "";
  status.value = "";
  loadingList.value = false;
  loadingEvidence.value = false;
  savingBatch.value = false;
  batchOpen.value = false;
  dealOpen.value = false;
  errorMessage.value = "";
  resetDraft();
  searchCandidates();
}, { immediate: true });

watch(() => route.query.vin, (vin) => {
  if (typeof vin === "string" && vin.trim()) {
    void router.replace({ path: route.path, query: { ...route.query, vin: undefined } });
    void selectVehicle(vin.trim());
  }
}, { immediate: true });

watch(() => route.query.deal, (dealNo) => {
  if (typeof dealNo === "string" && dealNo.trim()) {
    void router.replace({ path: route.path, query: { ...route.query, deal: undefined } });
    void openDeal(dealNo.trim());
  }
}, { immediate: true });
</script>

<style scoped>
.filters { display: grid; grid-template-columns: minmax(150px, 2fr) 1fr 1fr auto; gap: 8px; }
.source-line, .cell-note { color: var(--el-text-color-secondary); font-size: 13px; }
.cell-note { display: block; }
.pager, .vehicle-title, .submission-result { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; margin-top: 12px; }
.vehicle-title { margin: 0 0 12px; }
.deal-group, .price-draft { margin-top: 18px; }
.price-draft { max-width: 620px; }
.draft-actions { margin-bottom: 10px; }
.policy-options { padding-left: 20px; }
.price-helpers, .price-preview { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 8px; width: 100%; }
.price-chip {
  appearance: none;
  border: 1px solid var(--am-border);
  background: var(--am-surface-muted);
  color: var(--am-text);
  border-radius: 999px;
  padding: 2px 10px;
  font-size: 12px;
  cursor: pointer;
}
.price-chip:hover { border-color: #93c5fd; color: var(--am-primary); }
.price-preview { font-size: 12px; color: var(--am-text-muted); }
@media (max-width: 620px) {
  .filters { grid-template-columns: 1fr 1fr; }
}
</style>
