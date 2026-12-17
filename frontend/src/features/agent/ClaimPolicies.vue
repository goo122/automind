<template>
  <section>
    <h3>质保政策匹配</h3>
    <p>请核实适用地区。业务日期默认取报案日，按北京时间查询当前发布的版本。</p>
    <form @submit.prevent="lookup">
      <el-input v-model="region" placeholder="适用地区，如上海" aria-label="适用地区" maxlength="64" clearable />
      <el-date-picker v-model="day" type="date" value-format="YYYY-MM-DD" placeholder="业务日期" :clearable="false" />
      <el-button type="primary" native-type="submit" :disabled="!region.trim() || !day" :loading="loading">匹配政策</el-button>
    </form>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <template v-if="result">
      <p>{{ result.model_name }} · {{ result.region }} · {{ result.business_date }}</p>
      <el-alert v-if="!result.clauses.length" type="warning" :closable="false"
        title="未检索到可用条款，请人工核对地区、政策版本与历史档案。不能据此拒赔。" />
      <template v-else>
        <p>展开原文后可选一条主要审核依据。切换依据将重置材料核验，请在意见中补充其他依据。</p>
        <details v-for="item in result.clauses" :key="item.chunk_id">
          <summary>
            <el-tag :type="item.review.length ? 'warning' : 'success'">{{ item.review.length ? "待核实" : "范围匹配" }}</el-tag>
            {{ item.display_name }} · V{{ item.version_no }} · 片段 {{ item.chunk_index + 1 }}
            <span v-if="item.required_materials.length"> · {{ item.required_materials.length }} 项材料</span>
          </summary>
          <p v-if="item.review.length" class="warning">{{ item.review.join("，") }}</p>
          <p>有效期 {{ item.effective_from ? formatDateTime(item.effective_from) : "起始日未标注" }} 至
            {{ item.effective_to ? formatDateTime(item.effective_to) : "未设截止日" }}</p>
          <strong>{{ item.section_path }} <span v-if="item.page_start">第 {{ item.page_start }} 页</span></strong>
          <div class="excerpt">{{ item.content }}</div>
          <small>依据版本 V{{ item.version_no }}</small>
          <ClaimMaterials :materials="item.required_materials" :confirmed="citation?.chunk_id === item.chunk_id"
            @change="select(item.chunk_id, $event)" />
        </details>
        <p v-if="result.truncated" class="warning">仅展示前 20 条，请到知识库核对其余条款。</p>
      </template>
    </template>
  </section>
</template>

<script setup lang="ts">
import { ref, watch } from "vue";
import { getClaimPolicies, type ClaimCase, type PolicyResult, type Citation } from "@/api/afterSales";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import { formatDateTime } from "@/utils/format";
import ClaimMaterials from "./ClaimMaterials.vue";

const props = defineProps<{ claim: ClaimCase }>();
const citation = defineModel<Citation | null>({ required: true });
function select(chunk: string, materials: Citation["materials"] | null) {
  citation.value = materials && result.value ? {
    confirmed: true, chunk_id: chunk, materials, region: result.value.region, business_date: result.value.business_date,
  } : null;
}
const scope = useScopeStore();
const region = ref("");
const day = ref(props.claim.reported_at);
const result = ref<PolicyResult | null>(null);
const loading = ref(false);
const error = ref("");
let request = 0;

watch([region, day], () => {
  citation.value = null;
  request++;
  result.value = null;
  error.value = "";
  loading.value = false;
});

async function lookup() {
  const { tenantId, projectId } = scope;
  if (!tenantId || !projectId || !region.value.trim() || !day.value) return;
  const id = ++request;
  citation.value = null;
  loading.value = true;
  error.value = "";
  result.value = null;
  try {
    const data = await getClaimPolicies(tenantId, projectId, props.claim.claim_no, region.value.trim(), day.value);
    if (id === request) result.value = data;
  } catch (err) {
    if (id === request) error.value = formatApiErrorMessage(err, "政策加载失败，请人工核对");
  } finally {
    if (id === request) loading.value = false;
  }
}
</script>

<style scoped>
section { margin-top: 20px; overflow-wrap: anywhere; }
form { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 12px; }
form > .el-input { flex: 1; min-width: 155px; }
details { border-top: 1px solid var(--el-border-color-light); padding: 12px 0; }
summary { cursor: pointer; line-height: 1.8; }
p, small { color: var(--el-text-color-secondary); }
.warning { color: var(--el-color-warning-dark-2); }
.excerpt { white-space: pre-wrap; line-height: 1.7; padding: 12px; margin: 8px 0; background: var(--el-fill-color-light); }
</style>
