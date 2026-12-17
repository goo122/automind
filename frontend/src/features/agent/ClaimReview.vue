<template>
  <el-alert v-if="failure" type="error" :title="failure" :closable="false" />
  <el-skeleton v-else-if="!data" :rows="3" animated />
  <template v-else>
    <h3>案件核对 · {{ stageName(data.claim.stage) }}</h3>
    <p>已查事实来自当前业务线的理赔台账，同车同类按报案日前后 30 天核对。</p>
    <div v-if="data.duplicates.length" class="notice">
      <strong>疑似重复 {{ data.duplicates.length }} 件，请核对是否为同一次故障</strong>
      <div v-for="item in data.duplicates" :key="item.claim_no">
        <el-button link type="primary" @click="emit('open', item)">{{ item.claim_no }}</el-button>
        · {{ item.reported_at }} · {{ formatYuanExact(item.claim_amount_yuan) }} · {{ stageName(item.stage) }}
      </div>
    </div>
    <p v-else>时间窗口内未发现其他同车同类案件。</p>
    <strong>同类金额分布 · {{ data.comparison.count }} 件</strong>
    <p>报案日期不晚于本案、当前已核准或已结案的同类案件，排除本案。</p>
    <div v-if="data.comparison.median != null" class="distribution">
      <div v-for="entry in amounts" :key="entry.name">
        {{ entry.name }} {{ formatYuanExact(entry.amount) }}
        <el-progress :show-text="false" :percentage="Math.round(Number(entry.amount) / ceiling * 100)" />
      </div>
      <p>本案减中位数 {{ formatYuanExact(data.comparison.difference) }}</p>
    </div>
    <p v-else>样本少于 5 件，暂不判断金额高低。</p>
    <ClaimPolicies v-model="citation" :claim="data.claim" />
    <h3>审核建议</h3>
    <p>待确认 · {{ citation ? "核对保修起算日、事故原因与除外责任" : "请选择适用条款并核对材料" }}</p>
    <p v-if="citation">已选条款 · {{ citation.region }} · {{ citation.business_date }}</p>
    <p v-if="pending.length">待核验或缺件 · {{ pending.join("、") }}</p>
    <el-button plain :loading="thinking" @click="suggest">生成 AI 核对建议</el-button>
    <template v-if="advice">
      <p>{{ advice.model ? "AI 辅助优先排序" : "规则核对清单" }} · 仅供人工审核</p>
      <ol><li v-for="tip in advice.suggestions" :key="tip">{{ tip }}</li></ol>
    </template>
    <h3>审核记录 · {{ data.reviews.length }}</h3>
    <p v-if="!data.reviews.length">暂无系统内审核记录。</p>
    <article v-for="row in data.reviews" :key="row.revision">
      <strong>{{ stageName(row.from_stage) }} → {{ stageName(row.to_stage) }}</strong>
      · {{ row.actor_name }} · {{ formatDateTime(row.created_at) }}
      <p>{{ row.payload.note }}</p>
      <template v-if="row.source && row.payload.citation">
        <p>{{ row.source.display_name }} · V{{ row.source.version_no }} · {{ row.payload.citation.region }} · {{ row.payload.citation.business_date }}</p>
        <p v-if="row.source.review.length">提交时需人工核实 · {{ row.source.review.join("、") }}</p>
        <span v-for="(state, name) in row.payload.citation.materials" :key="name">
          {{ name }}（{{ materialLabel[state] }}）
        </span>
        <el-button link type="primary" @click="showSource(row)">查看引用原文</el-button>
        <div v-if="originals[row.revision]" class="original">{{ originals[row.revision] }}</div>
      </template>
      <TechDetails>
        <small v-if="row.source && row.payload.citation">版本 {{ row.source.version_id }} · 片段 {{ row.payload.citation.chunk_id }}</small>
        <small>请求 {{ row.request_id }}</small>
      </TechDetails>
    </article>
    <template v-if="data.claim.status === 'open' && ((supplement && canResubmit) || canReview)">
      <h3>{{ supplement ? "补件后提交复核" : "人工审核" }}</h3>
      <p>{{ supplement ? "请注明已补交材料和可核对的存放位置，系统不上传附件。" : "通过或驳回前请确认适用条款及人工核验结果，提交后不能在本页撤回。" }}</p>
      <el-input v-model="note" type="textarea" :rows="3" maxlength="1000" show-word-limit
        placeholder="填写审核依据、缺件要求或补交说明" />
      <div class="actions">
        <el-button v-if="supplement" type="primary" :disabled="busy || !note.trim()" @click="submit('resubmit')">提交复核</el-button>
        <template v-else>
          <el-button type="success" :disabled="busy || !note.trim() || !citation || !!pending.length" @click="submit('approve')">通过</el-button>
          <el-button type="warning" :disabled="busy || !note.trim()" @click="submit('return')">退回补件</el-button>
          <el-button type="danger" :disabled="busy || !note.trim() || !citation" @click="submit('reject')">驳回</el-button>
        </template>
      </div>
    </template>
    <el-alert v-if="error" :title="error" type="error" show-icon @close="error = ''" />
  </template>
</template>

