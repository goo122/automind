<template>
  <div class="am-page-header">
    <div class="am-page-header-left">
      <h2>{{ title }}</h2>
      <p v-if="description" class="am-page-desc">{{ description }}</p>
    </div>
    <div v-if="$slots.actions" class="am-page-actions">
      <slot name="actions" />
    </div>
  </div>
</template>

<script setup lang="ts">
defineProps<{
  title: string;
  description?: string;
}>();
</script>

<style scoped>
.am-page-header {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 16px;
  margin-bottom: 18px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--am-border);
}

.am-page-header-left {
  min-width: 0;
}

.am-page-header h2 {
  margin: 0;
  font-size: 21px;
  font-weight: 700;
  letter-spacing: -0.015em;
  color: var(--am-text-strong);
  line-height: 1.3;
}

.am-page-desc {
  margin: 5px 0 0;
  color: var(--am-text-muted);
  font-size: 13px;
  line-height: 1.55;
}

.am-page-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
</style>
