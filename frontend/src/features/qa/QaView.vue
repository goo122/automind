<template>
  <div class="qa-page">
    <ModuleHubBar hub="ai" />
    <div class="qa-workspace" :class="{ 'qa-workspace--collapsed': qaSidebarCollapsed }">
    <!-- 左侧对话列表 -->
    <aside v-show="!qaSidebarCollapsed" class="qa-sidebar">
      <div class="sidebar-top">
        <div class="kb-row">
          <el-select
            :model-value="knowledgeStore.selectedKbId ?? undefined"
            placeholder="选择知识库"
            size="small"
            style="flex: 1; min-width: 0"
            data-testid="qa-kb-selector"
            @change="handleKbChange"
          >
            <el-option
              v-for="kb in knowledgeStore.knowledgeBases"
              :key="kb.id"
              :label="kb.name"
              :value="kb.id"
            />
          </el-select>
          <el-button
            v-if="scopeStore.can(PERM_PROJECT_KB_READ) && knowledgeStore.selectedKbId"
            size="small"
            link
            type="primary"
            @click="router.push('/knowledge')"
          >
            查看资料
          </el-button>
        </div>

        <el-button
          type="primary"
          size="small"
          class="new-conv-btn"
          :disabled="!knowledgeStore.selectedKbId || qaStore.submitting"
          data-testid="new-conversation-btn"
          @click="qaStore.startNewConversation()"
        >
          ＋ 新对话
        </el-button>

        <el-input
          v-model="convSearch"
          size="small"
          clearable
          placeholder="搜索历史对话..."
        />
      </div>

      <div class="conv-list" v-loading="qaStore.loadingConversations">
        <div
          v-for="conv in filteredConversations"
          :key="conv.id"
          class="conv-item"
          :class="{ active: qaStore.activeConversationId === conv.id }"
          role="button"
          tabindex="0"
          data-testid="conversation-item"
          @click="handleSelectConversation(conv.id)"
          @keyup.enter="handleSelectConversation(conv.id)"
        >
          <div class="conv-title">{{ conv.title }}</div>
          <div class="conv-time">{{ formatRelativeTime(conv.updated_at) }}</div>
        </div>

        <el-empty
          v-if="!qaStore.loadingConversations && filteredConversations.length === 0"
          :description="convSearch.trim() ? '无匹配的历史对话' : '暂无历史对话'"
          :image-size="48"
        />
      </div>
    </aside>

    <!-- 主对话区 -->
    <section class="qa-main">
      <div class="qa-header">
        <div class="qa-header-title">
          <el-button
            size="small"
            plain
            @click="qaSidebarCollapsed = !qaSidebarCollapsed"
          >
            <AmIcon :name="qaSidebarCollapsed ? 'panel-left-open' : 'panel-left'" :size="14" class="mr-1" />
            {{ qaSidebarCollapsed ? "展开历史" : "收起历史" }}
          </el-button>
          <div>
            <h2>智能问答</h2>
            <p class="qa-sub">
              {{
                qaStore.answerMode === "hybrid"
                  ? "优先依据公司已发布资料作答，未覆盖时补充行业通用知识"
                  : "仅依据当前业务线已发布的制度资料作答"
              }}
            </p>
          </div>
        </div>
        <div class="qa-header-actions">
          <el-tooltip
            content="「仅公司资料」严格依据内部制度作答；「资料 + 通用知识」在未命中时补充行业参考"
            placement="bottom"
          >
            <el-radio-group
              :model-value="qaStore.answerMode"
              size="small"
              data-testid="qa-answer-mode-switch"
              @change="handleModeChange"
            >
              <el-radio-button value="strict_kb">仅公司资料</el-radio-button>
              <el-radio-button value="hybrid">资料 + 通用知识</el-radio-button>
            </el-radio-group>
          </el-tooltip>

          <el-button
            v-if="qaStore.activeConversationId"
            size="small"
            plain
            data-testid="refresh-messages-btn"
            @click="reloadCurrentMessages"
          >
            刷新
          </el-button>
        </div>
      </div>

      <div ref="threadRef" class="qa-thread" v-loading="qaStore.loadingMessages">
        <div
          v-if="
            !qaStore.loadingMessages &&
            qaStore.messages.length === 0 &&
            qaStore.renderPhase !== 'status'
          "
          class="qa-welcome-panel"
          data-testid="qa-welcome-panel"
        >
          <div class="welcome-badge-row">
            <span class="welcome-ai-badge">
              <AmIcon name="sparkles" :size="16" />
            </span>
            <span class="welcome-ai-label">AutoMind 制度知识助手</span>
          </div>
          <div class="welcome-title">有什么业务问题，尽管问我</div>
          <p class="welcome-desc">
            支持查询制度目录、车型参数、拍卖交割规则、车况定价、异地过户与售后延保政策。
          </p>
          <div class="starter-chips">
            <button
              v-for="starter in STARTER_QUESTIONS"
              :key="starter.question"
              type="button"
              class="starter-chip"
              :disabled="!knowledgeStore.selectedKbId || qaStore.submitting"
              data-testid="starter-question-chip"
              @click="handleStarterClick(starter.question)"
            >
              <div class="starter-top">
                <span class="starter-tag">{{ starter.tag }}</span>
                <AmIcon name="arrow-up-right" :size="13" class="starter-arrow" />
              </div>
              <span class="starter-title">{{ starter.title }}</span>
              <span class="starter-q">{{ starter.question }}</span>
            </button>
          </div>
        </div>

        <div
          v-for="(msg, msgIdx) in qaStore.messages"
          :key="msg.id"
          class="msg-row"
          :class="msg.role"
          :data-testid="msg.role === 'assistant' ? 'assistant-message' : 'user-message'"
        >
          <!-- 用户消息 -->
          <div v-if="msg.role === 'user'" class="bubble user-bubble">
            <div class="bubble-text">{{ msg.content }}</div>
          </div>

          <!-- 文档已撤下遮蔽 -->
          <div
            v-else-if="msg.status === 'source_withdrawn'"
            class="bubble withdrawn-bubble"
            data-testid="withdrawn-message-mask"
          >
            <el-alert
              type="warning"
              :closable="false"
              show-icon
              title="该回答引用的业务制度已被管理员撤下，内容已隐藏"
            />
          </div>

          <!-- 知识库暂无依据 -->
          <div
            v-else-if="msg.status === 'insufficient_evidence'"
            class="bubble refusal-bubble"
            data-testid="insufficient-evidence-bubble"
          >
            <div class="assistant-meta">
              <el-tag size="small" type="warning">知识库暂无依据</el-tag>
            </div>
            <div
              class="md-rendered"
              v-html="renderSafeMarkdown(msg.content || '当前业务资料中暂未找到足够依据回答该问题，请核实相关制度是否已上传并生效。')"
            />
            <div v-if="canRetryWithHybrid(msg, msgIdx)" class="refusal-hybrid-actions">
              <el-button
                size="small"
                type="primary"
                plain
                data-testid="retry-hybrid-btn"
                @click="handleRetryWithHybrid(msgIdx)"
              >
                用通用知识补充回答
              </el-button>
            </div>
            <TechDetails v-if="msg.model_revision">
              <div>模型版本：{{ msg.model_revision }}</div>
            </TechDetails>
          </div>

          <!-- 正常回答 -->
          <div v-else class="bubble assistant-bubble" data-testid="active-assistant-bubble">
            <el-alert
              v-if="msg.degraded_mode"
              type="warning"
              :closable="false"
              show-icon
              class="mb-2"
              data-testid="degraded-mode-banner"
              title="检索服务繁忙，本次回答精度可能略有下降"
            />

            <div class="assistant-meta">
              <div class="assistant-tags">
                <el-tag
                  v-if="msg.answer_source === 'general_knowledge'"
                  size="small"
                  type="info"
                  data-testid="general-knowledge-tag"
                >
                  通用知识补充 · 未引用内部资料
                </el-tag>
                <el-tag
                  v-else-if="msg.answer_source === 'kb_catalog'"
                  size="small"
                  type="primary"
                  data-testid="kb-catalog-tag"
                >
                  知识库目录
                </el-tag>
                <el-tag
                  v-else-if="msg.answer_source === 'assistant_guide'"
                  size="small"
                  type="primary"
                  data-testid="assistant-guide-tag"
                >
                  使用引导
                </el-tag>
                <el-tag v-else size="small" type="success" class="verified-tag">
                  已核对制度依据
                </el-tag>
              </div>
              <el-button
                v-if="msg.content"
                size="small"
                link
                class="copy-answer-btn"
                @click="copyAnswer(msg.content)"
              >
                <AmIcon name="copy" :size="12" class="mr-1" />
                复制回答
              </el-button>
            </div>

            <div v-if="msg.answer_source === 'general_knowledge'" class="general-disclaimer">
              以下内容结合行业通用知识生成，未匹配到内部制度文件，正式业务办理请以公司发布制度为准。
            </div>

            <div class="md-rendered" v-html="renderSafeMarkdown(msg.content)" />

            <div v-if="msg.citations.length > 0" class="citations-bar">
              <span class="citations-label">参考依据：</span>
              <button
                v-for="cite in msg.citations"
                :key="`${msg.id}-${cite.citation_label}-${cite.chunk_id ?? ''}`"
                type="button"
                class="citation-chip"
                :title="`版本 v${cite.version_no}${cite.page_start ? ` · 第 ${cite.page_start} 页` : ''}`"
                data-testid="citation-chip"
                @click="qaStore.openCitationDrawer(cite)"
              >
                <AmIcon name="file-text" :size="12" />
                <span>《{{ cite.display_name }}》 · v{{ cite.version_no }}</span>
                <span v-if="cite.page_start"> · 第{{ cite.page_start }}页</span>
                <span v-if="cite.source_state === 'superseded'" class="chip-history-tag">
                  旧版
                </span>
                <span class="cite-open-hint">查看原文</span>
              </button>
            </div>

            <TechDetails
              v-if="msg.model_revision || qaStore.messageMetricsById[msg.id]"
              title="查看响应详情（仅管理员可见）"
            >
              <div v-if="msg.model_revision">模型版本：{{ msg.model_revision }}</div>
              <div v-if="qaStore.messageMetricsById[msg.id]" data-testid="qa-stream-metrics">
                用时：{{ formatLatency(qaStore.messageMetricsById[msg.id].total_ms) }}
                （首阶段 {{ formatLatency(qaStore.messageMetricsById[msg.id].first_stage_ms) }}，首字
                {{ formatLatency(qaStore.messageMetricsById[msg.id].first_content_ms) }}）
              </div>
            </TechDetails>
          </div>
        </div>

        <!-- 回答生成中 -->
        <template v-if="qaStore.renderPhase === 'status' && qaStore.pendingQuestion">
          <div class="msg-row user">
            <div class="bubble user-bubble">
              <div class="bubble-text">{{ qaStore.pendingQuestion }}</div>
            </div>
          </div>
          <div class="msg-row assistant" data-testid="qa-loading-skeleton">
            <div class="bubble assistant-bubble">
              <div class="stage-status">
                <el-tag size="small" type="primary">处理中</el-tag>
                <span>{{ qaStore.liveStageLabel }}</span>
              </div>
              <div
                v-if="qaStore.streamingAnswer"
                class="md-rendered"
                v-html="renderSafeMarkdown(qaStore.streamingAnswer)"
              />
              <el-skeleton v-else :rows="3" animated />
            </div>
          </div>
        </template>
      </div>

      <!-- 输入区 -->
      <div class="qa-composer">
        <el-alert
          v-if="submitError"
          type="error"
          show-icon
          class="mb-2"
          data-testid="qa-submit-error"
          :title="submitError"
          @close="submitError = null"
        />

        <div class="composer-toolbar">
          <div class="scope-pills">
            <button
              v-for="pill in QUICK_SCOPES"
              :key="pill.value"
              type="button"
              class="scope-pill"
              :class="{ active: filterCategory === pill.value }"
              @click="filterCategory = pill.value"
            >
              {{ pill.label }}
            </button>
          </div>

          <el-popover placement="top-start" :width="340" trigger="click">
            <template #reference>
              <el-button size="small" plain>
                筛选范围{{ activeFilterCount > 0 ? ` (${activeFilterCount})` : "" }}
              </el-button>
            </template>
            <el-form label-position="top" size="small">
              <el-form-item label="限定业务分类">
                <el-input v-model="filterCategory" clearable placeholder="例如：拍卖交割制度" />
              </el-form-item>
              <el-form-item label="限定标签（多个用逗号分隔）">
                <el-input v-model="filterTags" clearable placeholder="例如：AM-X7, 过户" />
              </el-form-item>
              <el-checkbox v-model="includeExpired">包含已过期制度</el-checkbox>
            </el-form>
          </el-popover>

          <span v-if="activeFilterCount > 0" class="filter-active-hint">
            已启用筛选条件
            <el-button size="small" link type="primary" @click="clearFilters">清空筛选</el-button>
          </span>
        </div>

        <div
          v-if="qaStore.messages.length > 0 && !qaStore.submitting && knowledgeStore.selectedKbId"
          class="followup-row"
        >
          <span class="followup-label">追问快捷：</span>
          <button
            v-for="shortcut in FOLLOWUP_SHORTCUTS"
            :key="shortcut"
            type="button"
            class="followup-chip"
            @click="submitQuestionText(shortcut)"
          >
            {{ shortcut }}
          </button>
        </div>

        <div class="composer-box">
          <div class="input-row">
            <el-input
              v-model="questionInput"
              type="textarea"
              :rows="3"
              :maxlength="2000"
              show-word-limit
              placeholder="请输入业务问题，按 Enter 发送，Shift+Enter 换行"
              :disabled="!knowledgeStore.selectedKbId || qaStore.submitting"
              data-testid="qa-question-input"
              @keydown="handleComposerKeydown"
            />
            <el-button
              type="primary"
              class="send-btn"
              :loading="qaStore.submitting"
              :disabled="!canSubmit"
              data-testid="qa-send-btn"
              @click="handleAsk"
            >
              <AmIcon v-if="!qaStore.submitting" name="send" :size="14" class="mr-1" />
              {{ qaStore.submitting ? "正在回答..." : "发送" }}
            </el-button>
          </div>
        </div>
      </div>
    </section>

    <CitationDrawer />
    </div>
  </div>
