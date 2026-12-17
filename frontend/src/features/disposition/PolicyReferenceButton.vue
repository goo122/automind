<template>
  <el-button link type="primary" :loading="loading" @click="inspect">
    《{{ reference.display_name }}》 v{{ reference.version_no }}
  </el-button>
  <el-dialog v-model="open" title="制度原文" width="min(660px, 94vw)">
    <el-alert v-if="chunk && (chunk.version_status === 'superseded' || hasExpired)"
      title="这条引用属于历史制度，请核对当前生效版本。" type="warning" :closable="false" show-icon />
    <p v-if="chunk?.section_path">{{ chunk.section_path }}</p>
    <pre v-if="chunk" class="policy-content">{{ chunk.content }}</pre>
  </el-dialog>
</template>

<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, ref, watch } from "vue";
import type { components } from "@/api/generated/schema";
import { getChunk } from "@/api/knowledge";
import type { ChunkDetail } from "@/api/types";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";

const props = defineProps<{ reference: components["schemas"]["DispositionPolicyEvidence"] }>();
const scope = useScopeStore();
const open = ref(false);
const loading = ref(false);
const chunk = ref<ChunkDetail | null>(null);
const hasExpired = computed(() => Boolean(chunk.value?.effective_to
  && Date.parse(chunk.value.effective_to) < Date.now()));

async function inspect() {
  const { tenantId, projectId, scopeEpoch } = scope;
  if (!tenantId || !projectId || loading.value) return;
  loading.value = true;
  const { document_id, version_id, chunk_id } = props.reference;
  try {
    const result = await getChunk(tenantId, projectId, document_id, version_id, chunk_id);
    if (scope.scopeEpoch === scopeEpoch && chunk_id === props.reference.chunk_id) {
      chunk.value = result;
      open.value = true;
    }
  } catch (error) {
    if (scope.scopeEpoch === scopeEpoch) {
      ElMessage.error(formatApiErrorMessage(error, "此制度已撤回或当前无法查看"));
    }
  } finally {
    loading.value = false;
  }
}

watch(() => [scope.scopeEpoch, props.reference.chunk_id], () => {
  open.value = false;
  chunk.value = null;
});
</script>

<style scoped>
.policy-content { white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
