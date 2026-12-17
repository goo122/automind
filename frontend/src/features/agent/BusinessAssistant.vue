<template>
  <main class="assistant">
    <ModuleHubBar hub="ai" />
    <PageHeader title="跨模块汽车业务助手" description="输入业务目标，助手会核对数据并安排后续任务。申请和报告均需单独确认。" />
    <el-alert
      v-if="inbox.error"
      :title="inbox.error"
      type="warning"
      show-icon
      :closable="false"
      class="mb-3"
    />
    <div class="assistant-grid">
      <div class="assistant-main">
        <SectionCard title="本次目标">
          <div v-if="memory" class="memory" data-testid="task-memory">
            <strong>当前任务 · 15 分钟内可追问</strong>
            <el-tag v-if="memory.vin">{{ memory.vin }}</el-tag>
            <el-tag v-if="memory.pending">补充 VIN 后查询{{ memory.pending }}</el-tag>
            <el-tag v-if="memory.period">{{ memory.period }}经营分析</el-tag>
            <el-button v-if="memory.inventory" link type="primary" :disabled="busy"
              @click="$router.push({ path: '/vehicle-disposition', query: { workflow: memory.inventory } })">恢复库存任务</el-button>
            <el-button link :disabled="busy" @click="forget">清除记忆</el-button>
            <div class="hints">
              <el-button v-if="memory.vin" plain round size="small" :disabled="busy" @click="start('再查这辆车的理赔记录')">再查理赔</el-button>
              <el-button v-if="memory.vin" plain round size="small" :disabled="busy" @click="start('再查这辆车的交割状态')">再查交割</el-button>
              <el-button v-if="memory.inventory" plain round size="small" :disabled="busy" @click="start('只看SOH低于85%的车辆')">只看低 SOH</el-button>
              <el-button v-if="memory.period" plain round size="small" :disabled="busy"
                @click="start(memory.period === '本月' ? '改为近30天' : '改为本月')">切换分析周期</el-button>
            </div>
          </div>
          <div class="examples">
            <el-button v-for="item in examples" :key="item.name" round plain size="small" :disabled="busy"
              @click="start(item.text)">{{ item.name }}</el-button>
          </div>
          <el-input v-model="goal" type="textarea" :rows="3" maxlength="300" show-word-limit
            aria-label="业务目标" :disabled="busy" @input="clear"
            placeholder="例如，检查本月经营情况，分析积压车辆，制定处置方案并准备经营周报" />
          <div class="actions">
            <el-button type="primary" :loading="planning" :disabled="goal.trim().length < 2 || saving"
              @click="start(goal)">规划并执行查询</el-button>
            <span class="action-hint">经营分析默认近 30 天，库存默认满 30 天，报告默认最近完整周。</span>
          </div>
        </SectionCard>
        <el-alert v-if="error" :title="error" type="warning" show-icon @close="error = ''" />
        <el-alert v-if="recovery" :title="recovery" type="info" show-icon @close="recovery = ''" />
        <section v-if="plan && scope.tenantId && scope.projectId && scope.user" data-testid="business-plan" class="plan-section">
          <div class="plan-head">
            <h2>任务计划 · {{ plan.steps.length }} 步</h2>
            <p v-if="resolvedGoal && resolvedGoal !== goal" class="plan-resolved">本轮按「{{ resolvedGoal }}」执行</p>
          </div>
          <article v-for="(step, index) in plan.steps" :key="step.module" class="plan-step-card">
            <header><b>{{ index + 1 }}</b><strong>{{ labels[step.module] }}</strong></header>
            <p>{{ step.detail }}</p>
            <p v-if="suggestion(step)" class="advice" data-testid="case-advice">
              同类经验 · {{ suggestion(step)?.method }}（{{ suggestion(step)?.samples }} 次办结，均分 {{ suggestion(step)?.score }}/5）
            </p>
            <InventoryTask v-if="step.module === 'inventory' && step.instruction"
              :tenant="scope.tenantId" :project="scope.projectId" :user="scope.user.id"
              :goal="step.instruction" vin="" :can-request="false" @started="remember({ inventory: $event, vin: undefined })"
              @resolved="selectVehicle" />
            <VehiclePlanner v-if="step.module === 'vehicle' && step.instruction && (!step.from_inventory || selectedVin)"
              :tenant="scope.tenantId" :project="scope.projectId"
              :instruction="step.from_inventory ? selectedVin + ' ' + step.instruction : step.instruction"
              @verified="remember({ vin: $event })" />
            <template v-if="step.proposal">
              <el-button v-if="!generated" type="primary" plain :loading="saving"
                @click="save(step.proposal)">确认生成报告草稿</el-button>
              <el-button v-else link type="primary" @click="$router.push('/reports')">草稿已生成，前往经营报告</el-button>
            </template>
          </article>
        </section>
        <SectionCard title="长期记忆与团队经验" subtitle="近 180 天评分 ≥ 4 分的已验证方法优先推荐，请结合证据核实">
          <template v-if="inbox.data?.memory">
            <details v-for="entry in inbox.data.memory.recommendations" :key="entry.method">
              <summary>{{ topics[entry.topic] }} · {{ entry.method }} · {{ entry.score }}/5</summary>
              <p>已评价 {{ entry.samples }} 次，其中按时办结 {{ entry.timely }} 次。</p>
              <p v-for="source in entry.references" :key="source.key + ':' + source.version">
                {{ source.label }} · 版本 {{ source.version }} · {{ formatDateTime(source.finished) }} · {{ source.rating }} 分
              </p>
            </details>
            <small v-if="!inbox.data.memory.recommendations.length" class="muted-empty">当前业务线暂无满足条件的经验，仍按现有流程办理。</small>
            <details data-testid="personal-history">
              <summary>我的办结记录 · 最近 {{ inbox.data.memory.history.length }} 项</summary>
              <p v-for="item in inbox.data.memory.history" :key="item.key + ':' + item.version">
                {{ item.label }} · {{ formatDateTime(item.finished) }} · {{ item.timely ? "按时" : "超时" }}
                · {{ item.rating ? item.rating + " 分" : "未评价" }} {{ item.method }}
              </p>
              <small>仅展示当前权限范围内最近 10 项。清除本轮记忆不会删除办结档案。</small>
            </details>
          </template>
          <small v-else class="muted-empty">
            {{ inbox.error ? "暂未同步办结记录，请稍后刷新" : "正在读取办结记录..." }}
          </small>
        </SectionCard>
      </div>

      <div class="assistant-side">
        <SectionCard title="主动业务巡检" :badge="alerts.length">
          <template #extra>
            <el-button size="small" :loading="inbox.loading" @click="inbox.refresh()">立即巡检</el-button>
            <el-button link type="primary" size="small" @click="$router.push('/inbox')">全部待办</el-button>
          </template>

          <div class="patrol-meta" data-testid="patrol">
            <span>页面可见时每分钟巡检</span>
            <span v-if="inbox.data">· 最近 {{ formatDateTime(inbox.data.scanned_at) }}</span>
          </div>

          <small v-if="!inbox.data" class="muted-empty">
            {{ inbox.error ? "待办巡检暂未就绪，请点击「立即巡检」重试" : "正在同步巡检数据..." }}
          </small>
          <template v-else>
            <small v-if="alerts.length === 0" class="muted-empty">
              当前暂无异常待跟进，成交率或理赔波动达到阈值时将自动提醒。
            </small>
            <article
              v-for="row in alerts.slice(0, 6)"
              :key="row.key"
              class="patrol-item"
              :class="{ 'patrol-item--overdue': row.stage === 'overdue', 'patrol-item--high': row.high || row.stage === 'verify' }"
            >
              <header>
                <el-tag size="small" :type="row.stage === 'verify' ? 'warning' : row.high ? 'danger' : 'info'">
                  {{ row.stage === 'verify' ? '待核实' : row.stage === 'overdue' ? '逾期' : row.high ? '优先' : '跟进' }}
                </el-tag>
                <strong>{{ row.title }}</strong>
                <span class="patrol-ref">{{ row.reference }} · {{ row.owner }}</span>
                <el-tag v-if="row.deadline" size="small" :type="row.level === 2 ? 'danger' : 'warning'">
                  P{{ row.priority }} · {{ row.level === 2 ? '升级督办' : row.level ? '临期催办' : '处理期限' }} {{ formatDateTime(row.deadline) }}
                </el-tag>
              </header>
              <p>{{ row.reason }}</p>
              <p v-if="bestMethod(row.key)" class="advice">同类经验 · {{ bestMethod(row.key)?.method }}</p>
              <div class="patrol-actions">
                <el-button v-if="row.mine && row.assignment !== 'accepted'" link type="primary" size="small"
                  :disabled="inbox.loading" @click="inbox.refresh(row, 'accept')">接单</el-button>
                <el-button v-if="row.can_review" link type="primary" size="small" :disabled="inbox.loading"
                  @click="inbox.refresh(row, 'review')">转交管理员</el-button>
                <el-button v-if="row.key.startsWith('vehicle:') && row.link" link type="primary" size="small"
                  @click="$router.push({ path: '/vehicle-disposition', query: { vin: row.link } })">核对车辆与定价依据</el-button>
                <el-button v-if="row.key.startsWith('delivery:') && row.link" link type="primary" size="small"
                  @click="$router.push({ path: '/delivery', query: { deal: row.link } })">核对交割进度</el-button>
                <el-button v-if="row.key.startsWith('patrol:')" link type="primary" size="small"
                  @click="$router.push('/insights')">查看趋势和归因线索</el-button>
                <el-button v-if="row.actionable && !row.seen" link size="small" :disabled="inbox.loading"
                  @click="inbox.refresh(row)">标记已知悉</el-button>
              </div>
            </article>
          </template>
        </SectionCard>

        <InventoryGoal v-if="scope.can(PERM_PROJECT_DISPOSITION_READ)" ref="inventoryGoal" :key="scope.scopeEpoch" :busy="busy"
          @inspect="start('分析库存满30天的车辆，核对成交和定价制度')" />
      </div>
    </div>
  </main>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { explicitVehicle, followUp, lifetime, restoreMemory, type TaskMemory } from "./taskMemory";
