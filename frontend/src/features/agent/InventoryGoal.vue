<template>
  <SectionCard title="多目标协同与资源分配" data-testid="inventory-goal">
    <div ref="intro" class="overview" data-testid="goal-allocation">
      <strong>执行中 {{ running.length }} 项</strong>
      <span>已分派 {{ assigned }} 项</span>
      <el-tag size="small" :type="unassigned ? 'warning' : 'info'">待分派 {{ unassigned }} 项</el-tag>
      <el-button class="refresh-dispatch-btn" link type="primary" size="small" :loading="inbox.loading" :disabled="saving" @click="inbox.refresh()">刷新分派</el-button>
    </div>
    <details class="rule-details">
      <summary>查看分派与复查规则</summary>
      <p>每人同时跟进一个异常目标，优先处理落后、临近到期的目标。为减少排队，管理员巡检时可调整未接单任务。每周检查，落后时每 3 天复查。</p>
    </details>
    <div class="metrics">
      <button v-for="option in options" :key="option.key" type="button"
        :aria-pressed="metric === option.key" :disabled="saving" @click="select(option.key)">
        <strong>{{ option.name }}</strong>
        <template v-if="option.goal">
          <span>{{ option.goal.gap ? '等待核验' : labels[option.goal.status] }} · {{ option.goal.percent }}%</span>
          <small>{{ option.task?.owner || '按计划跟踪' }}</small>
        </template>
        <small v-else>暂无执行中目标</small>
      </button>
    </div>
    <p class="metric-note">{{ config.note }}</p>
    <el-alert v-if="proposal" type="info" title="已提取天数和目标比例，其余条件未自动执行。请核对后确认启动。" @close="proposal = false" />
    <form v-if="manager && !active && inbox.data" @submit.prevent="save('create')">
      <span>未来</span>
      <el-input-number v-model="days" aria-label="目标天数" :min="7" :max="90" :precision="0" />
      <span>天内，{{ config.name }}{{ rate ? "至少达到" : "至少降低" }}</span>
      <el-input-number v-model="percent" :aria-label="rate ? '目标百分比' : '压降百分比'" :min="1" :max="100" :precision="0" />
      <span>%</span>
      <el-button native-type="submit" type="primary" :loading="saving" :disabled="!days || !percent || inbox.loading">确认启动目标</el-button>
    </form>
    <el-alert v-if="error" type="warning" :title="error" @close="error = ''" />
    <article v-if="current">
      <header>
        <strong>{{ current.days }} 天{{ rate ? "达到" : "压降" }} {{ current.percent }}%</strong>
        <el-tag :type="current.gap || ['behind','missed'].includes(current.status) ? 'warning' : 'info'">
          {{ current.gap ? '等待核验' : labels[current.status] }}
        </el-tag>
        <span v-if="current.end">到期 {{ current.end }}</span>
      </header>
      <div v-if="latest && current.target != null" class="progress">
        <span>基线 {{ current.baseline }}{{ config.unit }}</span>
        <span>最近 {{ latest.actual }}{{ config.unit }}</span>
        <span>目标 {{ rate ? "≥" : "≤" }} {{ current.target }}{{ config.unit }}</span>
        <span>差距 {{ Math.max(0, rate ? current.target - latest.actual : latest.actual - current.target) }}{{ rate ? " 个百分点" : config.unit }}</span>
      </div>
      <p v-if="current.status !== 'canceled'">{{ followUp?.reason || current.gap || latest?.advice }}</p>
      <div v-if="followUp" class="overview">
        <strong>{{ followUp.owner }}</strong>
        <span v-if="followUp.assignment">{{ followUp.assignment === "accepted" ? "已接单" : followUp.assignment === "review" ? "待协助" : "待接单" }}</span>
        <span v-if="followUp.deadline">处理期限 {{ formatDateTime(followUp.deadline) }}</span>
        <el-button v-if="followUp.mine && followUp.assignment !== 'accepted'" type="primary"
          :disabled="saving || inbox.loading" @click="inbox.refresh(followUp, 'accept')">接单跟进</el-button>
      </div>
      <small v-if="current.checked">最近检查 {{ formatDateTime(current.checked) }}
        <template v-if="active"> · {{ current.gap ? '每小时重查数据' : '下次检查 ' + current.due }}</template>
      </small>
      <div v-if="active" class="controls">
        <el-button v-if="metric !== 'inventory' || current.gap" plain @click="$router.push(config.path)">{{ config.action }}</el-button>
        <el-button v-else :disabled="busy" type="primary" plain @click="emit('inspect')">分析积压车辆</el-button>
        <el-button v-if="manager && current.gap" :disabled="saving" @click="save('check')">重新核验数据</el-button>
        <el-popconfirm v-if="manager" title="停止本轮目标跟踪并保留历史记录？" @confirm="save('cancel')">
          <template #reference><el-button :disabled="saving" link type="danger">停止目标</el-button></template>
        </el-popconfirm>
      </div>
    </article>
    <details v-for="g in goals" :key="g.id">
      <summary>{{ g.days }} 天{{ rate ? "达到" : "压降" }} {{ g.percent }}% · {{ labels[g.status] }} · 检查记录 {{ g.history?.length || 0 }} 条</summary>
      <p v-for="point in g.history" :key="point.day">
        {{ point.day }} · 批次 {{ point.batch }} · 计划 {{ point.expected }}{{ config.unit }} / 实际 {{ point.actual }}{{ config.unit }} · {{ point.advice }}
      </p>
    </details>
  </SectionCard>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import { apiClient } from "@/api/client";
