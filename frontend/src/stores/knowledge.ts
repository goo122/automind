import { defineStore } from "pinia";
import { ref } from "vue";
import {
  createKnowledgeBase,
  listDocumentVersions,
  listDocuments,
  listKnowledgeBases,
  retryJob,
  withdrawDocument,
  type DocumentFilterParams,
} from "@/api/knowledge";
import {
  ApiRequestError,
  type DocumentDetail,
  type DocumentVersionSummary,
  type KnowledgeBaseDetail,
} from "@/api/types";
import { useScopeStore } from "@/stores/scope";

export const useKnowledgeStore = defineStore("knowledge", () => {
  const scopeStore = useScopeStore();

  const knowledgeBases = ref<KnowledgeBaseDetail[]>([]);
  const selectedKbId = ref<string | null>(null);
  const documents = ref<DocumentDetail[]>([]);
  const loadingKbs = ref(false);
  const loadingDocs = ref(false);
  const filters = ref<DocumentFilterParams>({
    category: "",
    tag: "",
    status: "",
  });

  const activeVersions = ref<DocumentVersionSummary[]>([]);
  const loadingVersions = ref(false);

  function reset(): void {
    knowledgeBases.value = [];
    selectedKbId.value = null;
    documents.value = [];
    activeVersions.value = [];
    filters.value = { category: "", tag: "", status: "" };
    loadingKbs.value = false;
    loadingDocs.value = false;
    loadingVersions.value = false;
  }

  scopeStore.registerScopeResetHook(reset);

  async function loadKnowledgeBases(): Promise<void> {
    if (!scopeStore.tenantId || !scopeStore.projectId) {
      reset();
      return;
    }
    loadingKbs.value = true;
    try {
      const page = await listKnowledgeBases(scopeStore.tenantId, scopeStore.projectId);
      knowledgeBases.value = page.items;
      const preferred =
        selectedKbId.value && page.items.some((k) => k.id === selectedKbId.value)
          ? selectedKbId.value
          : scopeStore.activeKnowledgeBaseId &&
              page.items.some((k) => k.id === scopeStore.activeKnowledgeBaseId)
            ? scopeStore.activeKnowledgeBaseId
            : page.items[0]?.id ?? null;
      selectedKbId.value = preferred;
      scopeStore.setActiveKnowledgeBase(preferred);
    } catch (err) {
      if (err instanceof ApiRequestError && (err.isAborted || err.isStaleScope)) {
        return;
      }
      throw err;
    } finally {
      loadingKbs.value = false;
    }
  }

  async function addKnowledgeBase(name: string, description: string): Promise<KnowledgeBaseDetail> {
    if (!scopeStore.tenantId || !scopeStore.projectId) {
      throw new Error("未选择租户或项目空间");
    }
    const created = await createKnowledgeBase(scopeStore.tenantId, scopeStore.projectId, {
      name,
      description,
    });
    knowledgeBases.value = [created, ...knowledgeBases.value];
    selectedKbId.value = created.id;
    scopeStore.setActiveKnowledgeBase(created.id);
    return created;
  }

  async function loadDocuments(overrideFilters?: DocumentFilterParams): Promise<void> {
    if (!scopeStore.tenantId || !scopeStore.projectId || !selectedKbId.value) {
      documents.value = [];
      return;
    }
    if (overrideFilters) {
      filters.value = { ...filters.value, ...overrideFilters };
    }
    loadingDocs.value = true;
    try {
      const page = await listDocuments(
        scopeStore.tenantId,
        scopeStore.projectId,
        selectedKbId.value,
        filters.value,
      );
      documents.value = page.items;
    } catch (err) {
      if (err instanceof ApiRequestError && (err.isAborted || err.isStaleScope)) {
        return;
      }
      throw err;
    } finally {
      loadingDocs.value = false;
    }
  }

  async function loadVersions(documentId: string): Promise<void> {
    if (!scopeStore.tenantId || !scopeStore.projectId) {
      activeVersions.value = [];
      return;
    }
    loadingVersions.value = true;
    try {
      const page = await listDocumentVersions(
        scopeStore.tenantId,
        scopeStore.projectId,
        documentId,
      );
      activeVersions.value = page.items;
    } catch (err) {
      if (err instanceof ApiRequestError && (err.isAborted || err.isStaleScope)) {
        return;
      }
      throw err;
    } finally {
      loadingVersions.value = false;
    }
  }

  async function retryDocumentJob(jobId: string): Promise<void> {
    if (!scopeStore.tenantId || !scopeStore.projectId) {
      return;
    }
    await retryJob(scopeStore.tenantId, scopeStore.projectId, jobId);
    await loadDocuments();
  }

  async function removeDocument(documentId: string, revision: number): Promise<void> {
    if (!scopeStore.tenantId || !scopeStore.projectId) {
      return;
    }
    await withdrawDocument(scopeStore.tenantId, scopeStore.projectId, documentId, revision);
    await loadDocuments();
  }

  function selectKnowledgeBase(kbId: string): void {
    selectedKbId.value = kbId;
    scopeStore.setActiveKnowledgeBase(kbId);
    documents.value = [];
  }

  function hasActiveJobs(): boolean {
    return documents.value.some((doc) => {
      const status = doc.latest_job?.status;
      return status === "queued" || status === "running";
    });
  }

  return {
    knowledgeBases,
    selectedKbId,
    documents,
    loadingKbs,
    loadingDocs,
    filters,
    activeVersions,
    loadingVersions,
    reset,
    loadKnowledgeBases,
    addKnowledgeBase,
    loadDocuments,
    loadVersions,
    retryDocumentJob,
    removeDocument,
    selectKnowledgeBase,
    hasActiveJobs,
  };
});
