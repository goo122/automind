<template>
  <SectionCard title="库存分析助手" subtitle="按条件筛选，核对成交和制度后生成处置草稿" class="mb-4">
    <form v-if="!goal" class="controls" @submit.prevent="start">
      <el-input v-model="instruction" clearable maxlength="500" aria-label="库存任务" :disabled="busy" :placeholder="example" />
      <el-button type="primary" native-type="submit" :disabled="busy || !instruction.trim()">开始任务</el-button>
      <el-button v-if="busy" @click="pause = true">{{ pause ? "本步完成后暂停" : "暂停" }}</el-button>
      <el-button v-else-if="run && ['running','failed'].includes(run.status)" @click="execute()">
        {{ run.status === "failed" ? "重试未完成步骤" : "继续执行" }}
      </el-button>
    </form>
    <div v-if="!goal" class="controls">
      <el-button link type="primary" :disabled="busy" @click="instruction = example">示例 · 长库龄低 SOH 车辆处置</el-button>
      <el-button link type="primary" :disabled="busy" @click="instruction = '查询库存满30天的车辆'">示例 · 满 30 天</el-button>
      <el-checkbox v-if="vin" v-model="useVin" :disabled="busy">限定当前车辆 {{ vin }}</el-checkbox>
    </div>
    <el-alert v-if="error" :title="error" type="warning" @close="error = ''" />
    <el-alert v-if="recovery" :title="recovery" type="info" @close="recovery = ''" />
    <template v-if="run">
      <div class="controls">
        <el-tag>{{ run.criteria.intent }}</el-tag>
        <span>库龄 ≥ {{ run.criteria.minimum_days }} 天</span>
        <span v-if="run.criteria.soh_below">SOH &lt; {{ run.criteria.soh_below }}%</span>
        <span v-if="run.criteria.fuel">{{ fuels[run.criteria.fuel] }}</span>
        <span>{{ run.criteria.exact_vin || run.criteria.deal_no || "" }} {{ run.criteria.region }}</span>
        <small>进度保留至 {{ formatDateTime(run.expires_at) }}</small>
        <el-button v-if="!busy && !goal" link @click="dismiss">收起任务</el-button>
        <el-button v-if="goal && !busy" type="primary" plain @click="resume">
          到库存处置继续核对
        </el-button>
        <el-button v-if="goal && !busy && ['running', 'failed'].includes(run.status)" @click="execute()">重试未完成步骤</el-button>
      </div>
      <div class="pipeline">
        <div v-for="(step, index) in run.steps" :key="step.tool.name" :class="step.status">
          <strong>{{ index + 1 }} · {{ step.tool.title }}</strong>
          <div>{{ step.status === "done" ? "已完成" : step.status === "failed" ? "失败" : running(step) ? "执行中" : "待执行" }}
            <span v-if="step.attempts > 1"> · 已尝试 {{ step.attempts }} 次</span>
          </div>
          <small>{{ step.message }}</small>
        </div>
      </div>
      <el-alert v-if="run.question" type="warning" :title="run.question" :closable="false" />
      <el-table v-if="run.candidates?.items.length" :data="run.selected ? [run.selected] : run.candidates.items"
        max-height="305" data-testid="workflow-vehicles">
        <el-table-column prop="vin" label="VIN" min-width="185" />
        <el-table-column prop="model_name" label="车型" min-width="170" />
        <el-table-column prop="region" label="区域" />
        <el-table-column prop="inventory_days" label="库龄（天）" min-width="105" />
        <el-table-column label="SOH"><template #default="{row}">{{ row.battery_soh == null ? '无数据' : row.battery_soh + '%' }}</template></el-table-column>
        <el-table-column label="操作" width="120">
          <template #default="{row}">
            <el-button v-if="run.status === 'choose'" :disabled="busy" link type="primary" @click="execute(row.vin)">选定并继续</el-button>
            <el-button v-else link type="primary" :disabled="busy" @click="goal ? resume() : emit('inspect', row.vin)">查看证据</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="run.evidence" class="evidence">
        <p>依据 · {{ run.evidence.coverage.window_start }} 至 {{ run.evidence.coverage.business_date }}
          · 批次 {{ run.evidence.coverage.batch?.batch_ref || "待确认" }}
          · 流拍 {{ run.evidence.vehicle.unsold_count ?? "待核对" }}
          · 可比成交 {{ run.evidence.comparables.count }} 笔
          <span v-if="run.evidence.comparables.median_yuan"> · 中位价 {{ formatYuanExact(run.evidence.comparables.median_yuan) }}</span>
        </p>
        <el-button v-for="item in [...run.evidence.history, ...run.evidence.comparables.samples]" :key="item.deal_no"
          link type="primary" @click="goal ? resume() : emit('deal',item.deal_no)">{{ item.deal_no }}</el-button>
      </div>
      <div v-for="(item, i) in run.policies" :key="item.chunk_id" class="controls">
        <PolicyReferenceButton :reference="item" />
        <el-checkbox v-if="canRequest" :model-value="chosen === i" @change="chosen = chosen === i ? -1 : i">已核对，引用此片段</el-checkbox>
      </div>
      <ul><li v-for="check in run.checks" :key="check">{{ check }}</li></ul>
      <div v-if="run.status === 'complete' || run.status === 'failed'" class="evidence" data-testid="inventory-review">
        <strong>库存复盘 · 完成 {{ run.steps.filter(s => s.status === 'done').length }}/{{ run.steps.length }} 步</strong>
        <p v-if="run.status === 'failed'">中断于{{ run.steps.filter(s => s.status === 'failed').map(s => s.tool.title).join("、") }}。可从未完成步骤继续。</p>
        <p v-else-if="!run.selected">本轮仅执行筛选，未进入单车核价。</p>
        <p v-else-if="!run.evidence?.can_submit">当前依据不足以提交调价，请先核实数据批次、车辆状态及成交覆盖。</p>
        <p v-else>已核对 {{ run.evidence.comparables.count }} 笔可比成交。请复核制度及处置理由后再决定是否申请。</p>
      </div>
      <div v-if="run.draft" class="draft" data-testid="inventory-draft">
        <strong>处置草稿 · 未提交</strong>
        <p>{{ run.draft }}</p>
        <el-button v-if="canRequest && run.evidence?.can_submit" type="primary" plain
          @click="emit('draft', run, chosen)">带入调价申请，继续核对</el-button>
      </div>
    </template>
  </SectionCard>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { inventoryTasks, type InventoryRun } from "@/api/disposition";
