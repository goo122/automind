<template>
  <el-drawer
    :model-value="visible"
    :title="mode === 'create' ? '上传文档' : `上传新版本 · ${targetDocument?.title ?? ''}`"
    size="500px"
    :close-on-click-modal="!uploading"
    @close="handleClose"
  >
    <el-alert
      v-if="mode === 'version' && targetDocument"
      type="info"
      :closable="false"
      show-icon
      class="mb-4"
      title="新版本处理完成前，当前已生效版本将继续用于智能问答，不会中断服务。"
    />

    <el-alert
      v-if="errorMessage"
      type="error"
      show-icon
      class="mb-4"
      :title="errorMessage"
      @close="errorMessage = null"
    />

    <el-form label-position="top" :disabled="uploading" @submit.prevent="handleSubmit">
      <el-form-item label="选择文件（支持 PDF / Word / Markdown / TXT，最大 20MB）" required>
        <div class="upload-dropzone">
          <input
            ref="fileInputRef"
            type="file"
            accept=".pdf,.docx,.md,.markdown,.txt"
            data-testid="upload-file-input"
            class="upload-file-native"
            @change="handleFileChange"
          />
          <div v-if="selectedFile" class="file-meta">
            已选择：<strong>{{ selectedFile.name }}</strong>（{{ (selectedFile.size / 1024).toFixed(1) }} KB）
          </div>
          <div v-else class="file-hint">点击上方选择本地业务文档</div>
        </div>
      </el-form-item>

      <el-form-item v-if="mode === 'create'" label="文档标题" required>
        <el-input
          v-model="form.title"
          placeholder="例如：2026年二手车拍卖交割操作手册"
          data-testid="upload-title-input"
        />
      </el-form-item>

      <el-form-item label="展示名称">
        <el-input
          v-model="form.displayName"
          placeholder="默认同文档标题，用于问答引用展示"
          data-testid="upload-display-name-input"
        />
      </el-form-item>

      <el-form-item label="业务分类">
        <el-input
          v-model="form.category"
          placeholder="例如：拍卖交割制度 / 售后索赔 / 质保政策"
          data-testid="upload-category-input"
        />
      </el-form-item>

      <el-form-item label="业务标签（多个标签用逗号分隔）">
        <el-input
          v-model="form.tagsInput"
          placeholder="例如：AM-X7, 2026款, 交割保证金"
          data-testid="upload-tags-input"
        />
      </el-form-item>

      <el-row :gutter="12">
        <el-col :span="12">
          <el-form-item label="生效起始日期（可选）">
            <el-date-picker
              v-model="form.effectiveFrom"
              type="datetime"
              value-format="YYYY-MM-DDTHH:mm:ss[Z]"
              placeholder="选择生效时间"
              style="width: 100%"
            />
          </el-form-item>
        </el-col>
        <el-col :span="12">
          <el-form-item label="生效截止日期（可选）">
            <el-date-picker
              v-model="form.effectiveTo"
              type="datetime"
              value-format="YYYY-MM-DDTHH:mm:ss[Z]"
              placeholder="选择截止时间"
              style="width: 100%"
            />
          </el-form-item>
        </el-col>
      </el-row>

      <el-progress
        v-if="uploading"
        :percentage="uploadPercent"
        :stroke-width="10"
        class="mb-4"
      />
    </el-form>

    <template #footer>
      <div class="drawer-footer">
        <el-button :disabled="uploading" @click="handleClose">取消</el-button>
        <el-button
          type="primary"
          :loading="uploading"
          :disabled="!selectedFile"
          data-testid="upload-submit-btn"
          @click="handleSubmit"
        >
          {{ uploading ? "正在上传..." : "上传" }}
        </el-button>
      </div>
    </template>
  </el-drawer>
</template>

<script setup lang="ts">
import { ElMessage } from "element-plus";
import { reactive, ref, watch } from "vue";
import { createIdempotencyKey } from "@/api/client";
import { uploadDocument, uploadDocumentVersion } from "@/api/knowledge";
import { ApiRequestError, type DocumentDetail } from "@/api/types";
import { useScopeStore } from "@/stores/scope";
import { formatApiErrorMessage } from "@/utils/errors";

const MAX_BYTES = 20 * 1024 * 1024;

const props = defineProps<{
  visible: boolean;
  mode: "create" | "version";
  kbId: string | null;
  targetDocument: DocumentDetail | null;
}>();

const emit = defineEmits<{
  (e: "update:visible", val: boolean): void;
  (e: "uploaded"): void;
  (e: "conflict"): void;
}>();

const scopeStore = useScopeStore();
const fileInputRef = ref<HTMLInputElement | null>(null);
const selectedFile = ref<File | null>(null);
const uploading = ref(false);
const uploadPercent = ref(0);
const errorMessage = ref<string | null>(null);
const currentAttemptKey = ref<string | null>(null);

