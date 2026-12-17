<template>
  <el-container class="enterprise-shell">
    <el-header class="shell-header">
      <div class="header-left">
        <button
          type="button"
          class="aside-toggle-btn"
          :title="sidebarCollapsed ? '展开导航栏' : '收起导航栏'"
          :aria-label="sidebarCollapsed ? '展开导航栏' : '收起导航栏'"
          @click="navPrefs.toggleSidebar()"
        >
          <AmIcon :name="sidebarCollapsed ? 'panel-left-open' : 'panel-left'" :size="16" />
        </button>

        <button type="button" class="brand-link" @click="router.push('/workspace')">
          <AmIcon name="brand" :size="26" />
          <span class="brand-text">
            <span class="brand-title">AutoMind</span>
            <span class="brand-sub">汽车业务智能助手</span>
          </span>
        </button>

        <div v-if="currentNavItem" class="header-breadcrumb">
          <span class="breadcrumb-sep">/</span>
          <span v-if="currentNavItem.hub !== 'workspace'" class="breadcrumb-hub">
            {{ currentNavItem.hubTitle }}
          </span>
          <span v-if="currentNavItem.hub !== 'workspace'" class="breadcrumb-sep">/</span>
          <span class="breadcrumb-page">{{ currentNavItem.label }}</span>
          <el-tooltip
            v-if="currentNavItem.hub !== 'workspace'"
            :content="navPrefs.isPinned(currentNavItem.path) ? '取消收藏此页面' : '收藏到侧边栏快捷区'"
            placement="bottom"
          >
            <button
              type="button"
              class="pin-page-btn"
              :class="{ 'is-pinned': navPrefs.isPinned(currentNavItem.path) }"
              :aria-label="navPrefs.isPinned(currentNavItem.path) ? '取消收藏' : '收藏页面'"
              @click="navPrefs.togglePin(currentNavItem.path)"
            >
              <AmIcon
                :name="navPrefs.isPinned(currentNavItem.path) ? 'star-filled' : 'star'"
                :size="14"
              />
            </button>
          </el-tooltip>
        </div>
      </div>

      <div class="header-switchers">
        <div class="switcher-pill">
          <span class="switcher-label">当前业务线</span>
          <el-select
            :model-value="scopeStore.tenantId ?? undefined"
            placeholder="选择集团"
            size="small"
            style="width: 150px"
            data-testid="tenant-switcher"
            @change="handleTenantChange"
          >
            <el-option
              v-for="tenant in scopeStore.tenants"
              :key="tenant.id"
              :label="tenant.name"
              :value="tenant.id"
            />
          </el-select>
          <span class="switcher-sep">/</span>
          <el-select
            :model-value="scopeStore.projectId ?? undefined"
            placeholder="选择业务线"
            size="small"
            style="width: 190px"
            data-testid="project-switcher"
            :disabled="scopeStore.projects.length === 0"
            @change="handleProjectChange"
          >
            <el-option
              v-for="project in scopeStore.projects"
              :key="project.id"
              :label="project.name"
              :value="project.id"
            />
          </el-select>
        </div>

        <el-button
          v-if="scopeStore.can(PERM_TENANT_PROJECT_CREATE)"
          size="small"
          class="new-biz-btn"
          @click="openCreateProjectDialog"
        >
          + 新建业务线
        </el-button>
      </div>

      <div class="header-user">
        <button
          type="button"
          class="quick-jump-trigger"
          @click="openQuickJump()"
        >
          <AmIcon name="search" :size="14" class="trigger-icon" />
          <span class="trigger-text">快速跳转 / 搜车架号...</span>
          <kbd>Ctrl+K</kbd>
        </button>

        <el-tooltip content="打开 AI 业务副驾驶 (Alt+A)" placement="bottom">
          <button
            v-if="scopeStore.projectId && scopeStore.can(PERM_PROJECT_QA_QUERY)"
            type="button"
            class="copilot-btn"
            @click="copilotOpen = true"
          >
            <AmIcon name="sparkles" :size="14" />
            <span>AI 副驾驶</span>
          </button>
        </el-tooltip>

        <el-tooltip content="待办中心 · 未读提醒" placement="bottom">
          <button
            v-if="scopeStore.projectId && scopeStore.can(PERM_PROJECT_META_READ)"
            type="button"
            class="bell-btn"
            @click="router.push('/inbox')"
          >
            <AmIcon name="bell" :size="15" />
            <span class="bell-icon">待办</span>
            <span v-if="inbox.data?.unread" class="bell-badge">
              {{ inbox.data.unread }}
            </span>
          </button>
        </el-tooltip>

        <el-dropdown @command="handleUserCommand">
          <el-button size="small" text class="user-trigger" data-testid="user-menu-btn">
            <span class="user-avatar">{{ userInitial }}</span>
            <span class="user-name">{{ scopeStore.user?.username ?? scopeStore.user?.email }}</span>
            <el-tag v-if="currentRoleLabel" size="small" effect="light" class="role-pill">
              {{ currentRoleLabel }}
            </el-tag>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item disabled>
                {{ scopeStore.user?.email }}
              </el-dropdown-item>
              <el-dropdown-item command="permissions" divided>我的权限</el-dropdown-item>
              <el-dropdown-item command="password">修改密码</el-dropdown-item>
              <el-dropdown-item command="logout" divided data-testid="logout-btn">
                退出登录
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </el-header>

    <el-container class="shell-body">
      <el-aside
        :width="sidebarCollapsed ? '64px' : '228px'"
        class="shell-aside"
        :class="{ 'shell-aside--collapsed': sidebarCollapsed }"
      >
        <!-- 桌面端收起态：64px Icon-Rail -->
        <div v-if="sidebarCollapsed" class="aside-rail">
          <div class="rail-group">
            <el-tooltip v-if="workspaceNavItem" :content="workspaceNavItem.label" placement="right">
              <button
                type="button"
                class="rail-btn"
                :class="{ 'is-active': route.path === workspaceNavItem.path }"
                @click="router.push(workspaceNavItem.path)"
              >
                <AmIcon :name="workspaceNavItem.icon" :size="18" />
              </button>
            </el-tooltip>

            <template v-if="pinnedNavItems.length > 0">
              <div class="rail-divider" />
              <el-tooltip
                v-for="pin in pinnedNavItems"
                :key="'rail-pin-' + pin.path"
                :content="`★ ${pin.label}`"
                placement="right"
              >
                <button
                  type="button"
                  class="rail-btn rail-btn--pin"
                  :class="{ 'is-active': route.path === pin.path }"
                  @click="router.push(pin.path)"
                >
                  <AmIcon :name="pin.icon" :size="17" />
                </button>
              </el-tooltip>
            </template>

            <div class="rail-divider" />

            <el-tooltip
              v-for="hub in visibleHubGroups"
              :key="'rail-' + hub.id"
              :content="hub.title"
              placement="right"
            >
              <button
                type="button"
                class="rail-btn"
                :class="{ 'is-active': isHubActive(hub) }"
                @click="expandAndFocusHub(hub.id)"
              >
                <AmIcon :name="hub.icon" :size="18" />
                <span v-if="hub.collapsedBadge > 0" class="rail-badge">
                  {{ hub.collapsedBadge > 99 ? "99+" : hub.collapsedBadge }}
                </span>
              </button>
            </el-tooltip>
          </div>

          <el-tooltip v-if="isPilotEnv" content="试点环境 · 当前为模拟数据" placement="right">
            <div class="rail-pilot-dot" />
          </el-tooltip>
        </div>

        <!-- 展开态导航栏 -->
        <div class="aside-inner" :class="{ 'aside-inner--desktop-hidden': sidebarCollapsed }">
          <div class="hub-nav-root">
            <button
              v-if="workspaceNavItem"
              type="button"
              class="hub-leaf hub-leaf--root"
              :class="{ 'is-active': route.path === workspaceNavItem.path }"
              :data-testid="`nav-${workspaceNavItem.key}`"
              @click="router.push(workspaceNavItem.path)"
            >
              <span class="leaf-main">
                <AmIcon :name="workspaceNavItem.icon" :size="16" class="leaf-icon" />
                <span>{{ workspaceNavItem.label }}</span>
              </span>
            </button>

            <!-- 收藏与最近访问快捷区 -->
            <div v-if="pinnedNavItems.length > 0 || recentNavItems.length > 0" class="aside-shortcuts">
              <template v-if="pinnedNavItems.length > 0">
                <div class="shortcut-label">
                  <AmIcon name="star-filled" :size="11" class="shortcut-star" />
                  <span>已收藏</span>
                </div>
                <div class="shortcut-list">
                  <div
                    v-for="item in pinnedNavItems"
                    :key="'pin-' + item.path"
                    class="shortcut-chip-row"
                  >
                    <button
                      type="button"
                      class="hub-leaf hub-leaf--compact"
                      :class="{ 'is-active': route.path === item.path }"
                      @click="router.push(item.path)"
                    >
                      <span class="leaf-main">
                        <AmIcon :name="item.icon" :size="14" class="leaf-icon" />
                        <span>{{ item.label }}</span>
                      </span>
                    </button>
                    <button
                      type="button"
                      class="unpin-btn"
                      title="取消收藏"
                      @click.stop="navPrefs.togglePin(item.path)"
                    >
                      ×
                    </button>
                  </div>
                </div>
              </template>

              <template v-if="recentNavItems.length > 0">
                <div class="shortcut-label">
                  <AmIcon name="clock" :size="11" />
                  <span>最近访问</span>
                </div>
                <div class="recent-pills">
                  <button
                    v-for="item in recentNavItems"
                    :key="'rec-' + item.path"
                    type="button"
                    class="recent-pill"
                    :class="{ 'is-active': route.path === item.path }"
                    @click="router.push(item.path)"
                  >
                    {{ item.label }}
                  </button>
                </div>
              </template>
            </div>

            <div class="aside-hub-toolbar">
              <span>业务中心</span>
              <button type="button" class="aside-hub-toggle" @click="toggleAllHubs">
                {{ allHubsExpanded ? "精简收起" : "全部展开" }}
              </button>
            </div>

            <div
              v-for="hub in visibleHubGroups"
              :key="hub.id"
              class="hub-section"
              :class="{ 'hub-section--has-active': isHubActive(hub) }"
            >
              <button
                type="button"
                class="hub-header"
                :aria-expanded="expandedHubs.has(hub.id)"
                @click="toggleHub(hub.id)"
              >
                <span class="hub-header-left">
                  <AmIcon :name="hub.icon" :size="14" class="hub-icon" />
                  <span class="hub-title">{{ hub.title }}</span>
                  <span
                    v-if="!expandedHubs.has(hub.id) && isHubActive(hub)"
                    class="hub-active-dot"
                  />
                </span>
                <span class="hub-header-right">
                  <span
                    v-if="!expandedHubs.has(hub.id) && hub.collapsedBadge > 0"
                    class="menu-badge"
                  >
                    {{ hub.collapsedBadge }}
                  </span>
                  <AmIcon
                    name="chevron-down"
                    :size="13"
                    class="hub-chevron-icon"
                    :class="{ 'is-collapsed': !expandedHubs.has(hub.id) }"
                  />
                </span>
              </button>

              <div v-show="expandedHubs.has(hub.id)" class="hub-children">
                <button
                  v-for="item in hub.items"
                  :key="item.path"
                  type="button"
                  class="hub-leaf"
                  :class="{ 'is-active': route.path === item.path }"
                  :data-testid="`nav-${item.key}`"
                  @click="router.push(item.path)"
                >
                  <span class="menu-item-content">
                    <span class="leaf-main">
                      <AmIcon :name="item.icon" :size="15" class="leaf-icon" />
                      <span>{{ item.label }}</span>
                    </span>
                    <span
                      v-if="item.key === 'inbox' && (inbox.data?.unread ?? 0) > 0"
                      class="menu-badge"
                    >
                      {{ inbox.data?.unread }}
                    </span>
                    <span
                      v-else-if="item.key === 'agent' && scopeStore.pendingApprovalsCount > 0"
                      class="menu-badge"
                    >
                      {{ scopeStore.pendingApprovalsCount }}
                    </span>
                  </span>
                </button>
              </div>
            </div>
          </div>

          <div v-if="isPilotEnv" class="pilot-badge">
            <span class="pilot-dot" />
            <span>试点环境 · 模拟数据</span>
          </div>
        </div>
      </el-aside>

      <el-main class="shell-main" :class="{ 'shell-main--fixed': isFixedViewportRoute }">
        <el-alert
          v-if="scopeStore.revocationBanner"
          type="warning"
          show-icon
          class="mb-4"
          data-testid="revocation-banner"
          :title="scopeStore.revocationBanner"
          @close="scopeStore.setRevocationBanner(null)"
        />

        <router-view />
      </el-main>
    </el-container>

    <!-- 新建业务线 -->
    <el-dialog v-model="projectDialogOpen" title="新建业务线" width="460px">
      <el-form label-position="top" @submit.prevent="submitCreateProject">
        <el-form-item label="业务线名称" required>
          <el-input v-model="projectForm.name" placeholder="例如：华东新能源汽车质保业务" />
        </el-form-item>
        <el-form-item label="业务说明">
          <el-input v-model="projectForm.description" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="projectDialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="creatingProject" @click="submitCreateProject">
          创建
        </el-button>
      </template>
    </el-dialog>

    <!-- 我的权限 -->
    <el-dialog v-model="permissionsDialogOpen" title="我的身份与权限" width="520px">
      <div class="perm-summary-head">
        <div>
          <span class="perm-meta-label">当前集团：</span>
          <strong>{{ scopeStore.currentTenant?.name ?? "未选择" }}</strong>
          <el-tag v-if="tenantRoleLabel" size="small" class="ml-2">{{ tenantRoleLabel }}</el-tag>
        </div>
        <div class="mt-2">
          <span class="perm-meta-label">当前业务线：</span>
          <strong>{{ scopeStore.currentProject?.name ?? "暂无授权业务线" }}</strong>
          <el-tag v-if="currentRoleLabel" size="small" type="info" class="ml-2">
            {{ currentRoleLabel }}
          </el-tag>
        </div>
      </div>

      <div class="cap-list">
        <div
          v-for="cap in capabilityGroups"
          :key="cap.name"
          class="cap-item"
          :class="{ 'cap-item--disabled': !cap.enabled }"
        >
          <span class="cap-icon">{{ cap.enabled ? "已开通" : "未开通" }}</span>
          <div class="cap-body">
            <div class="cap-name">{{ cap.name }}</div>
            <div class="cap-desc">{{ cap.description }}</div>
          </div>
        </div>
      </div>

      <template #footer>
        <el-button type="primary" @click="permissionsDialogOpen = false">关闭</el-button>
      </template>
    </el-dialog>

    <!-- 修改密码 -->
    <el-dialog v-model="passwordDialogOpen" title="修改登录密码" width="420px">
      <el-form label-position="top" @submit.prevent="submitPasswordChange">
        <el-form-item label="当前密码" required>
          <el-input v-model="passwordForm.oldPassword" type="password" show-password />
        </el-form-item>
        <el-form-item label="新密码（至少 10 位）" required>
          <el-input v-model="passwordForm.newPassword" type="password" show-password />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="passwordDialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="changingPassword" @click="submitPasswordChange">
          确认修改
        </el-button>
      </template>
    </el-dialog>

    <!-- Spotlight 命令面板 (Ctrl+K) -->
    <el-dialog
      v-model="quickJumpOpen"
      width="600px"
      :show-close="false"
      class="spotlight-dialog"
      @opened="focusQuickJumpInput"
    >
      <template #header>
        <div class="spotlight-search-head">
          <AmIcon name="search" :size="18" class="spotlight-search-icon" />
          <el-input
            ref="quickJumpInputRef"
            v-model="quickJumpQuery"
            clearable
            class="spotlight-input"
            placeholder="输入功能名称、17 位 VIN、DEAL-/CLM- 单号或业务问题..."
            @keydown.down.prevent="movePaletteSelection(1)"
            @keydown.up.prevent="movePaletteSelection(-1)"
            @keydown.enter.prevent="executePaletteSelection"
          />
          <button type="button" class="spotlight-esc-btn" @click="quickJumpOpen = false">
            Esc
          </button>
        </div>
      </template>

      <div v-if="detectedJumpObject" class="quick-jump-object">
        <div class="quick-jump-object-head">
          <el-tag size="small" type="primary">{{ detectedJumpObject.badge }}</el-tag>
          <strong>{{ detectedJumpObject.code }}</strong>
        </div>
        <div class="quick-jump-object-actions">
          <button
            v-for="act in detectedJumpObject.actions"
            :key="act.label"
            type="button"
            class="quick-jump-obj-btn"
            @click="act.run()"
          >
            {{ act.label }}
          </button>
        </div>
      </div>

      <div class="spotlight-body">
        <!-- 空搜索词时展示快捷动作 + 最近访问 -->
        <template v-if="!quickJumpQuery.trim()">
          <div v-if="spotlightQuickActions.length > 0" class="spotlight-section">
            <div class="spotlight-section-title">快捷操作</div>
            <div class="spotlight-actions-row">
              <button
                v-for="act in spotlightQuickActions"
                :key="act.id"
                type="button"
                class="spotlight-action-pill"
                @click="act.run()"
              >
                <AmIcon :name="act.icon" :size="14" />
                <span>{{ act.label }}</span>
              </button>
            </div>
          </div>

          <div v-if="recentNavItems.length > 0" class="spotlight-section">
            <div class="spotlight-section-title">最近访问</div>
            <div class="spotlight-recent-row">
              <button
                v-for="item in recentNavItems"
                :key="'sp-rec-' + item.path"
                type="button"
                class="spotlight-recent-chip"
                @click="navigateQuickJump(item.path)"
              >
                <AmIcon :name="item.icon" :size="13" />
                <span>{{ item.label }}</span>
              </button>
            </div>
          </div>
        </template>

        <div class="spotlight-section">
          <div class="spotlight-section-title">
            {{ quickJumpQuery.trim() ? "匹配功能入口" : "全部业务模块" }}
          </div>
          <div class="quick-jump-list">
            <button
              v-for="(item, idx) in filteredQuickJumpItems"
              :key="item.path"
              type="button"
              class="quick-jump-item"
              :class="{ 'is-selected': paletteIndex === idx }"
              @mouseenter="paletteIndex = idx"
              @click="navigateQuickJump(item.path)"
            >
              <span class="quick-jump-item-left">
                <span class="quick-jump-icon-box">
                  <AmIcon :name="item.icon" :size="15" />
                </span>
                <span class="quick-jump-name">{{ item.label }}</span>
              </span>
              <span class="quick-jump-group">{{ item.hubTitle }}</span>
            </button>
            <el-empty
              v-if="filteredQuickJumpItems.length === 0 && !canQuickAskFromJump && !detectedJumpObject"
              description="未找到匹配的功能入口"
              :image-size="48"
            />
          </div>
        </div>

        <div v-if="canQuickAskFromJump" class="quick-jump-ask-group">
          <button
            type="button"
            class="quick-jump-ask"
            :class="{ 'is-selected': paletteIndex === filteredQuickJumpItems.length }"
            @mouseenter="paletteIndex = filteredQuickJumpItems.length"
            @click="planFromQuickJump"
          >
            <span class="quick-jump-ask-left">
              <AmIcon name="sparkles" :size="15" />
              <span>交给跨模块助手规划：「{{ quickJumpQuery.trim() }}」</span>
            </span>
            <AmIcon name="arrow-right" :size="14" />
          </button>
          <button
            type="button"
            class="quick-jump-ask quick-jump-ask--secondary"
            :class="{ 'is-selected': paletteIndex === filteredQuickJumpItems.length + 1 }"
            @mouseenter="paletteIndex = filteredQuickJumpItems.length + 1"
            @click="askFromQuickJump"
          >
            <span class="quick-jump-ask-left">
              <AmIcon name="message" :size="15" />
              <span>去制度问答提问：「{{ quickJumpQuery.trim() }}」</span>
            </span>
            <AmIcon name="arrow-right" :size="14" />
          </button>
        </div>
      </div>

      <div class="spotlight-footer">
        <span><kbd>↑</kbd><kbd>↓</kbd> 选择</span>
        <span><kbd>↵</kbd> 打开</span>
        <span><kbd>Esc</kbd> 关闭</span>
      </div>
    </el-dialog>

    <CopilotDrawer
      v-model="copilotOpen"
      :initial-vin="copilotInitialVin"
      @consumed-vin="copilotInitialVin = ''"
    />
  </el-container>
