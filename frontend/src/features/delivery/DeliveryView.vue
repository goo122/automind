<template>
  <div>
    <ModuleHubBar hub="operations" />
    <PageHeader title="交割台账" description="按成交单核对到账和材料。截止日按北京时间计算，逾期单优先显示。">
      <template #actions><el-button @click="load(offset)">刷新</el-button></template>
    </PageHeader>
    <el-alert v-if="error" :title="error" type="error" class="mb-4" @close="error = ''" />
    <SectionCard title="交割待办" :loading="loading">
      <div class="view-pills">
        <button
          v-for="(label, key) in filters"
          :key="key"
          type="button"
          class="view-pill"
          :class="{ active: view === key }"
          @click="selectView(key)"
        >
          {{ label }}
        </button>
      </div>
      <form class="tools" @submit.prevent="load(0)">
        <el-input v-model="search" placeholder="成交单号、VIN 或责任人" clearable maxlength="100" @clear="load(0)" />
        <el-select v-model="view" aria-label="筛选待办" @change="load(0)">
          <el-option v-for="(label, key) in filters" :key="key" :label="label" :value="key" />
        </el-select>
        <el-button type="primary" native-type="submit">查询</el-button>
      </form>
      <div class="references">
        <span>项目制度节选</span>
        <PolicyReferenceButton v-for="policy in ledger?.policies" :key="policy.chunk_id" :reference="policy" />
        <span v-if="ledger && !ledger.policies.length">暂无已发布的交割手册或过户材料清单，请核实适用制度。</span>
      </div>
      <el-table :data="ledger?.items ?? []" empty-text="没有符合条件的成交单" data-testid="delivery-list">
        <el-table-column label="成交单 / 车辆" min-width="220">
          <template #default="{ row }">
            <strong>{{ row.deal_no }}</strong>
            <div>{{ row.vehicle }}</div>
            <div class="muted">{{ row.vin }}</div>
          </template>
        </el-table-column>
        <el-table-column label="应收 / 已收" min-width="140">
          <template #default="{ row }">
            {{ formatYuanExact(row.amount) }}
            <div class="muted">{{ row.paid === null ? '待核实' : formatYuanExact(row.paid) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="办理进度" min-width="155">
          <template #default="{ row }">
            {{ stageName(row) }}
            <div class="muted">{{ materialSummary(row) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="截止日" min-width="130">
          <template #default="{ row }">
            <div>{{ row.due_date ?? '待确认' }}</div>
            <el-tag v-if="row.overdue" type="danger">已逾期</el-tag>
            <el-tag v-else-if="!row.finished_at && row.due_date === ledger?.today" type="warning">今日到期</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="责任人" min-width="120">
          <template #default="{ row }">{{ row.owner_name ?? '待认领' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="100" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="open(row)">{{ row.finished_at ? '查看' : row.revision ? '办理' : '核实登记' }}</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="offset || ledger?.has_more" class="mt-4">
        <el-button :disabled="!offset" @click="load(offset - 30)">上一页</el-button>
        <el-button :disabled="!ledger?.has_more" @click="load(offset + 30)">下一页</el-button>
      </div>
    </SectionCard>
    <el-dialog :model-value="!!selected" width="min(760px,96vw)" title="交割核验"
      :close-on-click-modal="false" @close="selected = null">
      <template v-if="selected">
        <strong>{{ selected.deal_no }} · {{ selected.vehicle }}</strong>
        <p>{{ selected.vin }} · {{ selected.deal_date }} 成交 · 应收 {{ formatYuanExact(selected.amount) }}</p>
        <VehicleQuickLinks :vin="selected.vin" :deal-no="selected.deal_no" current="delivery" />
        <p v-if="selected.finished_at">交割完成于 {{ formatDateTime(selected.finished_at) }}</p>
        <p v-else-if="!selected.revision">首次保存后由你负责。请核对实际交割状态和所需材料，历史交割天数为 {{ selected.delivery_days ?? '未知' }}。</p>
        <el-form label-position="top" :disabled="!!selected.finished_at || saving">
          <div class="fields">
            <el-form-item label="交割截止日">
              <el-input v-model="due" type="date" aria-label="交割截止日" :min="selected.deal_date" />
              <div v-if="!selected.finished_at" class="field-helpers">
                <button type="button" class="helper-chip" @click="setDueOffset(3)">+3天</button>
                <button type="button" class="helper-chip" @click="setDueOffset(5)">+5天</button>
                <button type="button" class="helper-chip" @click="setDueOffset(7)">+7天</button>
              </div>
            </el-form-item>
            <el-form-item label="累计已收（元）">
              <el-input v-model="paid" inputmode="decimal" placeholder="按到账记录填写" />
              <div v-if="!selected.finished_at && selected.amount" class="field-helpers">
                <button type="button" class="helper-chip" @click="fillFullPaid">按应收全额填充</button>
              </div>
            </el-form-item>
            <el-form-item label="收款凭证编号">
              <el-input v-model="paymentRef" maxlength="100" placeholder="有收款时必填" />
            </el-form-item>
          </div>
          <p v-if="balance !== null">待收 {{ formatYuanExact(balance) }}</p>
          <h3>材料核验</h3>
          <p v-if="!selected.finished_at">按项目制度逐项添加。已核验材料须填档案编号，首次保存后保留材料名称。</p>
          <div v-for="(item,index) in materials" :key="index" class="material">
            <el-input v-model="item.name" :disabled="index < selected.materials.length || saving"
              maxlength="60" placeholder="材料名称" />
            <el-select v-model="item.status" aria-label="材料状态">
              <el-option label="待核验" value="pending" />
              <el-option label="缺件" value="missing" />
              <el-option label="已核验" value="verified" />
            </el-select>
            <el-input v-model="item.reference" maxlength="100" placeholder="档案编号或补件备注" />
            <el-button v-if="index >= selected.materials.length" link type="danger" @click="materials.splice(index,1)">移除</el-button>
          </div>
          <div v-if="!selected.finished_at" class="references">
            <el-button :disabled="materials.length >= 30" @click="add('')">添加材料</el-button>
            <el-button :disabled="materials.length >= 30" @click="applyMaterialPack(basicPack)">套用基础过户包 (5项)</el-button>
            <el-button :disabled="materials.length >= 30" @click="applyMaterialPack(common)">套用全套标准材料 (9项)</el-button>
            <el-select placeholder="从常用材料添加" model-value="" :disabled="materials.length >= 30" @change="add">
              <el-option v-for="name in common" :key="name" :value="name" :label="name" :disabled="materials.some(m => m.name === name)" />
            </el-select>
          </div>
        </el-form>
        <el-alert v-if="saveError" :title="saveError" type="error" @close="saveError = ''" />
        <p v-if="!selected.finished_at" class="muted">{{ hint || (ready ? '款项和材料已齐，确认实际交割后可办结。办结后记录锁定。' : '仍有待收款项或待核验材料，可先保存进度。') }}</p>
      </template>
      <template #footer>
        <el-button v-if="selected && !selected.finished_at" plain @click="copyFollowup">复制催办/补件清单</el-button>
        <el-button @click="selected = null">关闭</el-button>
        <template v-if="selected && !selected.finished_at">
          <el-button :disabled="!!hint || saving" @click="save(false)">保存进度</el-button>
          <el-button type="primary" :disabled="!ready || saving" @click="save(true)">确认交割完成</el-button>
        </template>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { listDeliveries, updateDelivery, type DeliveryList, type DeliveryItem } from "@/api/delivery";
import ModuleHubBar from "@/components/ModuleHubBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import SectionCard from "@/components/SectionCard.vue";
import VehicleQuickLinks from "@/components/VehicleQuickLinks.vue";
import PolicyReferenceButton from "@/features/disposition/PolicyReferenceButton.vue";
import { useScopeStore } from "@/stores/scope";
import { useInboxLink } from "@/features/workspace/inboxLink";
import { formatApiErrorMessage } from "@/utils/errors";
import { formatDateTime, formatYuanExact, shiftIsoDate } from "@/utils/format";

const filters = { all: "全部成交", overdue: "已逾期", today: "今日到期", untracked: "待核实",
  unpaid: "待收款", missing: "缺件或待核验", ready: "待交割", finished: "已交割" };
const basicPack = ["交割确认函", "机动车登记证书原件", "机动车行驶证正副本",
  "买方身份证明或营业执照", "二手车销售统一发票"];
const common = ["交割确认函", "经办人身份证原件", "机动车登记证书原件", "机动车行驶证正副本",
  "买方身份证明或营业执照", "二手车销售统一发票", "交强险有效保单副本", "购置税完税或免税证明", "面签记录"];
const scope = useScopeStore();
const ledger = ref<DeliveryList>();
const selected = ref<DeliveryItem | null>(null);
const search = ref("");
let incomingDeal = useInboxLink("deal");
let incomingVin = useInboxLink("vin");
let incomingQ = useInboxLink("q");
const view = ref("all");
const offset = ref(0);
const loading = ref(false);
const saving = ref(false);
const error = ref("");
const saveError = ref("");
const due = ref("");
const paid = ref("");
const paymentRef = ref("");
const materials = ref<DeliveryItem["materials"]>([]);
let request = 0;

function stageName(row: DeliveryItem) {
  return row.stage === "documents" ? "待核验材料" : filters[row.stage];
}

function materialSummary(row: DeliveryItem) {
  if (!row.revision) return "待确认材料清单";
  const missing = row.materials.filter(item => item.status === "missing");
  const pending = row.materials.filter(item => item.status === "pending");
  return missing.length || pending.length ? '缺件 ' + missing.length + ' · 待核验 ' + pending.length : "已全部核验";
}

const balance = computed(() => {
  if (!selected.value?.amount || !/^\d{1,10}(\.\d{1,2})?$/.test(paid.value.trim())) return null;
  return (Math.round(Number(selected.value.amount) * 100) - Math.round(Number(paid.value) * 100)) / 100;
});
const hint = computed(() => {
  if (!selected.value) return "";
  if (Number(selected.value.amount) <= 0) return "请先核实成交价。";
  if (!due.value || due.value < selected.value.deal_date) return "请填写不早于成交日的截止日。";
  if (balance.value === null || balance.value < 0) return "请核对已收金额，最多保留两位小数。";
  if (Number(paid.value) > 0 && !paymentRef.value.trim()) return "请填写收款凭证编号。";
  const names = materials.value.map(item => item.name.trim().toLowerCase());
  if (!names.length || names.includes("") || new Set(names).size !== names.length) return "请填写完整且不重复的材料清单。";
  if (materials.value.some(item => item.status === "verified" && !item.reference.trim())) return "请为已核验材料填写档案编号。";
  return "";
});
const ready = computed(() => !hint.value && balance.value === 0 && materials.value.every(item => item.status === "verified"));

function add(name: string) {
  materials.value.push({ name, status: "pending", reference: "" });
}

function selectView(key: string) {
  view.value = key;
  void load(0);
}

function setDueOffset(days: number) {
  if (!selected.value) return;
  due.value = shiftIsoDate(selected.value.deal_date, days);
}

function fillFullPaid() {
  if (!selected.value?.amount) return;
  paid.value = String(selected.value.amount);
}

function applyMaterialPack(pack: readonly string[]) {
  const existing = new Set(materials.value.map((m) => m.name.trim().toLowerCase()));
  for (const name of pack) {
    if (materials.value.length >= 30) break;
    if (!existing.has(name.toLowerCase())) {
      materials.value.push({ name, status: "pending", reference: "" });
      existing.add(name.toLowerCase());
    }
  }
}

async function copyFollowup() {
  const row = selected.value;
  if (!row) return;
  const todoItems = materials.value.filter((m) => m.status !== "verified" && m.name.trim());
  const lines = [
    `【交割跟进提醒】成交单号：${row.deal_no}`,
    `车辆信息：${row.vehicle}（VIN：${row.vin}）`,
    `交割截止日：${due.value || row.due_date || "待登记"}`,
  ];
  if (balance.value !== null && balance.value > 0) {
    lines.push(`待收尾款：${formatYuanExact(balance.value)}`);
  } else if (!paid.value && row.amount) {
    lines.push(`应收金额：${formatYuanExact(row.amount)}（待核实到账）`);
  }
  if (todoItems.length > 0) {
    lines.push(
      `待补/待核验材料（${todoItems.length}项）：${todoItems
        .map((m) => `${m.name}[${m.status === "missing" ? "缺件" : "待核验"}]`)
        .join("、")}`,
    );
  }
  try {
    await navigator.clipboard.writeText(lines.join("\n"));
    ElMessage.success("已复制催办清单，可直接发送给经办人");
  } catch {
    ElMessage.warning("复制失败，请手动复制单据信息");
  }
}

function open(row: DeliveryItem) {
  selected.value = row;
  due.value = row.due_date ?? "";
  paid.value = row.paid ?? "";
  paymentRef.value = row.payment_ref ?? "";
  materials.value = row.materials.map(item => ({ ...item }));
  saveError.value = "";
}

async function load(start: number) {
  const id = ++request;
  const { tenantId, projectId } = scope;
  if (!tenantId || !projectId) return;
  loading.value = true;
  error.value = "";
  try {
    const result = await listDeliveries(tenantId, projectId, { view: view.value, search: search.value, offset: start });
    if (id !== request) return;
    ledger.value = result;
    if (incomingDeal) {
      const match = result.items.find(row => row.deal_no === incomingDeal);
      incomingDeal = "";
      if (match) open(match);
      else error.value = "未找到对应的成交单，请刷新待办。";
    }
    offset.value = start;
  } catch (err) {
    if (id === request) {
      ledger.value = undefined;
      error.value = formatApiErrorMessage(err, "交割台账加载失败");
    }
  } finally {
    if (id === request) loading.value = false;
  }
}

async function save(finish: boolean) {
  const { tenantId, projectId, scopeEpoch } = scope;
  const row = selected.value;
  if (!tenantId || !projectId || !row?.amount || saving.value || hint.value || (finish && !ready.value)) return;
  saving.value = true;
  try {
    await updateDelivery(tenantId, projectId, row.id, {
      revision: row.revision, vin: row.vin, amount: row.amount, paid: paid.value.trim(),
      payment_ref: paymentRef.value.trim(), due_date: due.value, materials: materials.value, finish,
    });
    if (scopeEpoch !== scope.scopeEpoch) return;
    if (selected.value === row) selected.value = null;
    ElMessage.success(finish ? "交割已完成" : "交割进度已保存");
    await load(0);
  } catch (err) {
    if (selected.value === row) saveError.value = formatApiErrorMessage(err, "保存失败，请核对台账后重试。");
  } finally {
    if (scopeEpoch === scope.scopeEpoch) saving.value = false;
  }
}

watch(() => scope.scopeEpoch, (_, previous) => {
  if (previous !== undefined) {
    incomingDeal = "";
    incomingVin = "";
    incomingQ = "";
  }
  selected.value = null;
  ledger.value = undefined;
  materials.value = [];
  view.value = "all";
  search.value = incomingDeal || incomingVin || incomingQ;
  incomingVin = "";
  incomingQ = "";
  saving.value = false;
  void load(0);
}, { immediate: true });
</script>

<style scoped>
.view-pills { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
.view-pill, .helper-chip {
  appearance: none;
  border: 1px solid var(--am-border);
  background: var(--am-surface-muted);
  color: var(--am-text);
  border-radius: 999px;
  padding: 4px 12px;
  font-size: 12px;
  cursor: pointer;
}
.view-pill:hover, .helper-chip:hover { border-color: #93c5fd; color: var(--am-primary); }
.view-pill.active { border-color: var(--am-primary); background: var(--am-primary); color: #fff; font-weight: 600; }
.field-helpers { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
.helper-chip { padding: 2px 9px; }
.tools, .references, .material { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-bottom: 14px; }
.tools .el-input { max-width: 300px; }
.el-select { max-width: 180px; }
.references, .muted { color: var(--el-text-color-secondary); font-size: 13px; }
.fields { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); gap: 12px; }
.material .el-input { flex: 1; min-width: 150px; }
.material .el-select { width: 105px; }
@media (max-width: 600px) { .fields { grid-template-columns: 1fr; gap: 0; } }
</style>
