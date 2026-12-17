<template>
  <div v-if="scopeStore.canViewTechDetails" class="am-tech-details">
    <button
      type="button"
      class="am-tech-toggle"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      <span class="am-tech-label">
        <AmIcon name="cpu" :size="13" />
        <span>{{ title }}</span>
      </span>
      <span class="am-tech-arrow">{{ expanded ? "收起" : "展开" }}</span>
    </button>
    <div v-if="expanded" class="am-tech-body">
      <slot />
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from "vue";
import AmIcon from "@/components/AmIcon.vue";
import { useScopeStore } from "@/stores/scope";

withDefaults(
  defineProps<{
    title?: string;
  }>(),
  {
    title: "查看技术详情（仅管理员可见）",
  },
);

const scopeStore = useScopeStore();
const expanded = ref(false);
</script>

<style scoped>
.am-tech-details {
  margin-top: 10px;
  border: 1px dashed var(--am-border-strong);
  border-radius: 10px;
  background: var(--am-surface-muted);
}

.am-tech-toggle {
  width: 100%;
  appearance: none;
  border: none;
  background: transparent;
  padding: 8px 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  color: var(--am-text-muted);
  cursor: pointer;
}

.am-tech-toggle:hover {
  color: var(--am-text-strong);
}

.am-tech-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.am-tech-arrow {
  color: var(--am-primary);
  font-weight: 500;
}

.am-tech-body {
  padding: 0 12px 12px;
  font-size: 12px;
  color: var(--am-text);
  line-height: 1.6;
}
</style>