</template>

<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import AmIcon, { type AmIconName } from "@/components/AmIcon.vue";
import CopilotDrawer from "@/components/CopilotDrawer.vue";
import { listAgentApprovals } from "@/api/agent";
import { changePassword, logout } from "@/api/auth";
import { createProject } from "@/api/org";
import { useInboxStore } from "@/stores/inbox";
import { useNavPrefsStore } from "@/stores/navPrefs";
import { useScopeStore } from "@/stores/scope";
import { reloadProjectsForTenant } from "@/stores/sessionBootstrap";
import { formatApiErrorMessage } from "@/utils/errors";
import { summarizeCapabilities } from "@/utils/labels";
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
  PERM_TENANT_PROJECT_CREATE,
  PROJECT_ROLE_LABELS,
  TENANT_ROLE_LABELS,
  type Permission,
} from "@/utils/permissions";

type HubKey = "workspace" | "ai" | "operations" | "analytics" | "knowledge" | "governance";
type CollapsibleHubKey = Exclude<HubKey, "workspace">;

interface NavItem {
  key: string;
  path: string;
  label: string;
  icon: AmIconName;
  hub: HubKey;
  hubTitle: string;
  keywords?: string;
  anyPermissions?: readonly Permission[];
  allowPlatformAdmin?: boolean;
}

