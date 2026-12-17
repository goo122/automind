<template>
  <div v-if="items.length > 0" class="am-suggestion-wrap">
    <span v-if="title" class="am-suggestion-title">{{ title }}</span>
    <div class="am-suggestion-row">
      <button
        v-for="item in items"
        :key="item"
        type="button"
        class="am-suggestion-chip"
        @click="$emit('select', item)"
      >
        <span>{{ item }}</span>
        <AmIcon name="arrow-up-right" :size="12" class="chip-arrow" />
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import AmIcon from "@/components/AmIcon.vue";

defineProps<{
  items: readonly string[];
  title?: string;
}>();

defineEmits<{
  select: [text: string];
}>();
</script>

<style scoped>
.am-suggestion-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.am-suggestion-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--am-text-muted);
}

.am-suggestion-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.am-suggestion-chip {
  appearance: none;
  border: 1px solid #dbeafe;
  background: #f8fbff;
  color: #1e40af;
  border-radius: 999px;
  padding: 6px 13px;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.4;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  transition: background-color 0.15s ease, border-color 0.15s ease, transform 0.14s ease;
  text-align: left;
}

.chip-arrow {
  opacity: 0.6;
  transition: transform 0.14s ease, opacity 0.14s ease;
}

.am-suggestion-chip:hover {
  background: var(--am-primary-soft);
  border-color: #93c5fd;
  transform: translateY(-1px);
}

.am-suggestion-chip:hover .chip-arrow {
  opacity: 1;
  transform: translate(1px, -1px);
}
</style>
