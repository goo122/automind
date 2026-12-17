<template>
  <div v-loading="loading">
    <ModuleHubBar hub="knowledge" />
    <PageHeader title="制度更新" description="对照版本、核实业务影响，再提交知识库发布。">
      <template #actions><el-button :disabled="!!selected" @click="refresh">刷新</el-button></template>
    </PageHeader>
    <el-alert v-if="error" :title="error" type="error" @close="error = ''" />
    <div class="metrics">
      <button @click="show('all')">当前发布版本<strong>{{ current.length }}</strong></button>
      <button @click="show('即将失效')">30 天内失效<strong>{{ expiring.length }}</strong></button>
      <button @click="show('已失效')">已失效<strong>{{ expired.length }}</strong></button>
      <button @click="tab = 'tasks'">更新待办<strong>{{ expiring.length + expired.length + board.gaps.length }}</strong></button>
    </div>
    <SectionCard>
      <el-tabs v-model="tab">
        <el-tab-pane label="制度与版本" name="docs">
          <div class="filters">
            <el-input v-model="search" placeholder="搜索制度、知识库、分类或标签" clearable />
            <el-select v-model="filter" aria-label="适用状态">
              <el-option label="全部状态" value="all" />
              <el-option v-for="v in ['有效','未生效','即将失效','已失效']" :key="v" :value="v" />
            </el-select>
          </div>
          <el-table :data="visible" empty-text="未找到当前发布的文档">
            <el-table-column label="文档 / 知识库" min-width="240">
              <template #default="{row}"><strong>{{ row.title }}</strong><br /><small>{{ row.kb_name }} · {{ row.category }} · V{{ row.version_no }}</small></template>
            </el-table-column>
            <el-table-column label="适用标签" min-width="160">
              <template #default="{row}">{{ row.tags.join("、") || "未标注" }}</template>
            </el-table-column>
            <el-table-column label="生效至失效（北京时间）" min-width="180">
              <template #default="{row}">{{ time(row.effective_from) }}<br />至 {{ time(row.effective_to) }}</template>
            </el-table-column>
            <el-table-column label="当前状态" width="120">
              <template #default="{row}"><el-tag :type="row.validity === '有效' ? 'success' : row.validity === '已失效' ? 'danger' : 'warning'">{{ row.validity }}</el-tag></template>
            </el-table-column>
            <el-table-column label="操作" width="130" fixed="right">
              <template #default="{row}"><el-button link type="primary" @click="open(row)">对比与修订</el-button></template>
            </el-table-column>
          </el-table>
        </el-tab-pane>
        <el-tab-pane label="更新待办" name="tasks">
          <p>到期任务随版本状态更新。知识缺口按知识库和主题汇总上线后的无答案次数，补齐内容并复测后再标记处理。</p>
          <div v-for="doc in [...expired, ...expiring]" :key="doc.id" class="task">
            <span>{{ doc.validity }} · {{ doc.title }} · {{ doc.kb_name }} · {{ time(doc.effective_to) }}</span>
            <el-button @click="open(doc)">核对有效期</el-button>
          </div>
          <div v-for="item in board.gaps" :key="item.kb_id + item.topic" class="task">
            <span>补充{{ item.topic }}知识 · {{ item.kb_name }} · 待处理 {{ item.hits - item.handled }} 次 · 最近 {{ time(item.last_seen) }}</span>
            <div><el-button @click="showKb(item.kb_name)">查看制度</el-button>
              <el-button type="primary" plain @click="resolve(item)">已补充并复测</el-button></div>
          </div>
          <el-empty v-if="!expired.length && !expiring.length && !board.gaps.length" description="暂无更新待办" />
        </el-tab-pane>
        <el-tab-pane label="我的无答案问题" name="questions">
          <p>只显示本人证据不足的问题，按相同提问汇总，展示次数最多的 30 项。</p>
          <el-table :data="board.questions" empty-text="暂无无答案问题">
            <el-table-column prop="kb_name" label="知识库" width="210" />
            <el-table-column prop="question" label="问题原文" />
            <el-table-column prop="hits" label="次数" width="80" />
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </SectionCard>
    <el-drawer :model-value="!!selected" size="min(1020px, 100%)" :title="selected?.title"
      :close-on-click-modal="false" :before-close="closeEditor" destroy-on-close>
      <PolicyEditor v-if="selected && scope.tenantId && scope.projectId" :key="selected.id"
        :current="selected" :versions="history" :tenant="scope.tenantId" :project="scope.projectId"
        @dirty="dirty = $event" @published="published" />
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessageBox } from "element-plus";
import ModuleHubBar from "@/components/ModuleHubBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import SectionCard from "@/components/SectionCard.vue";
import { policyApi, type Board, type Edition } from "@/api/policies";
import { useScopeStore } from "@/stores/scope";
import { useInboxLink } from "@/features/workspace/inboxLink";
import { formatApiErrorMessage } from "@/utils/errors";
import PolicyEditor from "./PolicyEditor.vue";