const isPilotEnv = import.meta.env.VITE_APP_ENV !== "production";

const ALL_NAV_ITEMS: readonly NavItem[] = [
  {
    key: "workspace",
    path: "/workspace",
    label: "工作台",
    icon: "home",
    hub: "workspace",
    hubTitle: "工作台",
    keywords: "首页 概览 工作台",
  },
  {
    key: "assistant",
    path: "/assistant",
    label: "跨模块助手",
    icon: "sparkles",
    hub: "ai",
    hubTitle: "AI 业务中枢",
    keywords: "汽车业务助手 智能 跨模块 规划 Agent",
    anyPermissions: [PERM_PROJECT_QA_QUERY],
  },
  {
    key: "qa",
    path: "/qa",
    label: "制度问答",
    icon: "message",
    hub: "ai",
    hubTitle: "AI 业务中枢",
    keywords: "智能问答 制度 问答 规则 政策 助手",
    anyPermissions: [PERM_PROJECT_QA_QUERY],
  },
  {
    key: "inbox",
    path: "/inbox",
    label: "待办中心",
    icon: "inbox",
    hub: "ai",
    hubTitle: "AI 业务中枢",
    keywords: "待办 提醒 逾期 通知",
    anyPermissions: [PERM_PROJECT_META_READ],
  },
  {
    key: "agent",
    path: "/agent",
    label: "审批与工单",
    icon: "clipboard-check",
    hub: "operations",
    hubTitle: "业务办理中心",
    keywords: "业务办理 审批 工单 调价 办理",
    anyPermissions: [PERM_PROJECT_QA_QUERY],
  },
  {
    key: "vehicle-disposition",
    path: "/vehicle-disposition",
    label: "库存处置",
    icon: "car",
    hub: "operations",
    hubTitle: "业务办理中心",
    keywords: "压库 调价 流拍 库存 处置",
    anyPermissions: [PERM_PROJECT_DISPOSITION_READ],
  },
  {
    key: "delivery",
    path: "/delivery",
    label: "交割台账",
    icon: "truck",
    hub: "operations",
    hubTitle: "业务办理中心",
    keywords: "过户 交割 付款 材料",
    anyPermissions: [PERM_PROJECT_DELIVERY],
  },
  {
    key: "after-sales",
    path: "/after-sales",
    label: "售后接待",
    icon: "wrench",
    hub: "operations",
    hubTitle: "业务办理中心",
    keywords: "报修 工单 接待 故障",
    anyPermissions: [PERM_PROJECT_AGENT_WORK_ORDER_CREATE],
  },
  {
    key: "claims",
    path: "/claims",
    label: "质保理赔",
    icon: "shield-check",
    hub: "operations",
    hubTitle: "业务办理中心",
    keywords: "理赔 索赔 质保 补件",
    anyPermissions: [PERM_PROJECT_AGENT_WORK_ORDER_CREATE],
  },
  {
    key: "dashboard",
    path: "/dashboard",
    label: "经营驾驶舱",
    icon: "gauge",
    hub: "analytics",
    hubTitle: "经营分析中心",
    keywords: "驾驶舱 指标 成交率 看板",
    anyPermissions: [PERM_PROJECT_QA_QUERY, PERM_TENANT_AUDIT_READ],
  },
  {
    key: "insights",
    path: "/insights",
    label: "经营决策",
    icon: "trending-up",
    hub: "analytics",
    hubTitle: "经营分析中心",
    keywords: "决策 复盘 风险 诊断",
    anyPermissions: [PERM_PROJECT_QA_QUERY],
  },
  {
    key: "reports",
    path: "/reports",
    label: "经营报告",
    icon: "file-text",
    hub: "analytics",
    hubTitle: "经营分析中心",
    keywords: "周报 月报 日报 导出 报告",
    anyPermissions: [PERM_PROJECT_QA_QUERY],
  },
  {
    key: "auction-weekly",
    path: "/auction-weekly",
    label: "拍卖周报",
    icon: "gavel",
    hub: "analytics",
    hubTitle: "经营分析中心",
    keywords: "拍卖 周报 成交 对比 流拍",
    anyPermissions: [PERM_PROJECT_QA_QUERY],
  },
  {
    key: "analytics",
    path: "/analytics",
    label: "经营问数",
    icon: "database",
    hub: "analytics",
    hubTitle: "经营分析中心",
    keywords: "经营分析 取数 统计 SQL 查询 数据",
    anyPermissions: [PERM_PROJECT_QA_QUERY],
  },
  {
    key: "knowledge",
    path: "/knowledge",
    label: "知识库管理",
    icon: "book-open",
    hub: "knowledge",
    hubTitle: "知识与制度",
    keywords: "文档 上传 知识库 查定",
    anyPermissions: [PERM_PROJECT_KB_READ],
  },
  {
    key: "policies",
    path: "/policies",
    label: "制度更新",
    icon: "file-edit",
    hub: "knowledge",
    hubTitle: "知识与制度",
    keywords: "制度 修订 缺口 对比",
    anyPermissions: [PERM_PROJECT_DOC_UPLOAD],
  },
  {
    key: "members",
    path: "/members",
    label: "团队成员",
    icon: "users",
    hub: "governance",
    hubTitle: "系统管理",
    keywords: "成员 权限 角色 账号",
    anyPermissions: [PERM_TENANT_MEMBER_READ, PERM_PROJECT_MEMBER_READ],
  },
  {
    key: "enterprise",
    path: "/enterprise",
    label: "企业接入",
    icon: "plug",
    hub: "governance",
    hubTitle: "系统管理",
    keywords: "DMS 拍卖 CRM ERP 业务同步 对账 消息",
    anyPermissions: [PERM_PROJECT_META_READ],
  },
  {
    key: "ai-settings",
    path: "/ai-settings",
    label: "模型与预算",
    icon: "cpu",
    hub: "governance",
    hubTitle: "系统管理",
    keywords: "模型 预算 用量 额度",
    anyPermissions: [PERM_PROJECT_KB_MANAGE, PERM_TENANT_AUDIT_READ],
  },
  {
    key: "audit",
    path: "/audit",
    label: "操作记录",
    icon: "history",
    hub: "governance",
    hubTitle: "系统管理",
    keywords: "审计 日志 记录",
    anyPermissions: [PERM_TENANT_AUDIT_READ, PERM_PROJECT_AUDIT_READ],
  },
  {
    key: "system",
    path: "/system",
    label: "系统状态",
    icon: "activity",
    hub: "governance",
    hubTitle: "系统管理",
    keywords: "系统 状态 健康 巡检",
    anyPermissions: [PERM_TENANT_AUDIT_READ],
    allowPlatformAdmin: true,
  },
];

