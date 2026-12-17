import { defineStore } from "pinia";
import { ref } from "vue";

const STORAGE_COLLAPSED = "automind.nav.collapsed";
const STORAGE_PINNED = "automind.nav.pinned";
const STORAGE_RECENT = "automind.nav.recent";
const MAX_RECENT = 5;

function readBool(key: string, fallback: boolean): boolean {
  try {
    const raw = window.localStorage.getItem(key);
    if (raw === null) return fallback;
    return raw === "1";
  } catch {
    return fallback;
  }
}

function readStringArray(key: string): string[] {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((item): item is string => typeof item === "string" && item.startsWith("/"));
  } catch {
    return [];
  }
}

function writeStorage(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // Ignore storage quota or private mode failures
  }
}

export const useNavPrefsStore = defineStore("navPrefs", () => {
  const sidebarCollapsed = ref<boolean>(readBool(STORAGE_COLLAPSED, false));
  const pinnedPaths = ref<string[]>(readStringArray(STORAGE_PINNED));
  const recentPaths = ref<string[]>(readStringArray(STORAGE_RECENT));

  function setSidebarCollapsed(next: boolean): void {
    sidebarCollapsed.value = next;
    writeStorage(STORAGE_COLLAPSED, next ? "1" : "0");
  }

  function toggleSidebar(): void {
    setSidebarCollapsed(!sidebarCollapsed.value);
  }

  function isPinned(path: string): boolean {
    return pinnedPaths.value.includes(path);
  }

  function togglePin(path: string): void {
    if (!path || path === "/login" || path === "/workspace") return;
    if (isPinned(path)) {
      pinnedPaths.value = pinnedPaths.value.filter((item) => item !== path);
    } else {
      pinnedPaths.value = [path, ...pinnedPaths.value].slice(0, 8);
    }
    writeStorage(STORAGE_PINNED, JSON.stringify(pinnedPaths.value));
  }

  function recordVisit(path: string): void {
    if (!path || path === "/login" || path === "/workspace") return;
    const next = [path, ...recentPaths.value.filter((item) => item !== path)].slice(0, MAX_RECENT);
    recentPaths.value = next;
    writeStorage(STORAGE_RECENT, JSON.stringify(next));
  }

  return {
    sidebarCollapsed,
    pinnedPaths,
    recentPaths,
    setSidebarCollapsed,
    toggleSidebar,
    isPinned,
    togglePin,
    recordVisit,
  };
});
