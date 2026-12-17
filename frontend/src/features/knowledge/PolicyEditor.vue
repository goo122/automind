<template>
  <section v-loading="busy">
    <p>{{ current.kb_name }} · 当前发布 V{{ current.version_no }} · {{ current.validity }}</p>
    <el-radio-group v-model="mode">
      <el-radio-button value="edit">修订草稿</el-radio-button>
      <el-radio-button value="history">历史对比</el-radio-button>
    </el-radio-group>
    <template v-if="mode === 'history'">
      <p>选择仍在保留期内的历史版本，与当前发布版本比较。</p>
      <el-select v-if="versions.length" v-model="base" aria-label="历史版本">
        <el-option v-for="v in versions" :key="v.id" :value="v.id" :label="'V' + v.version_no + ' · ' + v.display_name + ' · ' + v.validity" />
      </el-select>
      <el-empty v-else description="暂无可读历史版本" />
    </template>
    <template v-else>
      <p v-if="!editable">当前格式只提供索引片段对比，行号对应提取文本。请到知识库管理上传原格式新版本。</p>
      <p v-else>请直接校正正文、时间和范围。草稿仅保存在本页，变更后需重新预览。</p>
      <el-input v-model="content" type="textarea" :rows="9" :readonly="!editable" maxlength="60000"
        aria-label="制度正文" placeholder="制度正文" />
      <div class="fields">
        <label>业务分类<el-input v-model="category" maxlength="64" :readonly="!editable" /></label>
        <label>适用标签（逗号分隔）<el-input v-model="tags" :readonly="!editable" placeholder="车型:全车型,地区:上海" /></label>
        <label>生效时间（北京时间）
          <input type="datetime-local" step="1" v-model="start" :readonly="!editable" />
        </label>
        <label>失效时间（留空表示不设截止）
          <input type="datetime-local" step="1" v-model="end" :readonly="!editable" />
        </label>
      </div>
    </template>
    <el-button type="primary" :disabled="mode === 'history' ? !base : !ready || !content.trim() || !category.trim()" @click="compare">预览变更与影响</el-button>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <template v-if="report">
      <div class="summary">
        <strong>变更摘要 · {{ report.summary }}</strong>
        <p>冲突候选 {{ report.conflicts.length }} 份 · 涉及在办案件 {{ report.impacts.length }} 件</p>
        <span>{{ report.action }}</span>
      </div>
      <h3>逐行对比</h3>
      <el-table :data="report.changes" max-height="360" empty-text="未发现变更">
        <el-table-column label="变化" width="82">
          <template #default="{ row }"><el-tag :type="row.kind === '新增' ? 'success' : row.kind === '删除' ? 'danger' : 'warning'">{{ row.kind }}</el-tag></template>
        </el-table-column>
        <el-table-column label="原版本" min-width="235">
          <template #default="{row}"><small v-if="row.old_line">第 {{ row.old_line }} 行 · </small>{{ row.before }}</template>
        </el-table-column>
        <el-table-column :label="mode === 'history' ? '当前发布版' : '修订草稿'" min-width="235">
          <template #default="{row}"><small v-if="row.new_line">第 {{ row.new_line }} 行 · </small>{{ row.after }}</template>
        </el-table-column>
      </el-table>
      <h3>关键条款</h3>
      <div class="points">
        <div v-for="side in sides" :key="side">
          <strong>{{ side === "before" ? "变更前" : "变更后" }}</strong>
          <p v-if="!report[side].length">未提取到关键字段，请人工核对。</p>
          <div v-for="(point, i) in report[side]" :key="i">第 {{ point.line }} 行 · {{ point.kind }} · {{ point.value }}</div>
        </div>
      </div>
      <h3>潜在冲突</h3>
      <p>按业务、日期及标签交集比对。缺少范围时扩大核对范围，结果仅供复核。</p>
      <div v-for="item in report.conflicts" :key="item" class="conflict">{{ item }}</div>
      <p v-if="!report.conflicts.length">未发现可识别的冲突，仍需人工核实。</p>
      <h3>在办案件</h3>
      <p>仅检查质保与交割，按报案或确认的业务日期、成交日核对。缺少适用信息时标记待核实。</p>
      <el-table :data="report.impacts" max-height="280" empty-text="未找到对应在办案件">
        <el-table-column prop="number" label="业务单号" min-width="160" />
        <el-table-column prop="day" label="业务日期" width="115" />
        <el-table-column prop="model" label="车型" min-width="160" />
        <el-table-column label="地区"><template #default="{row}">{{ row.region || "待核实" }}</template></el-table-column>
        <el-table-column prop="scope" label="影响范围" min-width="210" />
      </el-table>
      <div v-if="mode === 'edit' && editable && report.changes.length" class="publish">
        <el-checkbox v-model="checked">已核实条款、有效期、冲突及受影响案件</el-checkbox>
        <el-button type="primary" :disabled="!checked || busy" @click="publish">确认发布新版本</el-button>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { policyApi, type Edition, type Preview, type Draft } from "@/api/policies";
import { getDocument, getJob, uploadDocumentVersion } from "@/api/knowledge";
import { createIdempotencyKey } from "@/api/client";
import { formatApiErrorMessage } from "@/utils/errors";