const HUB_META: ReadonlyArray<{ id: CollapsibleHubKey; title: string; icon: AmIconName }> = [
  { id: "ai", title: "AI 业务中枢", icon: "sparkles" },
  { id: "operations", title: "业务办理中心", icon: "layers" },
  { id: "analytics", title: "经营分析中心", icon: "trending-up" },
  { id: "knowledge", title: "知识与制度", icon: "book-open" },
  { id: "governance", title: "系统管理", icon: "cpu" },
];

const router = useRouter();
const route = useRoute();
const scopeStore = useScopeStore();
const inbox = useInboxStore();
const navPrefs = useNavPrefsStore();

function isNavVisible(item: NavItem): boolean {
  if (item.allowPlatformAdmin && scopeStore.isPlatformAdmin) {
    return true;
  }
  return scopeStore.canAny(item.anyPermissions);
}

const currentNavItem = computed(() =>
  ALL_NAV_ITEMS.find((item) => item.path === route.path) ?? null,
);

const workspaceNavItem = computed(() =>
  ALL_NAV_ITEMS.find((item) => item.hub === "workspace" && isNavVisible(item)) ?? null,
);

const visibleNavByPath = computed(() => {
  const map = new Map<string, NavItem>();
  for (const item of ALL_NAV_ITEMS) {
    if (isNavVisible(item)) {
      map.set(item.path, item);
    }
  }
  return map;
});

const pinnedNavItems = computed(() =>
  navPrefs.pinnedPaths
    .map((p) => visibleNavByPath.value.get(p))
    .filter((item): item is NavItem => Boolean(item)),
);

const recentNavItems = computed(() =>
  navPrefs.recentPaths
    .filter((p) => !navPrefs.isPinned(p))
    .map((p) => visibleNavByPath.value.get(p))
    .filter((item): item is NavItem => Boolean(item))
    .slice(0, 4),
);

const visibleHubGroups = computed(() =>
  HUB_META.map((hub) => {
    const items = ALL_NAV_ITEMS.filter((item) => item.hub === hub.id && isNavVisible(item));
    const collapsedBadge =
      hub.id === "ai"
        ? (inbox.data?.unread ?? 0)
        : hub.id === "operations"
          ? scopeStore.pendingApprovalsCount
          : 0;
    return {
      ...hub,
      items,
      collapsedBadge,
    };
  }).filter((g) => g.items.length > 0),
);

function findHubForPath(path: string): CollapsibleHubKey | null {
  const matched = ALL_NAV_ITEMS.find((item) => item.path === path);
  if (!matched || matched.hub === "workspace") return null;
  return matched.hub;
}

const initialHub = findHubForPath(route.path);
const expandedHubs = ref<Set<CollapsibleHubKey>>(
  new Set<CollapsibleHubKey>(initialHub ? [initialHub] : ["ai"]),
);

const allHubsExpanded = computed(
  () =>
    visibleHubGroups.value.length > 0 &&
    visibleHubGroups.value.every((hub) => expandedHubs.value.has(hub.id)),
);

function isHubActive(hub: { items: readonly NavItem[] }): boolean {
  return hub.items.some((item) => item.path === route.path);
}

