import { useRoute, useRouter } from "vue-router";

// Consume a task link once so changing projects cannot reopen the same reference.
export function useInboxLink(key: string) {
  const route = useRoute();
  const router = useRouter();
  const value = route.query[key];
  if (typeof value !== "string" || !value.trim()) return "";
  void router.replace({ path: route.path, query: { ...route.query, [key]: undefined } });
  return value.trim();
}