</template>

<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import type { AnswerMode, MessageItem } from "@/api/types";
import AmIcon from "@/components/AmIcon.vue";
import TechDetails from "@/components/TechDetails.vue";
import ModuleHubBar from "@/components/ModuleHubBar.vue";
import CitationDrawer from "@/features/qa/CitationDrawer.vue";
import { useKnowledgeStore } from "@/stores/knowledge";
import { useQaStore } from "@/stores/qa";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";
import { formatRelativeTime } from "@/utils/format";
import { renderSafeMarkdown } from "@/utils/markdown";
import { PERM_PROJECT_KB_READ } from "@/utils/permissions";

const STARTER_QUESTIONS = [
  { tag: "资料盘点", title: "查看当前知识库目录", question: "这个知识库有哪些文档？" },
  {
    tag: "拍卖交割",
    title: "交割流程与时限要求",
    question: "拍卖交割手册中拍卖交割的具体流程和时限要求是什么？",
  },
  {
    tag: "车况评估",
    title: "新能源 SOH 定价影响",
    question: "新能源二手车电池健康度 SOH 如何影响评估定价？",
  },
  {
    tag: "过户开票",
    title: "异地过户与反向开票",
    question: "二手车异地过户和反向开票有什么注意事项？",
  },
] as const;

const QUICK_SCOPES = [
  { label: "全部制度", value: "" },
  { label: "拍卖交割", value: "拍卖交割制度" },
  { label: "质保售后", value: "质保政策" },
  { label: "车辆查定", value: "查定报告" },
] as const;