import { coordinateBusiness, type BusinessPlan } from "@/api/agent";
import { isTransientReadError } from "@/api/client";
import { generateReport } from "@/api/analytics";
import ModuleHubBar from "@/components/ModuleHubBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import SectionCard from "@/components/SectionCard.vue";
import { useScopeStore } from "@/stores/scope";
import { useInboxStore } from "@/stores/inbox";
import { formatDateTime } from "@/utils/format";
import { formatApiErrorMessage } from "@/utils/errors";
import InventoryTask from "../disposition/InventoryTask.vue";
import VehiclePlanner from "./VehiclePlanner.vue";
import InventoryGoal from "./InventoryGoal.vue";
import { PERM_PROJECT_DISPOSITION_READ } from "@/utils/permissions";

const scope = useScopeStore();
const route = useRoute();
const router = useRouter();
const inventoryGoal = ref<InstanceType<typeof InventoryGoal>>();
const inbox = useInboxStore();
const topics: Record<string, string> = {
  vehicle: "库存处置", delivery: "交割", order: "售后工单", claim: "理赔补件",
  "patrol:rate": "成交率", "patrol:claims": "理赔金额",
};
function bestMethod(key: string) {
  const topic = key.startsWith("patrol:") ? key : key.split(":")[0];
  return inbox.data?.memory?.recommendations.find(entry => entry.topic === topic);
}
function suggestion(step: BusinessPlan["steps"][number]) {
  if (step.module === "inventory" && step.instruction) return bestMethod("vehicle");
  if (step.module === "diagnosis" && step.detail.startsWith("成交率下降")) return bestMethod("patrol:rate");
  if (step.module !== "vehicle" || !step.instruction) return;
  if (/交割/.test(step.instruction)) return bestMethod("delivery");
  if (/工单/.test(step.instruction)) return bestMethod("order");
  if (/调价|底价|保留价/.test(step.instruction)) return bestMethod("vehicle");
}
const alerts = computed(() => (inbox.data?.items ?? [])
  .filter(t => t.stage !== "done" && /^(patrol|vehicle|delivery|claim):/.test(t.key))
  .sort((a, b) => (b.level ?? 0) - (a.level ?? 0) || Number(a.seen) - Number(b.seen) || Number(b.high) - Number(a.high)
    || Number(b.key.startsWith("patrol:")) - Number(a.key.startsWith("patrol:"))));