import { isTransientReadError } from "@/api/client";
import { ApiRequestError } from "@/api/types";
import SectionCard from "@/components/SectionCard.vue";
import { formatDateTime, formatYuanExact } from "@/utils/format";
import { formatApiErrorMessage } from "@/utils/errors";
import PolicyReferenceButton from "./PolicyReferenceButton.vue";

const props = defineProps<{ tenant: string; project: string; user: string; vin: string; canRequest: boolean; goal?: string }>();
const emit = defineEmits<{ inspect: [string]; deal: [string]; draft: [InventoryRun, number]; resolved: [string]; started: [string] }>();
const route = useRoute();
const router = useRouter();
const api = inventoryTasks(props.tenant, props.project);
const key = ["inventory", props.tenant, props.project, props.user].join(".");
const example = "找出库存超过 30 天、电池健康度低于 85% 的新能源车辆，结合历史成交给出处理建议";
const fuels: Record<string,string> = { new: "新能源", ev: "纯电", phev: "插混", ice: "燃油" };
const instruction = ref(example);
const run = ref<InventoryRun>();
const busy = ref(false);
const error = ref("");
const recovery = ref("");
const pause = ref(false);
const useVin = ref(false);
const chosen = ref(-1);
let active = true;

function resume() {
  if (run.value) void router.push({ path: "/vehicle-disposition", query: { workflow: run.value.id } });
}

