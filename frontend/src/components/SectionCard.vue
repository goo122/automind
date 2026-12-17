<template>
  <el-card shadow="never" v-loading="loading" class="am-section-card">
    <template v-if="title || $slots.extra" #header>
      <div class="am-card-head">
        <div class="am-card-title-wrap">
          <span class="am-card-accent" aria-hidden="true" />
          <span class="am-card-title">{{ title }}</span>
          <span v-if="subtitle" class="am-card-subtitle">{{ subtitle }}</span>
          <span v-if="badge !== undefined && badge !== null" class="am-card-badge">
            {{ badge }}
          </span>
        </div>
        <div v-if="$slots.extra" class="am-card-extra">
          <slot name="extra" />
        </div>
      </div>
    </template>
    <slot />
  </el-card>
</template>

<script setup lang="ts">
withDefaults(
  defineProps<{
    title?: string;
    subtitle?: string;
    badge?: number | string | null;
    loading?: boolean;
  }>(),
  {
    title: "",
    subtitle: "",
    badge: null,
    loading: false,
  },
);
</script>

<style scoped>
.am-section-card {
  background: var(--am-surface);
}

.am-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.am-card-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex-wrap: wrap;
}

.am-card-accent {
  width: 3px;
  height: 15px;
  border-radius: 999px;
  background: var(--am-gradient-brand);
  flex-shrink: 0;
}

.am-card-title {
  font-weight: 700;
  font-size: 15px;
  color: var(--am-text-strong);
}

.am-card-subtitle {
  font-size: 12px;
  color: var(--am-text-muted);
  font-weight: 400;
}

.am-card-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 22px;
  height: 20px;
  padding: 0 7px;
  border-radius: 999px;
  background: var(--am-primary-soft);
  border: 1px solid #bfdbfe;
  color: var(--am-primary);
  font-size: 11.5px;
  font-weight: 600;
}

.am-card-extra {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
</style>