import SectionCard from "@/components/SectionCard.vue";
import { useInboxStore } from "@/stores/inbox";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import { formatDateTime } from "@/utils/format";
import { PERM_PROJECT_MEMBER_MANAGE_REGULAR, PERM_PROJECT_DELIVERY, PERM_PROJECT_CLAIM_REVIEW, PERM_PROJECT_QA_QUERY, PERM_PROJECT_DISPOSITION_READ } from "@/utils/permissions";

defineProps<{ busy: boolean }>();
const emit = defineEmits<{ inspect: [] }>();
const scope = useScopeStore();
const inbox = useInboxStore();
const manager = computed(() => scope.can(PERM_PROJECT_MEMBER_MANAGE_REGULAR));
const metrics = {
  inventory: { name: "积压库存", unit: " 辆", note: "库龄满 30 天的在库及在拍车辆，从有效正数基线开始压降。", permission: PERM_PROJECT_DISPOSITION_READ, path: "/vehicle-disposition", action: "核对库存批次" },
  rate: { name: "拍卖成交率", unit: "%", note: "近 30 个完整自然日成交笔数占拍卖总笔数的比例，需批次覆盖且至少 5 笔，取整显示。", permission: PERM_PROJECT_QA_QUERY, path: "/insights", action: "分析成交" },
  delivery: { name: "交割准时率", unit: "%", note: "近 30 个完整自然日到期的已登记交割中，按期完成的比例。至少 5 单，取整显示，未登记期限的不计入。", permission: PERM_PROJECT_DELIVERY, path: "/delivery", action: "查看交割" },
  claim: { name: "理赔待补件量", unit: " 单", note: "统计当前未结案且最新审核状态为待补件的理赔单，从有效正数基线开始压降。", permission: PERM_PROJECT_CLAIM_REVIEW, path: "/claims", action: "核对理赔" },
} as const;
type Metric = keyof typeof metrics;
const metric = ref<Metric>("inventory");
const config = computed(() => metrics[metric.value]);
const rate = computed(() => config.value.unit === "%");
const all = computed(() => inbox.data?.goals || []);
const running = computed(() => all.value.filter(g => ["waiting", "tracking", "behind"].includes(g.status)));
const options = computed(() => (Object.keys(metrics) as Metric[]).filter(k => scope.can(metrics[k].permission)).map(key => {
  const goal = running.value.find(g => g.metric === key);
  const task = goal && inbox.data?.items.find(i => i.link === goal.id && i.stage !== "done");
  return { key, name: metrics[key].name, goal, task };
}));
const followUp = computed(() => options.value.find(o => o.key === metric.value)?.task);
const assigned = computed(() => options.value.filter(o => o.task?.assignment).length);
const unassigned = computed(() => options.value.filter(o => o.task && !o.task.assignment).length);
const goals = computed(() => all.value.filter(g => g.metric === metric.value));
const current = computed(() => goals.value[0]);
const latest = computed(() => current.value?.history?.slice(-1)[0]);
const active = computed(() => current.value && ["waiting", "tracking", "behind"].includes(current.value.status));
const labels = { waiting: "等待基线", tracking: "按计划跟踪", behind: "进度落后", achieved: "已达标", missed: "未达标", canceled: "已停止" };
const days = ref(30);
const percent = ref(20);
const saving = ref(false);
const error = ref("");
const intro = ref<HTMLElement>();
const proposal = ref(false);

