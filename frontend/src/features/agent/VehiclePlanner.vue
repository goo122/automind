<template>
  <SectionCard title="单车协同办理">
    <p v-if="!instruction" class="intro">输入一辆车的 VIN 和办理目标。助手会自动查询所需数据，每次最多生成一份待确认的申请。</p>
    <div v-if="!instruction" class="examples">
      <el-button v-for="example in examples" :key="example.title" plain round
        :disabled="busy" @click="start(example.text)">{{ example.title }}</el-button>
    </div>
    <el-input v-if="!instruction" v-model="goal" type="textarea" :rows="3" maxlength="300" show-word-limit
      placeholder="例如，先查车辆理赔，若 SOH 低于 85%，申请 1200 元电池检测工单"
      data-testid="plan-goal" :disabled="busy" @input="reset" />
    <div v-if="!instruction || !plan" class="actions">
      <el-button type="primary" :loading="planning" :disabled="!goal.trim() || submitting"
        @click="start(goal)">规划并查询</el-button>
      <span>查询不会提交审批</span>
    </div>
    <section v-if="plan" class="outcome" data-testid="vehicle-plan">
      <header>
        <strong>{{ plan.vin || "需要补充信息" }}</strong>
        <span v-if="plan.steps?.length">{{ plan.steps.length }} 个步骤</span>
      </header>
      <ol>
        <li v-for="(step, index) in plan.steps" :key="step.tool">
          <span class="number">{{ index + 1 }}</span>
          <div>
            <strong>{{ step.title }}</strong>
            <el-tag size="small" :type="step.state === 'completed' ? 'success' : 'info'">
              {{ step.state === 'draft' && receipt ? "已提交" : labels[step.state] }}
            </el-tag>
            <p>{{ step.detail }}</p>
          </div>
        </li>
      </ol>
      <aside v-if="plan.reflection" data-testid="reflection">
        <header>
          <strong>执行复盘 · {{ modes[plan.reflection.mode] }}</strong>
          <span>完成 {{ plan.reflection.completed_reads }} 项查询 · 重试 {{ plan.reflection.retries }} 次</span>
        </header>
        <p v-if="plan.reflection.added?.length">补充漏查项 · {{ plan.reflection.added.join("、") }}</p>
        <p v-if="plan.reflection.removed?.length">移除无关项 · {{ plan.reflection.removed.join("、") }}</p>
        <p v-if="receipt">已提交申请，后续结果以审批记录为准。</p>
        <p v-else>{{ plan.reflection.assessment }} {{ plan.reflection.next_action }}</p>
        <p v-if="plan.reflection.optimized_next">近期连续两次纠正或备用查询成功，短期内同类请求优先使用已验证的工具组合。每次仍会重新验权取数。</p>
      </aside>
      <div v-if="receipt" class="actions">
        <strong>申请已提交，可在申请记录查看审批状态。</strong>
        <el-button link type="primary" @click="router.push({ path: '/agent', query: { approval: receipt } })">
          查看审批详情
        </el-button>
      </div>
      <template v-else>
        <el-alert :title="plan.message" :closable="false" show-icon
          :type="plan.status === 'completed' ? 'success' : plan.status === 'blocked' ? 'warning' : 'info'" />
        <div v-if="plan.status === 'draft'" class="actions">
          <el-button type="primary" :loading="submitting" @click="submit">确认并提交审批</el-button>
          <el-button :disabled="busy" @click="reset">放弃草稿</el-button>
        </div>
      </template>
    </section>
  </SectionCard>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { planVehicle, type VehiclePlan } from "@/api/agent";
import { submitWorkOrder } from "@/api/afterSales";
import { requestPriceAdjustment } from "@/api/disposition";
import { createIdempotencyKey } from "@/api/client";
import SectionCard from "@/components/SectionCard.vue";
import { formatApiErrorMessage } from "@/utils/errors";

const props = defineProps<{ tenant: string; project: string; instruction?: string }>();
onMounted(() => {
  if (props.instruction) void start(props.instruction);
});
const emit = defineEmits<{ submitted: []; verified: [string] }>();
const router = useRouter();
const examples = [
  { title: "综合评估车况", text: "综合评估 LSVAM2026E9000101 的车况、同城成交和历史理赔" },
  { title: "低 SOH 复检", text: "LSVAM2026E9000102 查理赔记录，若 SOH 低于 85%，申请电池检测工单，预算 1200 元" },
  { title: "参考成交调价", text: "LSVAM2026EV000107 参考同城成交，申请下调底价到 11.5 万元" },
];
const labels = { completed: "已查询", skipped: "已跳过", blocked: "已停止", draft: "待确认" };
const modes = { model: "模型规划", corrected: "已校正工具", fallback: "模型不可用", learned: "沿用已验证的只读组合", blocked: "规划未通过" };
const goal = ref("");
const plan = ref<VehiclePlan>();
const receipt = ref("");
const planning = ref(false);
const submitting = ref(false);
const busy = computed(() => planning.value || submitting.value);
let key = "";

function reset() {
  plan.value = undefined;
  receipt.value = "";
}

async function start(text: string) {
  if (busy.value || !text.trim()) return;
  reset();
  goal.value = text.trim();
  planning.value = true;
  try {
    plan.value = await planVehicle(props.tenant, props.project, goal.value);
    if (plan.value.vin && plan.value.steps?.some(step =>
      step.tool === "lookup_vin_inspection" && step.state === "completed")) {
      emit("verified", plan.value.vin);
    }
    key = createIdempotencyKey();
  } catch (error) {
    ElMessage.error(formatApiErrorMessage(error, "查询未完成，未提交申请"));
  } finally {
    planning.value = false;
  }
}
defineExpose({
  start,
  runWithText: (text: string) => {
    void start(text);
  },
});

async function submit() {
  const draft = plan.value;
  if (!draft || busy.value || receipt.value || draft.status !== "draft") return;
  submitting.value = true;
  try {
    const args = [props.tenant, props.project] as const;
    if (draft.price_adjustment) {
      receipt.value = (await requestPriceAdjustment(...args, draft.price_adjustment, key)).approval_id;
    } else if (draft.work_order) {
      receipt.value = (await submitWorkOrder(...args, draft.work_order, key)).approval_id;
    }
    if (receipt.value) emit("submitted");
  } catch (error) {
    ElMessage.error(formatApiErrorMessage(error, "提交未确认，请核对审批记录"));
  } finally {
    submitting.value = false;
  }
}
</script>

<style scoped>
.intro, .actions span, header span, li p { color: var(--am-text-muted); }
.intro { margin: 0 0 16px; }
aside { padding: 14px; margin-bottom: 14px; background: var(--el-color-primary-light-9); border-radius: 10px; }
aside p { margin: 8px 0 0; line-height: 1.6; }
.examples, .actions, header { display: flex; gap: 12px; flex-wrap: wrap; align-items: center; }
.examples { margin-bottom: 14px; }
.examples .el-button, .actions .el-button { margin: 0; }
.actions { margin-top: 14px; font-size: 14px; }
.outcome { margin-top: 22px; border-top: 1px solid var(--am-border); padding-top: 18px; }
header { justify-content: space-between; }
ol { list-style: none; padding: 0; }
li { display: flex; gap: 12px; padding: 14px; background: var(--am-surface-muted); margin-bottom: 8px; border-radius: 10px; }
.number { background: var(--el-color-primary-light-9); color: var(--el-color-primary); min-width: 26px; height: 26px; border-radius: 50%; text-align: center; line-height: 26px; }
li strong { margin-right: 10px; }
li p { margin: 6px 0 0; line-height: 1.6; }
</style>