function toggleHub(id: CollapsibleHubKey): void {
  const next = new Set(expandedHubs.value);
  if (next.has(id)) {
    next.delete(id);
  } else {
    next.add(id);
  }
  expandedHubs.value = next;
}

function expandAndFocusHub(id: CollapsibleHubKey): void {
  navPrefs.setSidebarCollapsed(false);
  const next = new Set(expandedHubs.value);
  next.add(id);
  expandedHubs.value = next;
}

function toggleAllHubs(): void {
  if (allHubsExpanded.value) {
    const active = findHubForPath(route.path);
    expandedHubs.value = new Set<CollapsibleHubKey>(active ? [active] : ["ai"]);
  } else {
    expandedHubs.value = new Set<CollapsibleHubKey>(visibleHubGroups.value.map((h) => h.id));
  }
}

watch(
  () => route.path,
  (path) => {
    navPrefs.recordVisit(path);
    const hubId = findHubForPath(path);
    if (hubId && !expandedHubs.value.has(hubId)) {
      const next = new Set(expandedHubs.value);
      next.add(hubId);
      expandedHubs.value = next;
    }
  },
  { immediate: true },
);

const sidebarCollapsed = computed({
  get: () => navPrefs.sidebarCollapsed,
  set: (val: boolean) => navPrefs.setSidebarCollapsed(val),
});

const quickJumpOpen = ref(false);
const quickJumpQuery = ref("");
const paletteIndex = ref(0);
const quickJumpInputRef = ref<{ focus?: () => void } | null>(null);
const copilotOpen = ref(false);
const copilotInitialVin = ref("");

const filteredQuickJumpItems = computed(() => {
  const q = quickJumpQuery.value.trim().toLowerCase();
  const visible = ALL_NAV_ITEMS.filter((item) => isNavVisible(item));
  if (!q) return visible;
  return visible.filter((item) =>
    [item.label, item.hubTitle, item.keywords ?? ""].join(" ").toLowerCase().includes(q),
  );
});

const spotlightQuickActions = computed(() => {
  const list: Array<{ id: string; label: string; icon: AmIconName; run: () => void }> = [];
  if (scopeStore.projectId && scopeStore.can(PERM_PROJECT_QA_QUERY)) {
    list.push({
      id: "copilot",
      label: "打开 AI 副驾驶",
      icon: "sparkles",
      run: () => {
        quickJumpOpen.value = false;
        copilotOpen.value = true;
      },
    });
    list.push({
      id: "assistant",
      label: "发起跨模块规划",
      icon: "zap",
      run: () => navigateQuickJump("/assistant"),
    });
    list.push({
      id: "qa",
      label: "发起制度问答",
      icon: "message",
      run: () => navigateQuickJump("/qa"),
    });
  }
  if (scopeStore.projectId && scopeStore.can(PERM_PROJECT_META_READ)) {
    list.push({
      id: "inbox",
      label: "查看待办中心",
      icon: "inbox",
      run: () => navigateQuickJump("/inbox"),
    });
  }
  return list;
});

const detectedJumpObject = computed(() => {
  const raw = quickJumpQuery.value.trim().toUpperCase();
  if (!raw) return null;

  if (/^[A-HJ-NPR-Z0-9]{17}$/.test(raw)) {
    const actions: Array<{ label: string; run: () => void }> = [];
    if (scopeStore.can(PERM_PROJECT_QA_QUERY)) {
      actions.push({
        label: "AI 副驾驶综合评估",
        run: () => {
          quickJumpOpen.value = false;
          copilotInitialVin.value = raw;
          copilotOpen.value = true;
        },
      });
    }
    if (scopeStore.can(PERM_PROJECT_DISPOSITION_READ)) {
      actions.push({
        label: "查看库存处置",
        run: () => navigateQuickJump({ path: "/vehicle-disposition", query: { vin: raw } }),
      });
    }
    if (scopeStore.can(PERM_PROJECT_AGENT_WORK_ORDER_CREATE)) {
      actions.push({
        label: "售后接待查车",
        run: () => navigateQuickJump({ path: "/after-sales", query: { vin: raw } }),
      });
      actions.push({
        label: "查质保理赔",
        run: () => navigateQuickJump({ path: "/claims", query: { q: raw } }),
      });
    }
    if (scopeStore.can(PERM_PROJECT_DELIVERY)) {
      actions.push({
        label: "查交割台账",
        run: () => navigateQuickJump({ path: "/delivery", query: { q: raw } }),
      });
    }
    if (actions.length === 0) return null;
    return { badge: "识别到车架号 (VIN)", code: raw, actions };
  }

  if (/^DEAL-[A-Z0-9-]+$/.test(raw) && scopeStore.can(PERM_PROJECT_DELIVERY)) {
    return {
      badge: "识别到成交单号",
      code: raw,
      actions: [
        {
          label: "查看交割台账",
          run: () => navigateQuickJump({ path: "/delivery", query: { q: raw } }),
        },
      ],
    };
  }

  if (/^CLM-[A-Z0-9-]+$/.test(raw) && scopeStore.can(PERM_PROJECT_AGENT_WORK_ORDER_CREATE)) {
    return {
      badge: "识别到理赔单号",
      code: raw,
      actions: [
        {
          label: "查看质保理赔",
          run: () => navigateQuickJump({ path: "/claims", query: { q: raw } }),
        },
      ],
    };
  }

  return null;
});

const canQuickAskFromJump = computed(
  () => Boolean(quickJumpQuery.value.trim()) && scopeStore.can(PERM_PROJECT_QA_QUERY),
);

const totalPaletteSelectableCount = computed(() => {
  const navCount = filteredQuickJumpItems.value.length;
  const askCount = canQuickAskFromJump.value ? 2 : 0;
  return navCount + askCount;
});

watch(quickJumpQuery, () => {
  paletteIndex.value = 0;
});

function movePaletteSelection(delta: number): void {
  const total = totalPaletteSelectableCount.value;
  if (total <= 0) return;
  paletteIndex.value = (paletteIndex.value + delta + total) % total;
}

function executePaletteSelection(): void {
  const detectedFirst = detectedJumpObject.value?.actions[0];
  if (detectedFirst) {
    detectedFirst.run();
    return;
  }
  const navLen = filteredQuickJumpItems.value.length;
  const idx = paletteIndex.value;
  if (idx >= 0 && idx < navLen) {
    navigateQuickJump(filteredQuickJumpItems.value[idx].path);
    return;
  }
  if (canQuickAskFromJump.value) {
    if (idx === navLen + 1) {
      askFromQuickJump();
    } else {
      planFromQuickJump();
    }
  }
}

function openQuickJump(): void {
  quickJumpQuery.value = "";
  paletteIndex.value = 0;
  quickJumpOpen.value = true;
}

function focusQuickJumpInput(): void {
  void nextTick(() => quickJumpInputRef.value?.focus?.());
}

function navigateQuickJump(target: string | { path: string; query?: Record<string, string> }): void {
  quickJumpOpen.value = false;
  void router.push(target);
}

function planFromQuickJump(): void {
  const goal = quickJumpQuery.value.trim();
  if (!goal) return;
  quickJumpOpen.value = false;
  void router.push({ path: "/assistant", query: { goal } });
}

function askFromQuickJump(): void {
  const q = quickJumpQuery.value.trim();
  if (!q) return;
  quickJumpOpen.value = false;
  void router.push({ path: "/qa", query: { q } });
}

function handleGlobalShortcut(e: KeyboardEvent): void {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    if (quickJumpOpen.value) {
      quickJumpOpen.value = false;
    } else {
      openQuickJump();
    }
    return;
  }
  if (e.altKey && e.key.toLowerCase() === "a") {
    if (!scopeStore.projectId || !scopeStore.can(PERM_PROJECT_QA_QUERY)) return;
    e.preventDefault();
    copilotOpen.value = !copilotOpen.value;
  }
}

const isFixedViewportRoute = computed(() => route.path === "/qa");

const userInitial = computed(() => {
  const name = scopeStore.user?.username ?? scopeStore.user?.email ?? "用";
  return name.slice(0, 1).toUpperCase();
});