const FOLLOWUP_SHORTCUTS = ["总结办理步骤", "列出必备材料", "整理为对比要点"] as const;

const route = useRoute();
const router = useRouter();
const scopeStore = useScopeStore();
const knowledgeStore = useKnowledgeStore();
const qaStore = useQaStore();

const threadRef = ref<HTMLElement | null>(null);
const questionInput = ref("");
const convSearch = ref("");
const qaSidebarCollapsed = ref(false);
const filterCategory = ref("");
const filterTags = ref("");
const includeExpired = ref(false);
const submitError = ref<string | null>(null);

const filteredConversations = computed(() => {
  const q = convSearch.value.trim().toLowerCase();
  if (!q) return qaStore.conversations;
  return qaStore.conversations.filter((conv) => conv.title.toLowerCase().includes(q));
});

function clearFilters(): void {
  filterCategory.value = "";
  filterTags.value = "";
  includeExpired.value = false;
}

async function copyAnswer(content: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(content);
    ElMessage.success("已复制回答内容");
  } catch {
    ElMessage.warning("复制失败，请手动选中文本复制");
  }
}

const activeFilterCount = computed(() => {
  let count = 0;
  if (filterCategory.value.trim()) count += 1;
  if (filterTags.value.trim()) count += 1;
  if (includeExpired.value) count += 1;
  return count;
});