const form = reactive({
  title: "",
  displayName: "",
  category: "",
  tagsInput: "",
  effectiveFrom: null as string | null,
  effectiveTo: null as string | null,
});

function resetForm(): void {
  selectedFile.value = null;
  uploadPercent.value = 0;
  errorMessage.value = null;
  currentAttemptKey.value = null;
  if (fileInputRef.value) {
    fileInputRef.value.value = "";
  }
  if (props.mode === "version" && props.targetDocument) {
    const snap = props.targetDocument.published_version ?? props.targetDocument.desired_version;
    form.title = props.targetDocument.title;
    form.displayName = snap?.display_name ?? props.targetDocument.title;
    form.category = snap?.category ?? "";
    form.tagsInput = (snap?.tags ?? []).join(", ");
    form.effectiveFrom = snap?.effective_from ?? null;
    form.effectiveTo = snap?.effective_to ?? null;
  } else {
    form.title = "";
    form.displayName = "";
    form.category = "";
    form.tagsInput = "";
    form.effectiveFrom = null;
    form.effectiveTo = null;
  }
}

watch(
  () => [props.visible, props.mode, props.targetDocument?.id],
  () => {
    if (props.visible) {
      resetForm();
    }
  },
);

function handleFileChange(event: Event): void {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0] ?? null;
  errorMessage.value = null;
  currentAttemptKey.value = null;
  if (!file) {
    selectedFile.value = null;
    return;
  }
  if (file.size > MAX_BYTES) {
    errorMessage.value = "文件大小不能超过 20MB，请压缩或拆分后再上传。";
    input.value = "";
    selectedFile.value = null;
    return;
  }
  selectedFile.value = file;
  if (props.mode === "create" && !form.title) {
    form.title = file.name.replace(/\.[^.]+$/, "");
  }
}

function parseTags(raw: string): string[] {
  return raw
    .split(/[,，]/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function handleClose(): void {
  if (uploading.value) {
    return;
  }
  emit("update:visible", false);
}

async function handleSubmit(): Promise<void> {
  if (uploading.value || !scopeStore.tenantId || !scopeStore.projectId) {
    return;
  }
  if (!selectedFile.value) {
    errorMessage.value = "请先选择要上传的文件。";
    return;
  }
  if (props.mode === "create" && !form.title.trim()) {
    errorMessage.value = "请输入文档标题。";
    return;
  }

  uploading.value = true;
  uploadPercent.value = 0;
  errorMessage.value = null;
  if (!currentAttemptKey.value) {
    currentAttemptKey.value = createIdempotencyKey();
  }

  try {
    const commonParams = {
      file: selectedFile.value,
      displayName: form.displayName.trim() || undefined,
      category: form.category.trim() || undefined,
      tags: parseTags(form.tagsInput),
      effectiveFrom: form.effectiveFrom,
      effectiveTo: form.effectiveTo,
      idempotencyKey: currentAttemptKey.value,
      onProgress: (pct: number) => {
        uploadPercent.value = pct;
      },
    };

    if (props.mode === "create") {
      if (!props.kbId) {
        errorMessage.value = "请先选择一个知识库。";
        return;
      }
      await uploadDocument(scopeStore.tenantId, scopeStore.projectId, props.kbId, {
        ...commonParams,
        title: form.title.trim(),
      });
      ElMessage.success("上传成功，正在后台处理，完成后自动生效");
    } else {
      if (!props.targetDocument) {
        return;
      }
      await uploadDocumentVersion(
        scopeStore.tenantId,
        scopeStore.projectId,
        props.targetDocument.id,
        props.targetDocument.revision,
        commonParams,
      );
      ElMessage.success("新版本已上传，处理完成后将自动替换生效");
    }

    emit("update:visible", false);
    emit("uploaded");
  } catch (err) {
    if (err instanceof ApiRequestError && (err.status === 409 || err.status === 412)) {
      errorMessage.value = "文档已被他人更新，请关闭抽屉刷新列表后重试。";
      emit("conflict");
    } else {
      errorMessage.value = formatApiErrorMessage(err, "上传未成功");
    }
  } finally {
    uploading.value = false;
  }
}
</script>

<style scoped>
.upload-dropzone {
  width: 100%;
  padding: 14px;
  border: 1px dashed var(--am-border-strong);
  border-radius: 8px;
  background: var(--am-surface-muted);
}

.upload-file-native {
  width: 100%;
  font-size: 13px;
}

.file-meta {
  margin-top: 8px;
  font-size: 12px;
  color: var(--am-text);
}

.file-hint {
  margin-top: 6px;
  font-size: 12px;
  color: var(--am-text-subtle);
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