const currentRoleLabel = computed(() => {
  const role = scopeStore.currentProject?.project_role;
  if (!role) return "";
  return PROJECT_ROLE_LABELS[role] ?? role;
});

const tenantRoleLabel = computed(() => {
  const role = scopeStore.currentTenant?.role;
  if (!role) return "";
  return TENANT_ROLE_LABELS[role] ?? role;
});

const capabilityGroups = computed(() =>
  summarizeCapabilities(scopeStore.effectivePermissions),
);

const projectDialogOpen = ref(false);
const creatingProject = ref(false);
const projectForm = reactive({
  name: "",
  description: "",
});

const permissionsDialogOpen = ref(false);
const passwordDialogOpen = ref(false);
const changingPassword = ref(false);
const passwordForm = reactive({
  oldPassword: "",
  newPassword: "",
});

async function refreshPendingCount(): Promise<void> {
  const tid = scopeStore.tenantId;
  const pid = scopeStore.projectId;
  if (!tid || !pid || !scopeStore.can(PERM_PROJECT_QA_QUERY)) {
    scopeStore.setPendingApprovalsCount(0);
    return;
  }
  try {
    const page = await listAgentApprovals(tid, pid, "pending_approval");
    scopeStore.setPendingApprovalsCount(page.items.length);
  } catch {
    // Badge refresh is best-effort
  }
}

async function handleTenantChange(nextTenantId: string): Promise<void> {
  try {
    await reloadProjectsForTenant(nextTenantId);
    const currentNav = ALL_NAV_ITEMS.find((item) => item.path === route.path);
    if (currentNav && !isNavVisible(currentNav)) {
      await router.replace("/workspace");
    }
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "切换集团失败"));
  }
}

async function handleProjectChange(nextProjectId: string): Promise<void> {
  scopeStore.switchProject(nextProjectId);
  const currentNav = ALL_NAV_ITEMS.find((item) => item.path === route.path);
  if (currentNav && !isNavVisible(currentNav)) {
    await router.replace("/workspace");
  }
}

function openCreateProjectDialog(): void {
  projectForm.name = "";
  projectForm.description = "";
  projectDialogOpen.value = true;
}

async function submitCreateProject(): Promise<void> {
  if (!scopeStore.tenantId || !scopeStore.user) {
    return;
  }
  const trimmedName = projectForm.name.trim();
  if (!trimmedName) {
    ElMessage.warning("请输入业务线名称");
    return;
  }
  creatingProject.value = true;
  try {
    const created = await createProject(scopeStore.tenantId, {
      name: trimmedName,
      description: projectForm.description.trim() || null,
      initial_admin_user_id: scopeStore.user.id,
    });
    projectDialogOpen.value = false;
    await reloadProjectsForTenant(scopeStore.tenantId);
    scopeStore.switchProject(created.id);
    ElMessage.success("业务线创建成功");
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "创建业务线失败"));
  } finally {
    creatingProject.value = false;
  }
}

async function submitPasswordChange(): Promise<void> {
  if (!passwordForm.oldPassword || passwordForm.newPassword.length < 10) {
    ElMessage.warning("请输入当前密码，且新密码不少于 10 位");
    return;
  }
  changingPassword.value = true;
  try {
    await changePassword({
      old_password: passwordForm.oldPassword,
      new_password: passwordForm.newPassword,
    });
    passwordDialogOpen.value = false;
    passwordForm.oldPassword = "";
    passwordForm.newPassword = "";
    ElMessage.success("密码已修改，其他设备登录已同步退出");
  } catch (err) {
    ElMessage.error(formatApiErrorMessage(err, "修改密码失败"));
  } finally {
    changingPassword.value = false;
  }
}

async function handleLogout(): Promise<void> {
  const token = scopeStore.csrfToken;
  try {
    await logout(token);
  } catch {
    // Always clear client session state even if cookie was already revoked
  } finally {
    scopeStore.clearSession();
    await router.replace("/login");
  }
}

function handleUserCommand(cmd: string): void {
  if (cmd === "logout") {
    void handleLogout();
  } else if (cmd === "permissions") {
    permissionsDialogOpen.value = true;
  } else if (cmd === "password") {
    passwordForm.oldPassword = "";
    passwordForm.newPassword = "";
    passwordDialogOpen.value = true;
  }
}

function handlePageShow(event: PageTransitionEvent): void {
  if (event.persisted && !scopeStore.isAuthenticated) {
    void router.replace("/login");
  }
}

watch(
  () => [scopeStore.tenantId, scopeStore.projectId],
  () => {
    void refreshPendingCount();
  },
);

let lastScanAt = 0;
function scanInbox(force = false) {
  if (document.hidden || !scopeStore.projectId || !scopeStore.can(PERM_PROJECT_META_READ)) return;
  const now = Date.now();
  if (!force && now - lastScanAt < 15_000) return;
  lastScanAt = now;
  void inbox.refresh();
}
let scanTimer: number;
watch(() => [scopeStore.tenantId, scopeStore.projectId], () => scanInbox(true));
watch(() => route.path, (path) => {
  if (path === "/inbox") scanInbox(true);
});
onMounted(() => {
  scanInbox(true);
  scanTimer = window.setInterval(() => scanInbox(true), 60_000);
  const onVisible = () => scanInbox();
  document.addEventListener("visibilitychange", onVisible);
  window.addEventListener("pageshow", handlePageShow);
  window.addEventListener("keydown", handleGlobalShortcut);
  void refreshPendingCount();
  onUnmounted(() => {
    window.clearInterval(scanTimer);
    document.removeEventListener("visibilitychange", onVisible);
    window.removeEventListener("pageshow", handlePageShow);
    window.removeEventListener("keydown", handleGlobalShortcut);
  });
});
</script>

<style scoped>
.enterprise-shell {
  height: 100vh;
  overflow: hidden;
  background: var(--am-bg);
}

.shell-header {
  --el-header-height: auto;
  height: auto;
  min-height: 60px;
  flex-shrink: 0;
  background: var(--am-glass);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--am-border);
  color: var(--am-text);
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 16px;
  padding: 8px 20px;
  position: relative;
  z-index: 20;
}

.header-left {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
  white-space: nowrap;
}

.aside-toggle-btn {
  appearance: none;
  width: 32px;
  height: 32px;
  border: 1px solid var(--am-border);
  background: var(--am-surface);
  color: var(--am-text-muted);
  border-radius: 8px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: border-color 0.15s ease, color 0.15s ease, background-color 0.15s ease;
}

.aside-toggle-btn:hover {
  border-color: var(--am-primary);
  color: var(--am-primary);
  background: var(--am-primary-soft);
}

.brand-link {
  appearance: none;
  border: none;
  background: transparent;
  padding: 2px 4px;
  border-radius: 8px;
  display: inline-flex;
  align-items: center;
  gap: 9px;
  cursor: pointer;
}

.brand-link:hover .brand-title {
  color: var(--am-primary);
}

.brand-text {
  display: inline-flex;
  align-items: baseline;
  gap: 7px;
}

.brand-title {
  font-size: 17px;
  font-weight: 800;
  color: var(--am-text-strong);
  letter-spacing: -0.02em;
  transition: color 0.15s ease;
}

.brand-sub {
  font-size: 12px;
  color: var(--am-text-muted);
  font-weight: 500;
}

.header-breadcrumb {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--am-text-muted);
  padding-left: 2px;
}

.breadcrumb-sep {
  color: var(--am-border-strong);
}

.breadcrumb-hub {
  color: var(--am-text-muted);
}

.breadcrumb-page {
  color: var(--am-text-strong);
  font-weight: 600;
}

.pin-page-btn {
  appearance: none;
  border: none;
  background: transparent;
  width: 24px;
  height: 24px;
  border-radius: 6px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--am-text-subtle);
  cursor: pointer;
  transition: color 0.15s ease, background-color 0.15s ease;
}

.pin-page-btn:hover {
  color: #f59e0b;
  background: #fffbeb;
}

.pin-page-btn.is-pinned {
  color: #f59e0b;
}

