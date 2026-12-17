<template>
  <el-drawer
    :model-value="qaStore.drawerVisible"
    title="引用原文"
    size="540px"
    data-testid="citation-drawer"
    @close="qaStore.closeCitationDrawer"
  >
    <template v-if="qaStore.selectedCitation">
      <div class="citation-meta-header">
        <div class="meta-title-row">
          <strong data-testid="drawer-doc-name">{{ qaStore.selectedCitation.display_name }}</strong>
          <el-tag size="small" type="info" data-testid="drawer-version-tag">
            v{{ qaStore.selectedCitation.version_no }}
          </el-tag>
          <el-tag
            v-if="isSupersededHistory"
            size="small"
            type="warning"
            data-testid="history-version-badge"
          >
            历史版本
          </el-tag>
        </div>
        <div class="meta-sub-row">
          <span>章节：{{ displaySectionPath }}</span>
          <span v-if="displayPageRange"> · {{ displayPageRange }}</span>
        </div>
        <div class="meta-sub-row">
          <span>分类：{{ qaStore.selectedCitation.category || "未分类" }}</span>
          <span v-if="qaStore.selectedCitation.tags.length">
            · 标签：{{ qaStore.selectedCitation.tags.join("、") }}
          </span>
        </div>
      </div>

      <el-alert
        v-if="isSupersededHistory"
        type="warning"
        :closable="false"
        show-icon
        class="mb-4"
        title="该内容来自旧版本制度，请以当前最新版本为准。"
      />

      <el-skeleton v-if="qaStore.loadingChunk" :rows="6" animated />

      <el-alert
        v-else-if="qaStore.chunkError"
        type="warning"
        :closable="false"
        show-icon
        data-testid="drawer-chunk-error"
        :title="qaStore.chunkError"
      />

      <div
        v-else-if="qaStore.selectedChunk"
        class="chunk-content-box md-rendered"
        data-testid="drawer-chunk-content"
        v-html="renderedChunkHtml"
      />
    </template>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { useQaStore } from "@/stores/qa";
import { renderSafeMarkdown } from "@/utils/markdown";

const qaStore = useQaStore();

const isSupersededHistory = computed(
  () =>
    qaStore.selectedCitation?.source_state === "superseded" ||
    qaStore.selectedChunk?.version_status === "superseded",
);

const displaySectionPath = computed(
  () => qaStore.selectedChunk?.section_path || qaStore.selectedCitation?.section_path || "-",
);

const displayPageRange = computed(() => {
  const start = qaStore.selectedChunk?.page_start ?? qaStore.selectedCitation?.page_start;
  const end = qaStore.selectedChunk?.page_end ?? qaStore.selectedCitation?.page_end;
  if (!start) return "";
  return end && end !== start ? `第 ${start}-${end} 页` : `第 ${start} 页`;
});

const renderedChunkHtml = computed(() =>
  renderSafeMarkdown(qaStore.selectedChunk?.content ?? ""),
);
</script>

<style scoped>
.citation-meta-header {
  padding: 12px;
  border-radius: 8px;
  background: var(--am-surface-muted);
  border: 1px solid var(--am-border);
  margin-bottom: 14px;
}

.meta-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 6px;
}

.meta-sub-row {
  font-size: 12px;
  color: var(--am-text-muted);
  margin-top: 3px;
}

.chunk-content-box {
  padding: 14px;
  border-radius: 8px;
  border: 1px solid var(--am-border);
  background: var(--am-surface);
  font-size: 14px;
}
</style>