function running(step: InventoryRun["steps"][number]) {
  return busy.value && step.tool.depends_on?.every(name =>
    run.value?.steps.some(s => s.tool.name === name && s.status === "done"));
}
function dismiss() {
  recovery.value = "";
  if (!props.goal) sessionStorage.removeItem(key);
  run.value = undefined;
  error.value = "";
  chosen.value = -1;
}
function failed(err: unknown) {
  if (err instanceof ApiRequestError && ([403, 404].includes(err.status) || err.code === "SOURCE_CHANGED")) dismiss();
  error.value = formatApiErrorMessage(err, "任务中断，请继续执行或重新开始。");
}
async function start() {
  if (busy.value || !instruction.value.trim()) return;
  dismiss();
  busy.value = true;
  pause.value = false;
  try {
    const next = await api.start(instruction.value.trim(), useVin.value ? props.vin : undefined);
    if (!active) return;
    run.value = next;
    if (!props.goal) sessionStorage.setItem(key, next.id);
    else emit("started", next.id);
    if (!pause.value) await execute();
  } catch (err) {
    failed(err);
  } finally {
    busy.value = false;
  }
}
async function execute(vin?: string) {
  let attemptedRecovery = false;
  busy.value = true;
  error.value = "";
  recovery.value = "";
  pause.value = false;
  try {
    while (active && !pause.value && run.value) {
      const current: InventoryRun = run.value;
      let next: InventoryRun;
      try {
        next = await api.advance(current, vin);
      } catch (err) {
        if (!active || pause.value || attemptedRecovery || !isTransientReadError(err)) throw err;
        attemptedRecovery = true;
        // A lost response may already have advanced the server-side revision.
        next = await api.get(current.id);
        if (!active) return;
        if (next.revision === current.revision && !pause.value) {
          next = await api.advance(next, vin);
          recovery.value = "已核对任务进度并重试中断步骤。";
        } else {
          recovery.value = "已从服务端恢复库存进度，保留已完成步骤。";
        }
      }
      if (!active) return;
      if (vin && next.selected && next.selected.vin.toUpperCase() !== vin.toUpperCase()) {
        dismiss();
        error.value = "任务已选定其他车辆，已停止联查，请重新筛选。";
        return;
      }
      vin = undefined;
      run.value = next;
      if (props.goal && next.status === "complete" && next.selected) {
        emit("resolved", next.selected.vin);
      }
      if (next.status !== "running") break;
    }
  } catch (err) {
    failed(err);
  } finally {
    busy.value = false;
  }
}
watch(() => props.vin, () => { useVin.value = false; });
onBeforeUnmount(() => { active = false; });
onMounted(async () => {
  if (props.goal) {
    instruction.value = props.goal;
    await start();
    return;
  }
  const incoming = typeof route.query.workflow === "string" ? route.query.workflow : "";
  const id = incoming || sessionStorage.getItem(key);
  if (!id || !/^[0-9a-f-]{36}$/i.test(id)) return;
  busy.value = true;
  try {
    if (incoming) await router.replace({ path: route.path, query: { ...route.query, workflow: undefined } });
    const task = await api.get(id);
    if (!active) return;
    run.value = task;
    instruction.value = "";
    sessionStorage.setItem(key, id);
    if (incoming && task.status === "running" && !pause.value) await execute();
  } catch (err) {
    failed(err);
  } finally {
    busy.value = false;
  }
});
</script>

<style scoped>
.controls { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin: 6px 0; }
.controls .el-input { flex: 1; min-width: 230px; }
.pipeline { display: grid; grid-template-columns: repeat(auto-fit, minmax(155px, 1fr)); gap: 10px; margin: 14px 0; }
.pipeline > div, .draft { padding: 14px; border-radius: 8px; background: var(--el-fill-color-light); line-height: 1.7; }
.pipeline .done { color: var(--el-color-success-dark-2); background: var(--el-color-success-light-9); }
.pipeline .failed { background: var(--el-color-danger-light-9); }
small { color: var(--el-text-color-regular); }
.draft { background: var(--el-color-primary-light-9); }
li { margin-bottom: 6px; }
</style>