const scope = useScopeStore();
let incomingDocument = useInboxLink("doc");
const empty = (): Board => ({ editions: [], gaps: [], questions: [] });
const board = ref<Board>(empty());
const tab = ref("docs");
const search = ref("");
const filter = ref("all");
const error = ref("");
const selected = ref<Edition>();
const loading = ref(false);
const dirty = ref(false);
const current = computed(() => board.value.editions.filter(d => d.status === "published"));
const history = computed(() => board.value.editions.filter(d => d.document_id === selected.value?.document_id && d.status === "superseded"));
const expired = computed(() => current.value.filter(d => d.validity === "已失效"));
const expiring = computed(() => current.value.filter(d => d.validity === "即将失效"));
const visible = computed(() => current.value.filter(d => (filter.value === "all" || d.validity === filter.value)
  && [d.title, d.kb_name, d.category, ...d.tags].join(" ").toLowerCase().includes(search.value.trim().toLowerCase())));
const time = (iso: string | null) => iso ? new Date(iso).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false }) : "未设";
let seq = 0;

function show(value: string) {
  tab.value = "docs";
  filter.value = value;
  search.value = "";
}
function showKb(name: string) {
  show("all");
  search.value = name;
}
function open(doc: Edition) {
  dirty.value = false;
  selected.value = doc;
}
async function closeEditor(done: () => void) {
  if (dirty.value && !(await ElMessageBox.confirm("关闭会丢失本次未提交的修订，继续关闭？", "放弃修订").then(() => true, () => false))) return;
  selected.value = undefined;
  done();
}
function published() {
  selected.value = undefined;
  void refresh();
}

async function refresh() {
  const id = ++seq;
  const { tenantId, projectId } = scope;
  if (!tenantId || !projectId) return;
  loading.value = true;
  error.value = "";
  try {
    const result = await policyApi(tenantId, projectId).board();
    if (id === seq) board.value = result;
    if (id === seq && incomingDocument) {
      const match = current.value.find(doc => doc.document_id === incomingDocument);
      incomingDocument = "";
      if (match) open(match);
      else error.value = "制度已变化，请刷新待办。";
    }
  } catch (err) {
    if (id === seq) error.value = formatApiErrorMessage(err, "制度列表加载失败");
  } finally {
    if (id === seq) loading.value = false;
  }
}
async function resolve(item: Board["gaps"][number]) {
  const { tenantId, projectId, scopeEpoch } = scope;
  if (!tenantId || !projectId) return;
  try {
    await ElMessageBox.confirm(`确认已补充并复测「${item.topic}」的待办？`, "完成待办");
    if (scope.scopeEpoch !== scopeEpoch) return;
    await policyApi(tenantId, projectId).resolve(item);
    await refresh();
  } catch (err) {
    if (scope.scopeEpoch === scopeEpoch && err !== "cancel" && err !== "close") error.value = formatApiErrorMessage(err, "待办处理失败");
  }
}
watch(() => scope.scopeEpoch, (_, previous) => {
  if (previous !== undefined) incomingDocument = "";
  board.value = empty();
  selected.value = undefined;
  show("all");
  void refresh();
}, { immediate: true });
</script>

<style scoped>
.metrics { display: grid; grid-template-columns: repeat(auto-fit,minmax(170px,1fr)); gap: 14px; margin-bottom: 18px; }
.metrics button { padding: 16px 20px; text-align: left; border: 1px solid var(--el-border-color); border-radius: 10px; color: var(--el-text-color-regular); background: var(--el-bg-color); cursor: pointer; }
.metrics button:hover { border-color: var(--el-color-primary); }
.metrics strong { display: block; margin-top: 8px; font-size: 26px; color: var(--el-color-primary); }
.filters, .task { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; padding: 12px 0; }
.filters .el-input { max-width: 380px; }
.filters .el-select { width: 155px; }
.task { justify-content: space-between; border-bottom: 1px solid var(--el-border-color-light); }
small, p { color: var(--el-text-color-secondary); }
</style>