const examples = [
  { name: "经营复盘与库存处置", text: "检查本月经营情况，排查成交率下降原因，分析积压车辆，制定处置方案并准备经营周报" },
  { name: "按成交率决定排查", text: "检查近30天成交率，如果成交率下降，分析库存满30天的车辆" },
  { name: "从库存追查理赔", text: "分析库存满30天的车辆，选车后查车况和理赔记录" },
  { name: "单车理赔与复检", text: "LSVAM2026E9000102 查理赔记录，若 SOH 低于 85%，申请电池检测工单，预算 1200 元" },
];
const labels = { sales: "拍卖成交", diagnosis: "变化核对", inventory: "库存处置", vehicle: "单车办理", report: "经营报告", clarify: "下一步" };
const goal = ref("");
const resolvedGoal = ref("");
const memory = ref<TaskMemory>();
const memoryKey = computed(() => ["assistant", scope.tenantId, scope.projectId, scope.user?.id].join("."));
let timer: number | undefined;
function showMemory(value?: TaskMemory) {
  window.clearTimeout(timer);
  memory.value = value;
  if (value) timer = window.setTimeout(forget, value.expires - Date.now());
}
function remember(update: Partial<TaskMemory>) {
  const value = { ...restoreMemory(memoryKey.value), ...update, expires: Date.now() + lifetime };
  if (!value.vin && !value.inventory && !value.period && !value.pending) {
    sessionStorage.removeItem(memoryKey.value);
    showMemory();
    return;
  }
  sessionStorage.setItem(memoryKey.value, JSON.stringify(value));
  showMemory(value);
}
function selectVehicle(vin: string) {
  selectedVin.value = vin;
  remember({ vin });
}
function forget() {
  sessionStorage.removeItem(memoryKey.value);
  showMemory();
  clear();
  goal.value = "";
}
onBeforeUnmount(() => window.clearTimeout(timer));
watch(memoryKey, key => showMemory(restoreMemory(key)), { immediate: true });
watch(() => scope.revocationBanner, message => { if (message) forget(); });
const selectedVin = ref("");
const plan = ref<BusinessPlan>();
const planning = ref(false);
const saving = ref(false);
const generated = ref(false);
const busy = computed(() => planning.value || saving.value);
const error = ref("");
const recovery = ref("");
let active = true;
onBeforeUnmount(() => { active = false; });
let requestId = "";

