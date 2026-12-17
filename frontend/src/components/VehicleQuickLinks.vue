<template>
  <div v-if="links.length > 0" class="vehicle-quick-links">
    <span class="vql-label">
      <AmIcon name="car" :size="13" />
      <span>同车直达：</span>
    </span>
    <button
      v-for="item in links"
      :key="item.key"
      type="button"
      class="vql-chip"
      @click="router.push({ path: item.path, query: item.query })"
    >
      <span>{{ item.label }}</span>
      <AmIcon name="arrow-up-right" :size="12" />
    </button>
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { useRouter } from "vue-router";
import AmIcon from "@/components/AmIcon.vue";
import { useScopeStore } from "@/stores/scope";
import {
  PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
  PERM_PROJECT_DELIVERY,
  PERM_PROJECT_DISPOSITION_READ,
  type Permission,
} from "@/utils/permissions";

const props = defineProps<{
  vin: string;
  dealNo?: string;
  current?: "disposition" | "delivery" | "after-sales" | "claims";
}>();

const router = useRouter();
const scope = useScopeStore();

const links = computed(() => {
  const vin = props.vin.trim();
  if (!vin) return [];
  const defs: Array<{
    key: "disposition" | "delivery" | "after-sales" | "claims";
    label: string;
    path: string;
    query: Record<string, string>;
    perm: Permission;
  }> = [
    {
      key: "disposition",
      label: "库存处置",
      path: "/vehicle-disposition",
      query: { vin },
      perm: PERM_PROJECT_DISPOSITION_READ,
    },
    {
      key: "delivery",
      label: "交割台账",
      path: "/delivery",
      query: props.dealNo ? { deal: props.dealNo } : { vin },
      perm: PERM_PROJECT_DELIVERY,
    },
    {
      key: "after-sales",
      label: "售后接待",
      path: "/after-sales",
      query: { requestVin: vin },
      perm: PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
    },
    {
      key: "claims",
      label: "质保理赔",
      path: "/claims",
      query: { claim: vin },
      perm: PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
    },
  ];
  return defs.filter((item) => item.key !== props.current && scope.can(item.perm));
});
</script>

<style scoped>
.vehicle-quick-links {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin: 8px 0 14px;
  padding: 8px 12px;
  border-radius: 10px;
  background: var(--am-surface-muted);
  border: 1px solid var(--am-border);
}

.vql-label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 600;
  color: var(--am-text-muted);
}

.vql-chip {
  appearance: none;
  border: 1px solid var(--am-border);
  background: var(--am-surface);
  color: var(--am-text);
  border-radius: 999px;
  padding: 3px 10px;
  font-size: 12px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
  transition: border-color 0.15s ease, color 0.15s ease, background-color 0.15s ease;
}

.vql-chip:hover {
  border-color: var(--am-primary);
  background: var(--am-primary-soft);
  color: var(--am-primary);
}
</style>
