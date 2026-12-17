import { defineStore } from "pinia";
import { ref } from "vue";
import { createIdempotencyKey } from "@/api/client";
import { getChunk } from "@/api/knowledge";
import {
  listConversationMessages,
  listConversations,
  streamQueryKnowledgeBase,
  type StreamLatencyMetrics,
} from "@/api/qa";
import {
  type AnswerMode,
  ApiRequestError,
  type ChunkDetail,
  type CitationItem,
  type ConversationSummary,
  type MessageItem,
  type QueryFiltersInput,
} from "@/api/types";
import { useScopeStore } from "@/stores/scope";

const QA_MODE_STORAGE_KEY = "automind_qa_answer_mode";

function loadSavedAnswerMode(): AnswerMode {
  if (typeof window === "undefined") {
    return "strict_kb";
  }
  const saved = window.localStorage.getItem(QA_MODE_STORAGE_KEY);
  return saved === "hybrid" ? "hybrid" : "strict_kb";
}

export type QaRenderPhase = "idle" | "status" | "final";

export const QA_STAGE_LABELS = [
  "正在查找相关资料...",
  "正在核对文档依据...",
  "正在整理回答...",
] as const;

function sanitizeStageLabel(stage: string | undefined, rawLabel: string | undefined): string {
  if (stage === "retrieval" || stage === "retrieval_done") {
    return QA_STAGE_LABELS[1];
  }
  if (stage === "generate" || stage === "verify") {
    return QA_STAGE_LABELS[2];
  }
  if (rawLabel && !/[a-zA-Z_]{3,}/.test(rawLabel)) {
    return rawLabel;
  }
  return QA_STAGE_LABELS[0];
}

