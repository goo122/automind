<template>
  <el-tag :type="tagType" :size="size" :effect="effect" class="status-tag">
    <span v-if="dot" class="status-dot" :style="{ backgroundColor: dotColor }" />
    <span>{{ displayLabel }}</span>
  </el-tag>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { getDotColor, getLabel, getTagType, type LabelKind } from "@/utils/labels";

const props = withDefaults(
  defineProps<{
    kind: LabelKind;
    value: string | null | undefined;
    size?: "small" | "default" | "large";
    effect?: "light" | "plain" | "dark";
    dot?: boolean;
    fallback?: string;
  }>(),
  {
    size: "small",
    effect: "light",
    dot: true,
    fallback: "其他",
  },
);

const displayLabel = computed(() => getLabel(props.kind, props.value, props.fallback));
const tagType = computed(() => getTagType(props.kind, props.value));
const dotColor = computed(() => getDotColor(props.kind, props.value));
</script>

<style scoped>
.status-tag {
  border-radius: 999px;
  font-weight: 500;
}

.status-tag :deep(.el-tag__content) {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.status-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
}
</style>