.header-switchers {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.switcher-pill {
  display: flex;
  align-items: center;
  gap: 6px;
  background: var(--am-surface-soft);
  border: 1px solid var(--am-border);
  padding: 4px 10px;
  border-radius: 10px;
}

.switcher-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--am-text-muted);
  margin-right: 2px;
}

.switcher-sep {
  color: var(--am-text-subtle);
  font-size: 12px;
}

.new-biz-btn {
  border-radius: 9px;
}

.header-user {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.quick-jump-trigger {
  appearance: none;
  border: 1px solid var(--am-border);
  background: var(--am-surface-muted);
  color: var(--am-text-muted);
  border-radius: 9px;
  padding: 5px 10px;
  font-size: 12.5px;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease, color 0.15s ease, box-shadow 0.15s ease;
}

.quick-jump-trigger:hover {
  border-color: #93c5fd;
  background: var(--am-surface);
  color: var(--am-text-strong);
  box-shadow: var(--am-shadow-xs);
}

.quick-jump-trigger kbd {
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--am-surface);
  border: 1px solid var(--am-border-strong);
  font-size: 11px;
  color: var(--am-text-muted);
  font-family: inherit;
}

.copilot-btn {
  appearance: none;
  border: none;
  background: var(--am-gradient-brand);
  color: #ffffff;
  border-radius: 9px;
  padding: 6px 12px;
  font-size: 12.5px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  box-shadow: 0 2px 8px rgba(37, 99, 235, 0.25);
  transition: transform 0.14s ease, box-shadow 0.15s ease, filter 0.15s ease;
}

.copilot-btn:hover {
  filter: brightness(1.07);
  transform: translateY(-1px);
  box-shadow: 0 5px 14px rgba(37, 99, 235, 0.34);
}

.bell-btn {
  appearance: none;
  border: 1px solid var(--am-border);
  background: var(--am-surface);
  color: var(--am-text);
  border-radius: 9px;
  padding: 5px 10px;
  font-size: 12.5px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease, color 0.15s ease;
}

.bell-btn:hover {
  border-color: #93c5fd;
  background: var(--am-primary-soft);
  color: var(--am-primary);
}

.bell-badge {
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--am-danger);
  color: #ffffff;
  font-size: 11px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.user-trigger {
  color: var(--am-text-strong);
  padding: 4px 8px;
  border-radius: 9px;
  height: auto;
}

.user-trigger:hover,
.user-trigger:focus,
.user-trigger:focus-visible {
  color: var(--am-text-strong) !important;
  background-color: var(--am-surface-soft) !important;
}

.user-avatar {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--am-gradient-brand);
  color: #ffffff;
  font-size: 12px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  margin-right: 7px;
  box-shadow: 0 2px 6px rgba(37, 99, 235, 0.25);
}

.user-name {
  font-size: 13px;
  font-weight: 600;
}

.role-pill {
  margin-left: 6px;
  background: var(--am-primary-soft);
  border-color: #bfdbfe;
  color: var(--am-primary);
}

.shell-body {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.shell-aside {
  background: var(--am-surface);
  border-right: 1px solid var(--am-border);
  overflow-y: auto;
  overflow-x: hidden;
  transition: width 0.2s cubic-bezier(0.2, 0.8, 0.2, 1);
}

/* 64px Icon-Rail */
.aside-rail {
  min-height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: space-between;
  padding: 12px 0 16px;
}

.rail-group {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  width: 100%;
}

.rail-divider {
  width: 26px;
  height: 1px;
  background: var(--am-border);
  margin: 4px 0;
}

.rail-btn {
  position: relative;
  appearance: none;
  width: 40px;
  height: 40px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--am-text-muted);
  border-radius: 10px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease, border-color 0.15s ease;
}

.rail-btn:hover {
  background: var(--am-surface-soft);
  color: var(--am-text-strong);
}

.rail-btn.is-active {
  background: var(--am-primary-soft);
  color: var(--am-primary);
  border-color: #bfdbfe;
}

.rail-btn--pin {
  color: #d97706;
}

.rail-badge {
  position: absolute;
  top: 2px;
  right: 2px;
  min-width: 15px;
  height: 15px;
  padding: 0 3px;
  border-radius: 999px;
  background: var(--am-danger);
  color: #ffffff;
  font-size: 10px;
  font-weight: 700;
  line-height: 15px;
  text-align: center;
}

.rail-pilot-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #f59e0b;
  box-shadow: 0 0 0 3px #fef3c7;
}

.aside-inner {
  min-height: 100%;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  padding: 12px 10px 14px;
}

.aside-inner--desktop-hidden {
  display: none;
}

.hub-nav-root {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.aside-shortcuts {
  margin: 4px 0 6px;
  padding: 8px;
  border-radius: 10px;
  background: var(--am-surface-muted);
  border: 1px solid var(--am-border);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.shortcut-label {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  font-weight: 600;
  color: var(--am-text-subtle);
  padding: 0 2px;
}

.shortcut-star {
  color: #f59e0b;
}

.shortcut-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.shortcut-chip-row {
  display: flex;
  align-items: center;
  gap: 2px;
}

.hub-leaf--compact {
  height: 30px !important;
  font-size: 12.5px !important;
  padding: 0 8px !important;
}

.unpin-btn {
  appearance: none;
  border: none;
  background: transparent;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  color: var(--am-text-subtle);
  cursor: pointer;
  font-size: 14px;
  line-height: 1;
  flex-shrink: 0;
}

.unpin-btn:hover {
  background: var(--am-danger-soft);
  color: var(--am-danger);
}

.recent-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.recent-pill {
  appearance: none;
  border: 1px solid var(--am-border);
  background: var(--am-surface);
  color: var(--am-text-muted);
  border-radius: 999px;
  padding: 2px 9px;
  font-size: 11.5px;
  cursor: pointer;
  transition: border-color 0.15s ease, color 0.15s ease, background-color 0.15s ease;
}

.recent-pill:hover,
.recent-pill.is-active {
  border-color: #93c5fd;
  background: var(--am-primary-soft);
  color: var(--am-primary);
}

.aside-hub-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 4px 8px 2px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.03em;
  color: var(--am-text-subtle);
}

.aside-hub-toggle {
  appearance: none;
  border: none;
  background: transparent;
  color: var(--am-primary);
  font-size: 11px;
  font-weight: 500;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: 5px;
}

.aside-hub-toggle:hover {
  background: var(--am-primary-soft);
}

.hub-section {
  border-radius: 10px;
}

.hub-header {
  appearance: none;
  width: 100%;
  border: none;
  background: transparent;
  padding: 7px 8px;
  border-radius: 9px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  cursor: pointer;
  color: var(--am-text-muted);
  font-size: 12px;
  font-weight: 600;
  transition: background-color 0.15s ease, color 0.15s ease;
}

.hub-header:hover {
  background: var(--am-surface-muted);
  color: var(--am-text-strong);
}

.hub-section--has-active .hub-header {
  color: var(--am-text-strong);
}

.hub-header-left,
.hub-header-right {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.hub-icon {
  color: var(--am-text-subtle);
}

.hub-section--has-active .hub-icon {
  color: var(--am-primary);
}

.hub-chevron-icon {
  color: var(--am-text-subtle);
  transition: transform 0.18s ease;
}

.hub-chevron-icon.is-collapsed {
  transform: rotate(-90deg);
}

.hub-active-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--am-primary);
}

.hub-children {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 3px 0 4px 8px;
}

.hub-leaf {
  position: relative;
  appearance: none;
  width: 100%;
  border: none;
  background: transparent;
  text-align: left;
  height: 36px;
  padding: 0 10px;
  border-radius: 9px;
  font-size: 13px;
  color: var(--am-text);
  cursor: pointer;
  display: flex;
  align-items: center;
  transition: background-color 0.15s ease, color 0.15s ease;
}

.hub-leaf--root {
  height: 38px;
  font-weight: 600;
  padding: 0 10px;
}