<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { assessClaim, adviseClaim, reviewClaim, type Assessment, type Advice, type ClaimCase, type Citation, type Decision } from "@/api/afterSales";
import { createIdempotencyKey } from "@/api/client";
import { getChunk } from "@/api/knowledge";
import TechDetails from "@/components/TechDetails.vue";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import { formatDateTime, formatYuanExact } from "@/utils/format";
import { getLabel } from "@/utils/labels";
import {
  PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
  PERM_PROJECT_CLAIM_REVIEW,
} from "@/utils/permissions";
import ClaimPolicies from "./ClaimPolicies.vue";

const props = defineProps<{ claim: ClaimCase }>();
const emit = defineEmits<{ open: [ClaimCase]; saved: [] }>();
const scope = useScopeStore();
const { tenantId, projectId, scopeEpoch } = scope;
const data = ref<Assessment>();
const advice = ref<Advice>();
const originals = ref<Record<number, string>>({});
const citation = ref<Citation | null>(null);
const note = ref("");
const failure = ref("");
const error = ref("");
const busy = ref(false);
const thinking = ref(false);
const canReview = computed(() => scope.can(PERM_PROJECT_CLAIM_REVIEW));
const canResubmit = computed(() => scope.can(PERM_PROJECT_AGENT_WORK_ORDER_CREATE));
const supplement = computed(() => data.value?.claim.stage === "pending_materials");
const materialLabel = { pending: "待核验", missing: "缺件", verified: "已核验" };
const pending = computed(() => Object.entries(citation.value?.materials ?? {}).filter(([, state]) => state !== "verified").map(([name]) => name));
const amounts = computed(() => [
  { name: "最低", amount: data.value?.comparison.low },
  { name: "中位", amount: data.value?.comparison.median },
  { name: "最高", amount: data.value?.comparison.high },
  { name: "本案", amount: props.claim.claim_amount_yuan },
]);
const ceiling = computed(() => Math.max(1, ...amounts.value.map(e => Number(e.amount))));
const actions = { approve: "通过", reject: "驳回", return: "退回补件", resubmit: "提交复核" };
let active = true;
let previous = "";
let key = "";

function stageName(stage: string) {
  if (stage === "pending_materials") return "待补件";
  if (stage === "recheck") return "待复核";
  return getLabel("claimStatus", stage);
}

onBeforeUnmount(() => { active = false; });
onMounted(async () => {
  if (!tenantId || !projectId) return;
  try {
    const result = await assessClaim(tenantId, projectId, props.claim.claim_no);
    if (Object.keys(result.claim).some(k => result.claim[k as keyof ClaimCase] !== props.claim[k as keyof ClaimCase])) {
      failure.value = "案件已变更，请关闭详情并重新查询。";
      return;
    }
    data.value = result;
  } catch (err) {
    failure.value = formatApiErrorMessage(err, "审核信息加载失败");
  }
});

async function showSource(row: Assessment["reviews"][number]) {
  if (!tenantId || !projectId || !row.source || !row.payload.citation) return;
  try {
    const chunk = await getChunk(tenantId, projectId, row.source.document_id,
      row.source.version_id, row.payload.citation.chunk_id);
    originals.value[row.revision] = chunk.content;
  } catch (err) {
    originals.value[row.revision] = formatApiErrorMessage(err, "引用已不可访问，请联系资料管理员。");
  }
}

async function suggest() {
  if (!tenantId || !projectId) return;
  thinking.value = true;
  error.value = "";
  advice.value = undefined;
  try {
    advice.value = await adviseClaim(tenantId, projectId, props.claim.claim_no);
  } catch (err) {
    error.value = formatApiErrorMessage(err, "建议生成失败，请人工核对");
  } finally {
    thinking.value = false;
  }
}

async function submit(action: Decision["action"]) {
  if (!tenantId || !projectId || !data.value || busy.value) return;
  busy.value = true;
  error.value = "";
  const body: Decision = {
    claim: data.value.claim, revision: data.value.reviews[0]?.revision ?? 0,
    action, note: note.value.trim(), citation: citation.value,
  };
  const fingerprint = JSON.stringify(body);
  if (previous !== fingerprint) {
    previous = fingerprint;
    key = createIdempotencyKey();
  }
  try {
    await ElMessageBox.confirm(`确认对 ${body.claim.claim_no} 执行「${actions[action]}」？本次意见和所选依据将留档。`, "确认提交", { type: "warning" });
    if (!active || scope.scopeEpoch !== scopeEpoch) return;
    await reviewClaim(tenantId, projectId, body, key);
    if (active && scope.scopeEpoch === scopeEpoch) {
      ElMessage.success("审核记录已保存");
      emit("saved");
    }
  } catch (err) {
    if (err !== "cancel" && err !== "close") error.value = formatApiErrorMessage(err, "提交失败，请刷新案件后核对");
  } finally {
    busy.value = false;
  }
}
</script>

<style scoped>
h3 { margin-top: 24px; }
p, small { color: var(--el-text-color-regular); }
article, .notice { margin: 10px 0; padding: 12px; background: var(--el-fill-color-light); border-radius: 8px; }
.notice { background: var(--el-color-warning-light-9); }
small { display: block; }
article, p { overflow-wrap: anywhere; }
.original { white-space: pre-wrap; line-height: 1.7; margin-top: 8px; }
.actions { display: flex; margin-top: 12px; }
.distribution { display: grid; gap: 10px; }
li { line-height: 1.8; }
</style>