function clear() {
  recovery.value = "";
  plan.value = undefined;
  resolvedGoal.value = "";
  selectedVin.value = "";
  generated.value = false;
  requestId = "";
  error.value = "";
}

watch(() => scope.scopeEpoch, () => {
  clear();
  goal.value = "";
  planning.value = saving.value = false;
});

async function start(text: string) {
  const { tenantId, projectId, scopeEpoch } = scope;
  if (busy.value || !tenantId || !projectId) return;
  clear();
  goal.value = text.trim();
  const service = goal.value.replace(/\s/g, "").match(/^(?:在)?(?:未来|接下来)?(\d+)天内?[，,]?(?:将|把)?(?:(拍卖成交率|成交率|交割准时率)(?:达到|提升至|提高到|提升到|至少达到)|(理赔待补件量|待补件量)(?:降低|减少|压降|下降))(\d+)[%％](?:[，,。].*)?$/);
  if (service && inventoryGoal.value) {
    const metric = service[3] ? "claim" : service[2] === "交割准时率" ? "delivery" : "rate";
    inventoryGoal.value.prepare(Number(service[1]), Number(service[4]), metric);
    return;
  }
  const target = goal.value.replace(/\s/g, "").match(/^(?:在)?(?:未来|接下来)?(\d+)天内?[，,]?(?:将|把)?(?:积压车辆|积压库存|长库龄车辆|库存积压)(?:数量|台数)?(?:降低|减少|压降|下降)(\d+)[%％](?:[，,。].*)?$/);
  if (target && inventoryGoal.value) {
    inventoryGoal.value.prepare(Number(target[1]), Number(target[2]));
    return;
  }
  planning.value = true;
  try {
    const previous = restoreMemory(memoryKey.value);
    const instruction = await followUp(goal.value, previous, tenantId, projectId);
    if (!active || scopeEpoch !== scope.scopeEpoch) return;
    if (explicitVehicle.test(goal.value) || /库存|库龄|积压|压库|在拍|在库/.test(instruction)) {
      remember({ vin: undefined, inventory: undefined, pending: undefined });
    } else if (previous?.pending) {
      remember({ pending: undefined });
    }
    let result: BusinessPlan;
    try {
      result = await coordinateBusiness(tenantId, projectId, instruction);
    } catch (err) {
      if (!isTransientReadError(err)) throw err;
      recovery.value = "规划服务暂时不可用，正在重试本次查询。";
      await new Promise(resolve => setTimeout(resolve, 400));
      if (!active || scopeEpoch !== scope.scopeEpoch) return;
      result = await coordinateBusiness(tenantId, projectId, instruction);
      recovery.value = "已通过一次重试恢复任务规划。";
    }
    if (!active || scopeEpoch !== scope.scopeEpoch) return;
    if (result.steps.some(step => step.module === "vehicle" && !step.instruction)) {
      const query = instruction.match(/^(?:再|帮我|请)?(?:查|查询|看看|查一下)?(车况|交割|理赔)(?:记录|状态|情况)?[？?]?$/);
      if (query) remember({ pending: query[1] as TaskMemory["pending"] });
    }
    if (result.steps.some(step => step.module === "diagnosis")) {
      remember({ period: instruction.includes("本月") ? "本月" : "近30天" });
    }
    resolvedGoal.value = instruction;
    plan.value = result;
  } catch (err) {
    if (scopeEpoch === scope.scopeEpoch) {
      recovery.value = "";
      error.value = formatApiErrorMessage(err, "规划失败，请重新尝试。");
    }
  } finally {
    if (scopeEpoch === scope.scopeEpoch) planning.value = false;
  }
}