export const useQaStore = defineStore("qa", () => {
  const scopeStore = useScopeStore();

  const conversations = ref<ConversationSummary[]>([]);
  const activeConversationId = ref<string | null>(null);
  const answerMode = ref<AnswerMode>(loadSavedAnswerMode());
  const messages = ref<MessageItem[]>([]);
  const loadingConversations = ref(false);
  const loadingMessages = ref(false);

  // Stage 2 SSE-ready state machine: never render business text prior to "final"
  const renderPhase = ref<QaRenderPhase>("idle");
  const statusStageIndex = ref(0);
  const liveStageLabel = ref<string>(QA_STAGE_LABELS[0]);
  const streamingAnswer = ref<string>("");
  const submitting = ref(false);
  const pendingQuestion = ref<string | null>(null);
  const messageMetricsById = ref<Record<string, StreamLatencyMetrics>>({});

  const selectedCitation = ref<CitationItem | null>(null);
  const selectedChunk = ref<ChunkDetail | null>(null);
  const drawerVisible = ref(false);
  const loadingChunk = ref(false);
  const chunkError = ref<string | null>(null);

  let stageTimer: ReturnType<typeof setInterval> | null = null;

  function stopStageTimer(): void {
    if (stageTimer !== null) {
      clearInterval(stageTimer);
      stageTimer = null;
    }
  }

  function reset(): void {
    stopStageTimer();
    conversations.value = [];
    activeConversationId.value = null;
    messages.value = [];
    loadingConversations.value = false;
    loadingMessages.value = false;
    renderPhase.value = "idle";
    statusStageIndex.value = 0;
    liveStageLabel.value = QA_STAGE_LABELS[0];
    streamingAnswer.value = "";
    submitting.value = false;
    pendingQuestion.value = null;
    messageMetricsById.value = {};
    selectedCitation.value = null;
    selectedChunk.value = null;
    drawerVisible.value = false;
    loadingChunk.value = false;
    chunkError.value = null;
  }

  scopeStore.registerScopeResetHook(reset);

  async function loadConversations(kbId: string): Promise<void> {
    if (!scopeStore.tenantId || !scopeStore.projectId || !kbId) {
      conversations.value = [];
      return;
    }
    loadingConversations.value = true;
    try {
      const page = await listConversations(scopeStore.tenantId, scopeStore.projectId, kbId);
      conversations.value = page.items;
    } catch (err) {
      if (err instanceof ApiRequestError && (err.isAborted || err.isStaleScope)) {
        return;
      }
      throw err;
    } finally {
      loadingConversations.value = false;
    }
  }

  async function selectConversation(kbId: string, conversationId: string | null): Promise<void> {
    activeConversationId.value = conversationId;
    messages.value = [];
    if (!conversationId || !scopeStore.tenantId || !scopeStore.projectId || !kbId) {
      return;
    }
    loadingMessages.value = true;
    try {
      const page = await listConversationMessages(
        scopeStore.tenantId,
        scopeStore.projectId,
        kbId,
        conversationId,
      );
      messages.value = page.items;
    } catch (err) {
      if (err instanceof ApiRequestError && (err.isAborted || err.isStaleScope)) {
        return;
      }
      throw err;
    } finally {
      loadingMessages.value = false;
    }
  }

  function setAnswerMode(mode: AnswerMode): void {
    answerMode.value = mode;
    if (typeof window !== "undefined") {
      window.localStorage.setItem(QA_MODE_STORAGE_KEY, mode);
    }
  }

  function startNewConversation(): void {
    activeConversationId.value = null;
    messages.value = [];
    renderPhase.value = "idle";
  }

  async function askQuestion(
    kbId: string,
    question: string,
    filters?: QueryFiltersInput,
    topK = 5,
    modeOverride?: AnswerMode,
  ): Promise<void> {
    if (!scopeStore.tenantId || !scopeStore.projectId || submitting.value) {
      return;
    }
    const trimmed = question.trim();
    if (!trimmed) {
      return;
    }

    submitting.value = true;
    pendingQuestion.value = trimmed;
    renderPhase.value = "status";
    statusStageIndex.value = 0;
    liveStageLabel.value = QA_STAGE_LABELS[0];
    streamingAnswer.value = "";

    stopStageTimer();

    try {
      const idempotencyKey = createIdempotencyKey();
      const effectiveMode = modeOverride ?? answerMode.value;
      let latestMetrics: StreamLatencyMetrics | null = null;
      const result = await streamQueryKnowledgeBase(
        scopeStore.tenantId,
        scopeStore.projectId,
        kbId,
        {
          conversation_id: activeConversationId.value,
          question: trimmed,
          filters,
          top_k: topK,
          answer_mode: effectiveMode,
        },
        {
          idempotencyKey,
          signal: scopeStore.getAbortSignal(),
          onStage: (evt) => {
            liveStageLabel.value = sanitizeStageLabel(evt.stage, evt.label);
            if (evt.stage === "retrieval" || evt.stage === "retrieval_done") {
              statusStageIndex.value = 1;
            } else if (evt.stage === "generate" || evt.stage === "verify") {
              statusStageIndex.value = 2;
            }
          },
          onDelta: (delta) => {
            streamingAnswer.value += delta;
          },
          onMetrics: (metrics) => {
            latestMetrics = metrics;
          },
        },
      );

      if (latestMetrics) {
        messageMetricsById.value = {
          ...messageMetricsById.value,
          [result.message_id]: latestMetrics,
        };
      }

      activeConversationId.value = result.conversation_id;
      renderPhase.value = "final";

      await Promise.all([
        loadConversations(kbId),
        selectConversation(kbId, result.conversation_id),
      ]);
    } finally {
      stopStageTimer();
      submitting.value = false;
      pendingQuestion.value = null;
      streamingAnswer.value = "";
      liveStageLabel.value = QA_STAGE_LABELS[0];
      if (renderPhase.value === "status") {
        renderPhase.value = "idle";
      }
    }
  }

  async function openCitationDrawer(citation: CitationItem): Promise<void> {
    if (!scopeStore.tenantId || !scopeStore.projectId) {
      return;
    }
    selectedCitation.value = citation;
    selectedChunk.value = null;
    chunkError.value = null;
    drawerVisible.value = true;

    if (!citation.chunk_id) {
      chunkError.value = "该引用已脱敏或暂无可查看的原文片段。";
      return;
    }

    loadingChunk.value = true;
    try {
      selectedChunk.value = await getChunk(
        scopeStore.tenantId,
        scopeStore.projectId,
        citation.document_id,
        citation.version_id,
        citation.chunk_id,
      );
    } catch (err) {
      if (err instanceof ApiRequestError && (err.isAborted || err.isStaleScope)) {
        return;
      }
      if (err instanceof ApiRequestError && err.status === 404) {
        chunkError.value = "该版本原文已超过保留期限或已被管理员撤下，无法查看。";
      } else {
        chunkError.value = "加载引用原文失败，请稍后重试。";
      }
    } finally {
      loadingChunk.value = false;
    }
  }

  function closeCitationDrawer(): void {
    drawerVisible.value = false;
  }

  return {
    conversations,
    activeConversationId,
    answerMode,
    messages,
    loadingConversations,
    loadingMessages,
    renderPhase,
    statusStageIndex,
    liveStageLabel,
    streamingAnswer,
    submitting,
    pendingQuestion,
    messageMetricsById,
    selectedCitation,
    selectedChunk,
    drawerVisible,
    loadingChunk,
    chunkError,
    reset,
    setAnswerMode,
    loadConversations,
    selectConversation,
    startNewConversation,
    askQuestion,
    openCitationDrawer,
    closeCitationDrawer,
  };
});