function handleModeChange(val: string | number | boolean | undefined): void {
  const mode: AnswerMode = val === "hybrid" ? "hybrid" : "strict_kb";
  qaStore.setAnswerMode(mode);
}

function canRetryWithHybrid(msg: MessageItem, msgIdx: number): boolean {
  if (qaStore.answerMode !== "strict_kb" || qaStore.submitting) {
    return false;
  }
  if (msg.content?.includes("提示词注入") || msg.content?.includes("越权指令")) {
    return false;
  }
  return msgIdx > 0 && qaStore.messages[msgIdx - 1]?.role === "user";
}

async function submitQuestionText(text: string, modeOverride?: AnswerMode): Promise<void> {
  if (!knowledgeStore.selectedKbId || qaStore.submitting) {
    return;
  }
  const trimmed = text.trim();
  if (!trimmed) {
    return;
  }
  submitError.value = null;

  const parsedTags = filterTags.value
    .split(/[,，]/)
    .map((t) => t.trim())
    .filter(Boolean);

  try {
    await qaStore.askQuestion(
      knowledgeStore.selectedKbId,
      trimmed,
      {
        category: filterCategory.value.trim() || undefined,
        tags: parsedTags.length > 0 ? parsedTags : undefined,
        include_expired: includeExpired.value,
      },
      5,
      modeOverride,
    );
  } catch (err) {
    submitError.value = formatApiErrorMessage(err, "提问失败，请稍后重试");
  }
}