.hub-leaf:hover {
  background: var(--am-surface-soft);
  color: var(--am-text-strong);
}

.hub-leaf.is-active {
  background: linear-gradient(90deg, rgba(37, 99, 235, 0.12) 0%, rgba(37, 99, 235, 0.04) 100%);
  color: var(--am-primary);
  font-weight: 600;
}

.hub-leaf.is-active::before {
  content: "";
  position: absolute;
  left: 0;
  top: 7px;
  bottom: 7px;
  width: 3px;
  border-radius: 999px;
  background: var(--am-gradient-brand);
}

.leaf-main {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.leaf-icon {
  color: var(--am-text-subtle);
  transition: color 0.15s ease;
}

.hub-leaf:hover .leaf-icon,
.hub-leaf.is-active .leaf-icon {
  color: var(--am-primary);
}

.menu-item-content {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.menu-badge {
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--am-danger);
  color: #ffffff;
  font-size: 11px;
  font-weight: 600;
  line-height: 18px;
  text-align: center;
}

.pilot-badge {
  margin: 14px 4px 0;
  padding: 8px 10px;
  border-radius: 9px;
  background: var(--am-warning-soft);
  border: 1px solid #fde68a;
  color: #92400e;
  font-size: 11.5px;
  font-weight: 500;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
}

.pilot-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #f59e0b;
}

.shell-main {
  padding: 20px 24px;
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow-y: auto;
}

.shell-main--fixed {
  overflow: hidden;
}

/* Spotlight Command Palette */
:deep(.spotlight-dialog .el-dialog__header) {
  padding: 12px 16px;
  background: var(--am-surface);
}

:deep(.spotlight-dialog .el-dialog__body) {
  padding: 14px 16px 12px;
}

.spotlight-search-head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.spotlight-search-icon {
  color: var(--am-primary);
  flex-shrink: 0;
}

.spotlight-input :deep(.el-input__wrapper) {
  box-shadow: none !important;
  padding-left: 0;
  padding-right: 0;
  font-size: 14px;
}

.spotlight-esc-btn {
  appearance: none;
  border: 1px solid var(--am-border);
  background: var(--am-surface-muted);
  color: var(--am-text-muted);
  border-radius: 6px;
  padding: 2px 8px;
  font-size: 11px;
  cursor: pointer;
  flex-shrink: 0;
}

.spotlight-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.spotlight-section-title {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--am-text-subtle);
  margin-bottom: 6px;
  padding: 0 2px;
}

.spotlight-actions-row,
.spotlight-recent-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.spotlight-action-pill,
.spotlight-recent-chip {
  appearance: none;
  border: 1px solid var(--am-border);
  background: var(--am-surface-muted);
  color: var(--am-text);
  border-radius: 999px;
  padding: 5px 11px;
  font-size: 12px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease, color 0.15s ease;
}

.spotlight-action-pill:hover,
.spotlight-recent-chip:hover {
  border-color: #93c5fd;
  background: var(--am-primary-soft);
  color: var(--am-primary);
}

.quick-jump-object {
  margin-bottom: 12px;
  padding: 12px;
  border-radius: 10px;
  border: 1px solid #93c5fd;
  background: var(--am-primary-soft);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.quick-jump-object-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--am-text-strong);
}

.quick-jump-object-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.quick-jump-obj-btn {
  appearance: none;
  border: 1px solid #93c5fd;
  background: #ffffff;
  color: #1d4ed8;
  border-radius: 999px;
  padding: 4px 12px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.quick-jump-obj-btn:hover {
  background: var(--am-primary);
  border-color: var(--am-primary);
  color: #ffffff;
}

.quick-jump-list {
  max-height: 256px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.quick-jump-item,
.quick-jump-ask {
  appearance: none;
  width: 100%;
  border: 1px solid transparent;
  background: var(--am-surface);
  border-radius: 9px;
  padding: 8px 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  cursor: pointer;
  text-align: left;
  transition: border-color 0.12s ease, background-color 0.12s ease;
}

.quick-jump-item:hover,
.quick-jump-item.is-selected {
  border-color: #bfdbfe;
  background: var(--am-primary-soft);
}

.quick-jump-item-left {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.quick-jump-icon-box {
  width: 28px;
  height: 28px;
  border-radius: 7px;
  background: var(--am-surface-soft);
  color: var(--am-primary);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.quick-jump-item.is-selected .quick-jump-icon-box {
  background: var(--am-primary);
  color: #ffffff;
}

.quick-jump-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--am-text-strong);
}

.quick-jump-group {
  font-size: 11.5px;
  color: var(--am-text-muted);
}

.quick-jump-ask-group {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.quick-jump-ask {
  border-color: #93c5fd;
  background: #eff6ff;
  color: #1d4ed8;
  font-size: 13px;
  font-weight: 600;
}

.quick-jump-ask--secondary {
  border-color: var(--am-border);
  background: var(--am-surface-muted);
  color: var(--am-text);
  font-weight: 500;
}

.quick-jump-ask-left {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.quick-jump-ask:hover,
.quick-jump-ask.is-selected {
  background: #dbeafe;
  border-color: var(--am-primary);
}

.spotlight-footer {
  margin-top: 14px;
  padding-top: 10px;
  border-top: 1px solid var(--am-border);
  display: flex;
  align-items: center;
  gap: 16px;
  font-size: 11.5px;
  color: var(--am-text-subtle);
}

.spotlight-footer kbd {
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--am-surface-muted);
  border: 1px solid var(--am-border);
  color: var(--am-text-muted);
  font-family: inherit;
  margin-right: 3px;
}

.perm-summary-head {
  padding: 12px 14px;
  border-radius: 10px;
  background: var(--am-surface-muted);
  border: 1px solid var(--am-border);
  margin-bottom: 14px;
  font-size: 13px;
}

.perm-meta-label {
  color: var(--am-text-muted);
}

.cap-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.cap-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--am-border);
  background: #ffffff;
}

.cap-item--disabled {
  opacity: 0.52;
  background: #f8fafc;
}

.cap-icon {
  flex-shrink: 0;
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 6px;
  background: #ecfdf5;
  color: #047857;
  font-weight: 600;
}

.cap-item--disabled .cap-icon {
  background: #f1f5f9;
  color: #64748b;
}

.cap-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--am-text-strong);
}

.cap-desc {
  font-size: 12px;
  color: var(--am-text-muted);
  margin-top: 2px;
}

@media (max-width: 1180px) {
  .header-breadcrumb,
  .brand-sub {
    display: none;
  }
}

@media (max-width: 900px) {
  .shell-main--fixed {
    overflow-y: auto;
  }
  .quick-jump-trigger .trigger-text {
    display: none;
  }
}

@media (max-width: 720px) {
  .shell-header {
    padding: 8px 12px;
    gap: 8px;
  }
  .aside-toggle-btn,
  .switcher-label,
  .aside-hub-toolbar,
  .aside-shortcuts,
  .aside-rail {
    display: none;
  }
  .aside-inner--desktop-hidden {
    display: flex;
  }
  .header-switchers {
    order: 1;
    width: 100%;
  }
  .switcher-pill {
    width: 100%;
  }
  .switcher-pill .el-select {
    min-width: 0;
  }
  .shell-body {
    flex-direction: column;
  }
  .shell-aside {
    width: 100% !important;
    overflow-x: auto;
    border-right: none;
    border-bottom: 1px solid var(--am-border);
  }
  .aside-inner {
    flex-direction: row;
    align-items: center;
    width: max-content;
    padding: 6px 8px;
  }
  .hub-nav-root,
  .hub-section,
  .hub-children {
    display: flex;
    flex-direction: row;
    align-items: center;
    gap: 4px;
    padding: 0;
  }
  .hub-header {
    display: none;
  }
  .hub-children {
    display: flex !important;
  }
  .hub-leaf {
    padding: 0 10px;
    white-space: nowrap;
  }
  .pilot-badge {
    margin: 0 8px;
    padding: 5px 8px;
  }
  .shell-main {
    padding: 12px;
  }
}
</style>