async function save(proposal: NonNullable<BusinessPlan["steps"][number]["proposal"]>) {
  const { tenantId, projectId, scopeEpoch } = scope;
  if (busy.value || generated.value || !tenantId || !projectId) return;
  saving.value = true;
  error.value = "";
  try {
    requestId ||= crypto.randomUUID();
    await generateReport(tenantId, projectId, { ...proposal, request_id: requestId });
    if (scopeEpoch === scope.scopeEpoch) generated.value = true;
  } catch (err) {
    if (scopeEpoch === scope.scopeEpoch) error.value = formatApiErrorMessage(err, "请核对报告列表后重试。");
  } finally {
    if (scopeEpoch === scope.scopeEpoch) saving.value = false;
  }
}

async function consumeGoalQuery(): Promise<void> {
  const q = route.query.goal;
  if (typeof q !== "string" || !q.trim()) return;
  const text = q.trim();
  await router.replace({ path: "/assistant" });
  void start(text);
}

onMounted(() => {
  void consumeGoalQuery();
});

watch(
  () => route.query.goal,
  () => {
    void consumeGoalQuery();
  },
);
</script>

<style scoped>
.assistant { max-width: 1400px; width: 100%; margin: 0 auto; display: flex; flex-direction: column; min-width: 0; }
.assistant-grid { display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(350px, 1fr); gap: 16px; align-items: start; }
.assistant-main, .assistant-side { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.examples, .actions, header { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 10px; }
.examples { margin-bottom: 12px; }
.advice { background: var(--am-primary-soft); border: 1px solid #dbeafe; color: #1e40af; padding: 8px 12px; border-radius: 9px; font-size: 13px; }
summary { cursor: pointer; padding: 8px 0; font-weight: 600; font-size: 13px; color: var(--am-text-strong); }
.memory { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; background: var(--am-gradient-hero); border: 1px solid #dbeafe; padding: 12px 14px; margin-bottom: 14px; border-radius: 12px; }
.hints { display: flex; flex-wrap: wrap; gap: 6px; width: 100%; }
.hints button, .examples button { margin: 0; }
.actions { margin-top: 12px; }
.action-hint { font-size: 12px; color: var(--am-text-muted); }
.muted-empty { display: block; color: var(--am-text-muted); font-size: 13px; line-height: 1.6; }
.patrol-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 12px; color: var(--am-text-muted); margin-bottom: 10px; }
.patrol-item { padding: 13px 14px; background: var(--am-surface-muted); border: 1px solid var(--am-border); border-left: 3px solid var(--am-primary); border-radius: 10px; margin-top: 10px; transition: border-color 0.15s ease, box-shadow 0.15s ease; }
.patrol-item:hover { box-shadow: var(--am-shadow-xs); }
.patrol-item--high { border-left-color: var(--am-warning); }
.patrol-item--overdue { border-left-color: var(--am-danger); background: #fffafa; }
.patrol-ref { font-size: 12px; color: var(--am-text-muted); }
.patrol-actions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
.actions span, p { color: var(--am-text-muted); line-height: 1.65; }
.plan-section { display: flex; flex-direction: column; gap: 10px; }
.plan-head { display: flex; align-items: baseline; justify-content: space-between; flex-wrap: wrap; gap: 8px; }
.plan-resolved { margin: 0; font-size: 12.5px; color: var(--am-primary); }
h2 { font-size: 17px; font-weight: 700; color: var(--am-text-strong); margin: 4px 0 6px; }
.plan-step-card { padding: 16px 18px; background: var(--am-surface); border: 1px solid var(--am-border); border-left: 3px solid var(--am-primary); border-radius: 13px; box-shadow: var(--am-shadow-card); }
b { background: var(--am-gradient-brand); color: #ffffff; border-radius: 50%; width: 26px; height: 26px; line-height: 26px; text-align: center; font-size: 12.5px; font-weight: 700; display: inline-block; }
p { margin: 8px 0; }
@media (max-width: 1120px) {
  .assistant-grid { grid-template-columns: 1fr; }
}
</style>