function select(key: Metric) {
  metric.value = key;
  proposal.value = false;
  error.value = "";
  days.value = 30;
  percent.value = rate.value ? 90 : 20;
}

function prepare(duration: number, reduction: number, key: Metric = "inventory") {
  if (saving.value) return;
  if (manager.value) select(key);
  intro.value?.scrollIntoView({ block: "center" });
  proposal.value = false;
  if (!manager.value) error.value = "请由业务线管理员启动目标。";
  else if (active.value) error.value = "当前指标已有目标，不能覆盖执行中的计划。";
  else if (duration < 7 || duration > 90 || reduction < 1 || reduction > 100) {
    error.value = "支持 7 至 90 天，目标比例为 1% 至 100%。";
  } else {
    error.value = "";
    days.value = duration;
    percent.value = reduction;
    proposal.value = true;
  }
}
defineExpose({ prepare });

async function save(action: "create" | "check" | "cancel") {
  if (saving.value || !manager.value) return;
  const { tenantId, projectId, scopeEpoch } = scope;
  if (!tenantId || !projectId) return;
  saving.value = true;
  proposal.value = false;
  error.value = "";
  try {
    const url = "/tenants/" + tenantId + "/projects/" + projectId + "/agent/goals";
    if (action === "create") {
      await apiClient.post(url, { metric: metric.value, days: days.value, percent: percent.value });
    } else if (active.value) {
      await apiClient.post(url + "/" + current.value.id + "/" + action);
    }
  } catch (err) {
    error.value = formatApiErrorMessage(err, "请刷新核对目标状态。");
  } finally {
    if (scopeEpoch === scope.scopeEpoch) await inbox.refresh();
    saving.value = false;
  }
}
</script>

<style scoped>
.overview { display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: center; margin-bottom: 8px; }
.refresh-dispatch-btn { margin-left: auto; }
.rule-details { margin: 4px 0 12px; }
.rule-details summary { font-size: 12px; color: var(--am-text-muted); cursor: pointer; }
.rule-details p { margin: 6px 0 0; font-size: 12px; }
.metrics { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.metrics button { display: grid; gap: 4px; text-align: left; padding: 12px; border-radius: 10px; background: var(--am-surface); color: var(--am-text-strong); border: 1px solid var(--am-border); cursor: pointer; outline: none; transition: border-color 0.15s ease, background-color 0.15s ease; }
.metrics button:hover { border-color: #93c5fd; }
.metrics button:focus-visible { box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.25); }
.metrics button[aria-pressed=true] { background: var(--am-primary-soft); border-color: var(--am-primary); color: var(--am-primary); }
.metric-note { margin: 10px 0 12px; font-size: 12px; color: var(--am-text-muted); line-height: 1.55; }
form, header, .controls, .progress { display: flex; flex-wrap: wrap; gap: 10px 12px; align-items: center; }
article { margin: 14px 0; border-left: 3px solid var(--am-primary); background: var(--am-surface-muted); border-radius: 0 10px 10px 0; padding: 14px 16px; }
.progress { font-weight: 600; margin-top: 10px; }
p, small { color: var(--am-text-muted); line-height: 1.65; }
.controls, details { margin-top: 10px; }
summary { cursor: pointer; }
@media (max-width: 520px) {
  .metrics { grid-template-columns: 1fr; }
}
</style>