const props = defineProps<{ current: Edition; versions: Edition[]; tenant: string; project: string }>();
const emit = defineEmits<{ dirty: [boolean]; published: [] }>();
const { current, tenant, project } = props;
const api = policyApi(tenant, project);
const mode = ref("edit");
const base = ref(props.versions[0]?.id ?? "");
const content = ref("");
const category = ref(current.category);
const tags = ref(current.tags.join(","));
function local(value: string | null) {
  return value ? new Date(Date.parse(value) + 8 * 3600000).toISOString().slice(0, 19) : "";
}
function instant(value: string, original: string | null) {
  if (value === local(original)) return original;
  return value ? new Date(value + "+08:00").toISOString() : null;
}
const start = ref(local(current.effective_from));
const end = ref(local(current.effective_to));
const editable = /\.(md|txt)$/i.test(current.filename);
const busy = ref(false);
const error = ref("");
const checked = ref(false);
const report = ref<Preview>();
const sides = ["before", "after"] as const;
const ready = ref(false);
let active = true;
let key = createIdempotencyKey();
let seq = 0;
const draft = computed<Draft>(() => ({
  content: content.value, category: category.value.trim(),
  tags: [...new Set(tags.value.split(/[,，]/).map(t => t.trim()).filter(Boolean))],
  effective_from: instant(start.value, current.effective_from), effective_to: instant(end.value, current.effective_to),
}));

watch([draft, mode, base], () => {
  seq++;
  report.value = undefined;
  checked.value = false;
  error.value = "";
}, { flush: "sync" });
watch(draft, () => {
  if (ready.value) { key = createIdempotencyKey(); emit("dirty", true); }
}, { flush: "sync" });
onBeforeUnmount(() => { active = false; });
onMounted(async () => {
  busy.value = true;
  try {
    content.value = await api.version(current.id);
    ready.value = true;
  } catch (err) {
    error.value = formatApiErrorMessage(err, "无法读取该版本");
  } finally {
    busy.value = false;
  }
});

async function compare() {
  busy.value = true;
  error.value = "";
  report.value = undefined;
  checked.value = false;
  const token = ++seq;
  try {
    const result = await api.compare(mode.value === "edit"
      ? { base: current.id, draft: draft.value } : { base: base.value, target: current.id });
    if (token === seq) report.value = result;
  } catch (err) {
    error.value = formatApiErrorMessage(err, "无法生成差异，请刷新版本后重试");
  } finally {
    busy.value = false;
  }
}

async function publish() {
  if (!checked.value || !report.value || !editable || !ready.value || busy.value) return;
  const data = draft.value;
  if ((data.effective_from && Date.parse(data.effective_from) > Date.now())
    || (data.effective_to && Date.parse(data.effective_to) < Date.now())) {
    error.value = "本入口在入库成功后立即替换现行版，请在新版本有效期内提交。";
    return;
  }
  const token = seq;
  busy.value = true;
  error.value = "";
  try {
    await ElMessageBox.confirm(`确认提交《${current.title}》？入库成功后将替换当前版本 V${current.version_no}，原版按历史保留期可查。`, "人工发布", { type: "warning" });
    if (!active || token !== seq) return;
    const result = await uploadDocumentVersion(tenant, project, current.document_id, current.revision, {
      file: new File([data.content], current.filename, { type: current.filename.endsWith(".md") ? "text/markdown" : "text/plain" }),
      displayName: current.display_name, category: data.category, tags: data.tags,
      effectiveFrom: data.effective_from, effectiveTo: data.effective_to, idempotencyKey: key,
    });
    emit("dirty", false);
    for (let i = 0; i < 20 && active; i++) {
      await new Promise(resolve => setTimeout(resolve, 1000));
      if (!active) return;
      const job = await getJob(tenant, project, result.job.id);
      if (["failed","dead_letter","cancelled"].includes(job.status)) {
        error.value = "入库未完成，请到知识库管理查看任务并重试。";
        return;
      }
      const doc = await getDocument(tenant, project, current.document_id);
      if (doc.published_version_id === result.version.id) {
        if (!active) return;
        ElMessage.success("已发布 V" + result.version.version_no);
        emit("published");
        return;
      }
    }
    if (active) {
      ElMessage.info("已提交入库，尚未确认发布，请在知识库管理查看处理状态。");
      emit("published");
    }
  } catch (err) {
    if (err !== "cancel" && err !== "close") error.value = formatApiErrorMessage(err, "发布失败，请核对当前版本");
  } finally {
    busy.value = false;
  }
}
</script>

<style scoped>
section { line-height: 1.7; overflow-wrap: anywhere; }
.fields, .points { display: grid; grid-template-columns: repeat(auto-fit,minmax(260px,1fr)); gap: 14px; margin: 16px 0; }
input { display: block; box-sizing: border-box; width: 100%; border: 1px solid var(--el-border-color); padding: 7px; border-radius: 4px; }
.summary, .points > div, .conflict { margin: 14px 0; padding: 14px; background: var(--el-fill-color-light); border-radius: 8px; }
.summary { background: var(--el-color-primary-light-9); }
.conflict { background: var(--el-color-warning-light-9); }
.publish { display: flex; flex-wrap: wrap; justify-content: space-between; margin-top: 18px; }
p, small { color: var(--el-text-color-secondary); }
</style>