async function handleStarterClick(starter: string): Promise<void> {
  await submitQuestionText(starter);
}

async function handleRetryWithHybrid(msgIdx: number): Promise<void> {
  const prevUserMsg = qaStore.messages[msgIdx - 1];
  if (!prevUserMsg || prevUserMsg.role !== "user" || !prevUserMsg.content) {
    return;
  }
  qaStore.setAnswerMode("hybrid");
  await submitQuestionText(prevUserMsg.content, "hybrid");
}

const canSubmit = computed(() => {
  const len = questionInput.value.trim().length;
  return Boolean(knowledgeStore.selectedKbId) && !qaStore.submitting && len >= 1 && len <= 2000;
});

function formatLatency(ms: number | null | undefined): string {
  if (ms == null) {
    return "-";
  }
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} 秒` : `${ms} 毫秒`;
}

async function consumeRouteQuestion(): Promise<void> {
  const q = typeof route.query.q === "string" ? route.query.q.trim() : "";
  if (!q || !knowledgeStore.selectedKbId) {
    return;
  }
  questionInput.value = q;
  await router.replace({ path: "/qa" });
  await handleAsk();
}

async function initQa(): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.projectId) {
    return;
  }
  try {
    await knowledgeStore.loadKnowledgeBases();
    if (knowledgeStore.selectedKbId) {
      await qaStore.loadConversations(knowledgeStore.selectedKbId);
      await consumeRouteQuestion();
    }
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "加载问答工作台失败"));
  }
}

async function handleKbChange(kbId: string): Promise<void> {
  knowledgeStore.selectKnowledgeBase(kbId);
  qaStore.startNewConversation();
  try {
    await qaStore.loadConversations(kbId);
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "切换知识库失败"));
  }
}

async function handleSelectConversation(convId: string): Promise<void> {
  if (!knowledgeStore.selectedKbId || qaStore.submitting) {
    return;
  }
  try {
    await qaStore.selectConversation(knowledgeStore.selectedKbId, convId);
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "加载历史对话失败"));
  }
}

async function reloadCurrentMessages(): Promise<void> {
  if (!knowledgeStore.selectedKbId || !qaStore.activeConversationId) {
    return;
  }
  try {
    await qaStore.selectConversation(knowledgeStore.selectedKbId, qaStore.activeConversationId);
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "刷新对话失败"));
  }
}

function handleComposerKeydown(event: KeyboardEvent | Event): void {
  if (!(event instanceof KeyboardEvent)) {
    return;
  }
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (canSubmit.value) {
      void handleAsk();
    }
  }
}

async function handleAsk(): Promise<void> {
  if (!canSubmit.value || !knowledgeStore.selectedKbId) {
    return;
  }
  const text = questionInput.value.trim();
  questionInput.value = "";
  await submitQuestionText(text);
}

function scrollThreadToBottom(): void {
  const el = threadRef.value;
  if (el) {
    el.scrollTop = el.scrollHeight;
  }
}

watch(
  () => [
    qaStore.activeConversationId,
    qaStore.messages.length,
    qaStore.streamingAnswer,
    qaStore.renderPhase,
  ],
  () => {
    void nextTick(() => scrollThreadToBottom());
  },
  { flush: "post" },
);

watch(
  () => [scopeStore.tenantId, scopeStore.projectId],
  () => {
    void initQa();
  },
);

onMounted(() => {
  void initQa();
});
</script>

<style scoped>
.qa-page {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.qa-workspace {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: 268px minmax(0, 1fr);
  gap: 16px;
  overflow: hidden;
}

.qa-workspace--collapsed {
  grid-template-columns: minmax(0, 1fr);
}

.qa-sidebar {
  height: 100%;
  min-height: 0;
  background: var(--am-surface);
  border: 1px solid var(--am-border);
  border-radius: var(--am-radius-card);
  box-shadow: var(--am-shadow-xs);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.sidebar-top {
  flex-shrink: 0;
  padding: 12px;
  border-bottom: 1px solid var(--am-border);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.kb-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.new-conv-btn {
  width: 100%;
}

.conv-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 8px;
}

.conv-item {
  padding: 10px 11px;
  border-radius: 9px;
  cursor: pointer;
  margin-bottom: 4px;
  border: 1px solid transparent;
  transition: background-color 0.14s ease, border-color 0.14s ease;
}

.conv-item:hover {
  background: var(--am-surface-muted);
}

.conv-item.active {
  background: linear-gradient(90deg, rgba(37, 99, 235, 0.12) 0%, rgba(37, 99, 235, 0.04) 100%);
  border-color: #bfdbfe;
}

.conv-title {
  font-size: 13px;
  font-weight: 500;
  color: var(--am-text-strong);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.conv-time {
  margin-top: 3px;
  font-size: 11px;
  color: var(--am-text-subtle);
}

.qa-main {
  height: 100%;
  min-height: 0;
  background: var(--am-surface);
  border: 1px solid var(--am-border);
  border-radius: var(--am-radius-card);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.qa-header {
  flex-shrink: 0;
  padding: 12px 18px;
  border-bottom: 1px solid var(--am-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.qa-header-title {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.qa-header-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.qa-header h2 {
  margin: 0;
  font-size: 18px;
  color: var(--am-text-strong);
}

.qa-sub {
  margin: 3px 0 0;
  font-size: 12px;
  color: var(--am-text-muted);
}

.qa-welcome-panel {
  margin: 24px auto;
  max-width: 740px;
  padding: 26px 28px;
  border-radius: 16px;
  background: var(--am-surface);
  border: 1px solid var(--am-border);
  box-shadow: var(--am-shadow-card);
}

.welcome-badge-row {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

.welcome-ai-badge {
  width: 28px;
  height: 28px;
  border-radius: 9px;
  background: var(--am-gradient-brand);
  color: #ffffff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.welcome-ai-label {
  font-size: 12px;
  font-weight: 700;
  color: var(--am-primary);
}

.welcome-title {
  font-size: 19px;
  font-weight: 800;
  color: var(--am-text-strong);
}

.welcome-desc {
  margin: 6px 0 18px;
  font-size: 13px;
  color: var(--am-text-muted);
  line-height: 1.55;
}

.starter-chips {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.starter-chip {
  padding: 13px 15px;
  border-radius: 12px;
  border: 1px solid var(--am-border);
  background: var(--am-surface-muted);
  cursor: pointer;
  text-align: left;
  display: flex;
  flex-direction: column;
  gap: 4px;
  transition: border-color 0.15s ease, background-color 0.15s ease, box-shadow 0.15s ease, transform 0.15s ease;
}

.starter-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
}

.starter-arrow {
  color: var(--am-text-subtle);
  opacity: 0;
  transition: opacity 0.15s ease, transform 0.15s ease;
}

.starter-chip:hover:not(:disabled) {
  border-color: #93c5fd;
  background: var(--am-primary-soft);
  box-shadow: var(--am-shadow-hover);
  transform: translateY(-1px);
}

.starter-chip:hover:not(:disabled) .starter-arrow {
  opacity: 1;
  color: var(--am-primary);
}

.starter-tag {
  display: inline-flex;
  align-self: flex-start;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--am-primary-soft);
  color: var(--am-primary);
  font-size: 11px;
  font-weight: 600;
}

.starter-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--am-text-strong);
}

.starter-q {
  font-size: 12px;
  color: var(--am-text-muted);
  line-height: 1.4;
}

.starter-chip:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.general-disclaimer {
  margin-bottom: 8px;
  padding: 6px 10px;
  border-radius: 6px;
  background: #f1f5f9;
  color: #475569;
  font-size: 12px;
  line-height: 1.45;
}

.refusal-hybrid-actions {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed #cbd5e1;
}

.qa-thread {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 16px 18px;
  background: #f8fafc;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.msg-row {
  display: flex;
}

.msg-row.user {
  justify-content: flex-end;
}

.msg-row.assistant {
  justify-content: flex-start;
}

.bubble {
  max-width: 82%;
  padding: 14px 18px;
  border-radius: 14px;
  font-size: 14px;
}

.user-bubble {
  background: var(--am-gradient-brand);
  color: #ffffff;
  border-bottom-right-radius: 4px;
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.2);
}

.bubble-text {
  white-space: pre-wrap;
  line-height: 1.55;
}

.assistant-bubble,
.refusal-bubble,
.withdrawn-bubble {
  background: var(--am-surface);
  border: 1px solid var(--am-border);
  box-shadow: var(--am-shadow-xs);
  color: var(--am-text-strong);
}

.assistant-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}

.assistant-tags {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.copy-answer-btn {
  font-size: 12px;
  color: var(--am-text-muted);
}

.copy-answer-btn:hover {
  color: var(--am-primary);
}

.verified-tag {
  background-color: #ecfdf5 !important;
  border-color: #34d399 !important;
  color: #065f46 !important;
  font-weight: 600;
}

.citations-bar {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed #cbd5e1;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.citations-label {
  font-size: 12px;
  color: var(--am-text-muted);
}

.citation-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid #93c5fd;
  background: #eff6ff;
  color: #1e40af;
  font-size: 12px;
  cursor: pointer;
}

.citation-chip:hover {
  background: #dbeafe;
}

.cite-open-hint {
  font-size: 11px;
  color: var(--am-primary);
  opacity: 0.75;
  margin-left: 2px;
}

.chip-history-tag {
  padding: 1px 6px;
  border-radius: 999px;
  background: #fef3c7;
  color: #92400e;
  font-size: 11px;
}

.stage-status {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
  font-size: 13px;
  color: #1e40af;
}

.qa-composer {
  flex-shrink: 0;
  padding: 10px 16px 12px;
  border-top: 1px solid var(--am-border);
  background: var(--am-surface);
}

.composer-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 10px;
  margin-bottom: 8px;
}

.scope-pills {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.scope-pill,
.followup-chip {
  appearance: none;
  border: 1px solid var(--am-border);
  background: var(--am-surface-muted);
  color: var(--am-text);
  border-radius: 999px;
  padding: 3px 10px;
  font-size: 12px;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease, color 0.15s ease;
}

.scope-pill:hover,
.followup-chip:hover {
  border-color: #93c5fd;
  background: #eff6ff;
  color: var(--am-primary);
}

.scope-pill.active {
  border-color: var(--am-primary);
  background: var(--am-primary-soft);
  color: var(--am-primary);
  font-weight: 600;
}

.followup-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
}

.followup-label {
  font-size: 12px;
  color: var(--am-text-muted);
}

.filter-active-hint {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--am-primary);
}

.composer-box {
  border: 1px solid var(--am-border);
  border-radius: 12px;
  padding: 8px;
  background: var(--am-surface-muted);
  transition: border-color 0.18s ease, box-shadow 0.18s ease, background-color 0.18s ease;
}

.composer-box:focus-within {
  border-color: var(--am-primary);
  background: var(--am-surface);
  box-shadow: 0 0 0 3px var(--am-primary-ring);
}

.composer-box :deep(.el-textarea__inner) {
  border: none !important;
  box-shadow: none !important;
  background: transparent;
  padding: 4px 6px;
}

.input-row {
  display: flex;
  gap: 10px;
  align-items: flex-end;
}

.send-btn {
  height: 74px;
  min-width: 104px;
}

.mr-1 {
  margin-right: 4px;
}

@media (max-width: 900px) {
  .qa-workspace {
    grid-template-columns: 1fr;
    grid-template-rows: 220px minmax(420px, 1fr);
    min-height: 660px;
  }

  .qa-workspace--collapsed {
    grid-template-rows: minmax(480px, 1fr);
  }

  .starter-chips {
    grid-template-columns: 1fr;
  }
}
</style>
