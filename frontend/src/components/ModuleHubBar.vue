<template>
  <nav v-if="items.length > 1" class="hub-nav" :aria-label="hubAriaLabel">
    <button
      v-for="item in items"
      :key="item.path"
      type="button"
      class="hub-nav-item"
      :class="{ active: route.path === item.path }"
      @click="router.push(item.path)"
    >
      <AmIcon :name="item.icon" :size="14" class="hub-nav-icon" />
      <span>{{ item.label }}</span>
      <span v-if="item.badge && item.badge > 0" class="hub-nav-badge">
        {{ item.badge }}
      </span>
    </button>
  </nav>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";
import AmIcon, { type AmIconName } from "@/components/AmIcon.vue";
import { useInboxStore } from "@/stores/inbox";
import { useScopeStore } from "@/stores/scope";
import {
  PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
  PERM_PROJECT_AUDIT_READ,
  PERM_PROJECT_DELIVERY,
  PERM_PROJECT_DISPOSITION_READ,
  PERM_PROJECT_DOC_UPLOAD,
  PERM_PROJECT_KB_MANAGE,
  PERM_PROJECT_KB_READ,
  PERM_PROJECT_MEMBER_READ,
  PERM_PROJECT_META_READ,
  PERM_PROJECT_QA_QUERY,
  PERM_TENANT_AUDIT_READ,
  PERM_TENANT_MEMBER_READ,
  type Permission,
} from "@/utils/permissions";

export type HubId = "ai" | "operations" | "analytics" | "knowledge" | "governance";

interface HubTabDef {
  label: string;
  path: string;
  icon: AmIconName;
  perms: readonly Permission[];
  allowPlatformAdmin?: boolean;
  badgeKey?: "unread" | "approvals";
}

const props = defineProps<{ hub: HubId }>();

const route = useRoute();
const router = useRouter();
const scope = useScopeStore();
const inbox = useInboxStore();

const HUB_LABELS: Record<HubId, string> = {
  ai: "AI 业务中枢视图切换",
  operations: "业务办理中心视图切换",
  analytics: "经营分析中心视图切换",
  knowledge: "知识与制度视图切换",
  governance: "系统管理视图切换",
};

const HUB_DEFS: Record<HubId, readonly HubTabDef[]> = {
  ai: [
    { label: "跨模块助手", path: "/assistant", icon: "sparkles", perms: [PERM_PROJECT_QA_QUERY] },
    { label: "制度问答", path: "/qa", icon: "message", perms: [PERM_PROJECT_QA_QUERY] },
    { label: "待办中心", path: "/inbox", icon: "inbox", perms: [PERM_PROJECT_META_READ], badgeKey: "unread" },
  ],
  operations: [
    { label: "审批与工单", path: "/agent", icon: "clipboard-check", perms: [PERM_PROJECT_QA_QUERY], badgeKey: "approvals" },
    { label: "库存处置", path: "/vehicle-disposition", icon: "car", perms: [PERM_PROJECT_DISPOSITION_READ] },
    { label: "交割台账", path: "/delivery", icon: "truck", perms: [PERM_PROJECT_DELIVERY] },
    { label: "售后接待", path: "/after-sales", icon: "wrench", perms: [PERM_PROJECT_AGENT_WORK_ORDER_CREATE] },
    { label: "质保理赔", path: "/claims", icon: "shield-check", perms: [PERM_PROJECT_AGENT_WORK_ORDER_CREATE] },
  ],
  analytics: [
    { label: "经营驾驶舱", path: "/dashboard", icon: "gauge", perms: [PERM_PROJECT_QA_QUERY, PERM_TENANT_AUDIT_READ] },
    { label: "经营决策", path: "/insights", icon: "trending-up", perms: [PERM_PROJECT_QA_QUERY] },
    { label: "经营报告", path: "/reports", icon: "file-text", perms: [PERM_PROJECT_QA_QUERY] },
    { label: "拍卖周报", path: "/auction-weekly", icon: "gavel", perms: [PERM_PROJECT_QA_QUERY] },
    { label: "经营问数", path: "/analytics", icon: "database", perms: [PERM_PROJECT_QA_QUERY] },
  ],
  knowledge: [
    { label: "知识库管理", path: "/knowledge", icon: "book-open", perms: [PERM_PROJECT_KB_READ] },
    { label: "制度更新", path: "/policies", icon: "file-edit", perms: [PERM_PROJECT_DOC_UPLOAD] },
  ],
  governance: [
    { label: "团队成员", path: "/members", icon: "users", perms: [PERM_TENANT_MEMBER_READ, PERM_PROJECT_MEMBER_READ] },
    { label: "企业接入", path: "/enterprise", icon: "plug", perms: [PERM_PROJECT_META_READ] },
    { label: "模型与预算", path: "/ai-settings", icon: "cpu", perms: [PERM_PROJECT_KB_MANAGE, PERM_TENANT_AUDIT_READ] },
    { label: "操作记录", path: "/audit", icon: "history", perms: [PERM_TENANT_AUDIT_READ, PERM_PROJECT_AUDIT_READ] },
    { label: "系统状态", path: "/system", icon: "activity", perms: [PERM_TENANT_AUDIT_READ], allowPlatformAdmin: true },
  ],
};

function isItemVisible(item: HubTabDef): boolean {
  if (item.allowPlatformAdmin && scope.isPlatformAdmin) {
    return true;
  }
  return scope.canAny(item.perms);
}

const hubAriaLabel = computed(() => HUB_LABELS[props.hub]);

const items = computed(() =>
  HUB_DEFS[props.hub]
    .filter((item) => isItemVisible(item))
    .map((item) => ({
      ...item,
      badge:
        item.badgeKey === "unread"
          ? (inbox.data?.unread ?? 0)
          : item.badgeKey === "approvals"
            ? scope.pendingApprovalsCount
            : 0,
    })),
);
</script>

<style scoped>
.hub-nav {
  display: inline-flex;
  align-self: flex-start;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  padding: 4px;
  border-radius: 11px;
  background: var(--am-surface-soft);
  border: 1px solid var(--am-border);
  margin-bottom: 16px;
  flex-shrink: 0;
  max-width: 100%;
}

.hub-nav-item {
  appearance: none;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: none;
  background: transparent;
  color: var(--am-text-muted);
  border-radius: 8px;
  padding: 7px 13px;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  outline: none;
  transition: color 0.15s ease, background-color 0.15s ease, box-shadow 0.15s ease;
}

.hub-nav-item:hover {
  color: var(--am-text-strong);
  background: rgba(255, 255, 255, 0.55);
}

.hub-nav-item.active {
  color: var(--am-primary);
  font-weight: 600;
  background: var(--am-surface);
  box-shadow: 0 1px 4px rgba(15, 23, 42, 0.08);
}

.hub-nav-icon {
  opacity: 0.8;
}

.hub-nav-item.active .hub-nav-icon {
  opacity: 1;
}

.hub-nav-item:focus-visible {
  box-shadow: 0 0 0 2px var(--am-primary-ring);
}

.hub-nav-badge {
  min-width: 17px;
  height: 17px;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--am-danger);
  color: #ffffff;
  font-size: 11px;
  font-weight: 600;
  line-height: 17px;
  text-align: center;
}
</style>
