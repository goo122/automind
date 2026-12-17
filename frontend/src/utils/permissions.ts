export const PERM_TENANT_READ = "tenant:read";
export const PERM_TENANT_PROJECT_CREATE = "tenant:project:create";
export const PERM_TENANT_PROJECT_LIST_META = "tenant:project:list_meta";
export const PERM_TENANT_MEMBER_READ = "tenant:member:read";
export const PERM_TENANT_MEMBER_MANAGE_MEMBER = "tenant:member:manage_member";
export const PERM_TENANT_MEMBER_MANAGE_ADMIN = "tenant:member:manage_admin";
export const PERM_TENANT_AUDIT_READ = "tenant:audit:read";

export const PERM_PROJECT_META_READ = "project:meta:read";
export const PERM_PROJECT_MEMBER_READ = "project:member:read";
export const PERM_PROJECT_MEMBER_MANAGE_REGULAR = "project:member:manage_regular";
export const PERM_PROJECT_MEMBER_MANAGE_ADMIN = "project:member:manage_admin";
export const PERM_PROJECT_KB_READ = "project:kb:read";
export const PERM_PROJECT_KB_MANAGE = "project:kb:manage";
export const PERM_PROJECT_DOC_UPLOAD = "project:doc:upload";
export const PERM_PROJECT_DOC_DELETE = "project:doc:delete";
export const PERM_PROJECT_QA_QUERY = "project:qa:query";
export const PERM_PROJECT_AUDIT_READ = "project:audit:read";
export const PERM_PROJECT_CLAIM_REVIEW = "project:claim:review";
export const PERM_PROJECT_AGENT_WORK_ORDER_CREATE = "project:agent:work_order:create";
export const PERM_PROJECT_AGENT_PRICE_ADJUST = "project:agent:price_adjust:request";
export const PERM_PROJECT_AGENT_WORK_ORDER_APPROVE = "project:agent:work_order:approve";
export const PERM_PROJECT_AGENT_PRICE_ADJUST_APPROVE = "project:agent:price_adjust:approve";
export const PERM_PROJECT_AGENT_APPROVAL_DECIDE = "project:agent:approval:decide";
export const PERM_PROJECT_DISPOSITION_READ = "project:disposition:read";
export const PERM_PROJECT_DELIVERY = "project:delivery:manage";
export const PERM_PROJECT_DISPOSITION_BATCH_CONFIRM = "project:disposition:batch:confirm";
export const PERM_PROJECT_INSPECTION_APPLY = "project:inspection:apply";

export type Permission =
  | typeof PERM_TENANT_READ
  | typeof PERM_TENANT_PROJECT_CREATE
  | typeof PERM_TENANT_PROJECT_LIST_META
  | typeof PERM_TENANT_MEMBER_READ
  | typeof PERM_TENANT_MEMBER_MANAGE_MEMBER
  | typeof PERM_TENANT_MEMBER_MANAGE_ADMIN
  | typeof PERM_TENANT_AUDIT_READ
  | typeof PERM_PROJECT_META_READ
  | typeof PERM_PROJECT_MEMBER_READ
  | typeof PERM_PROJECT_MEMBER_MANAGE_REGULAR
  | typeof PERM_PROJECT_MEMBER_MANAGE_ADMIN
  | typeof PERM_PROJECT_KB_READ
  | typeof PERM_PROJECT_KB_MANAGE
  | typeof PERM_PROJECT_DOC_UPLOAD
  | typeof PERM_PROJECT_DOC_DELETE
  | typeof PERM_PROJECT_QA_QUERY
  | typeof PERM_PROJECT_AUDIT_READ
  | typeof PERM_PROJECT_AGENT_WORK_ORDER_CREATE
  | typeof PERM_PROJECT_AGENT_PRICE_ADJUST
  | typeof PERM_PROJECT_AGENT_WORK_ORDER_APPROVE
  | typeof PERM_PROJECT_CLAIM_REVIEW
  | typeof PERM_PROJECT_AGENT_PRICE_ADJUST_APPROVE
  | typeof PERM_PROJECT_AGENT_APPROVAL_DECIDE
  | typeof PERM_PROJECT_DISPOSITION_READ
  | typeof PERM_PROJECT_DELIVERY
  | typeof PERM_PROJECT_DISPOSITION_BATCH_CONFIRM
  | typeof PERM_PROJECT_INSPECTION_APPLY;

const TENANT_ROLE_PERMISSIONS: Record<string, readonly Permission[]> = {
  tenant_owner: [
    PERM_TENANT_READ,
    PERM_TENANT_PROJECT_CREATE,
    PERM_TENANT_PROJECT_LIST_META,
    PERM_TENANT_MEMBER_READ,
    PERM_TENANT_MEMBER_MANAGE_MEMBER,
    PERM_TENANT_MEMBER_MANAGE_ADMIN,
    PERM_TENANT_AUDIT_READ,
    PERM_PROJECT_META_READ,
    PERM_PROJECT_MEMBER_READ,
    PERM_PROJECT_MEMBER_MANAGE_REGULAR,
    PERM_PROJECT_MEMBER_MANAGE_ADMIN,
  ],
  tenant_admin: [
    PERM_TENANT_READ,
    PERM_TENANT_PROJECT_CREATE,
    PERM_TENANT_PROJECT_LIST_META,
    PERM_TENANT_MEMBER_READ,
    PERM_TENANT_MEMBER_MANAGE_MEMBER,
    PERM_TENANT_AUDIT_READ,
    PERM_PROJECT_META_READ,
    PERM_PROJECT_MEMBER_READ,
    PERM_PROJECT_MEMBER_MANAGE_REGULAR,
    PERM_PROJECT_MEMBER_MANAGE_ADMIN,
  ],
  tenant_member: [PERM_TENANT_READ],
};

const PROJECT_ROLE_PERMISSIONS: Record<string, readonly Permission[]> = {
  project_admin: [
    PERM_PROJECT_META_READ,
    PERM_PROJECT_MEMBER_READ,
    PERM_PROJECT_MEMBER_MANAGE_REGULAR,
    PERM_PROJECT_KB_READ,
    PERM_PROJECT_KB_MANAGE,
    PERM_PROJECT_DOC_UPLOAD,
    PERM_PROJECT_DOC_DELETE,
    PERM_PROJECT_QA_QUERY,
    PERM_PROJECT_AUDIT_READ,
    PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
    PERM_PROJECT_AGENT_PRICE_ADJUST,
    PERM_PROJECT_AGENT_WORK_ORDER_APPROVE,
    PERM_PROJECT_CLAIM_REVIEW,
    PERM_PROJECT_AGENT_PRICE_ADJUST_APPROVE,
    PERM_PROJECT_AGENT_APPROVAL_DECIDE,
    PERM_PROJECT_DISPOSITION_READ,
    PERM_PROJECT_DISPOSITION_BATCH_CONFIRM,
    PERM_PROJECT_DELIVERY,
    PERM_PROJECT_INSPECTION_APPLY,
  ],
  analyst: [
    PERM_PROJECT_META_READ,
    PERM_PROJECT_KB_READ,
    PERM_PROJECT_QA_QUERY,
    PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
    PERM_PROJECT_AGENT_PRICE_ADJUST,
    PERM_PROJECT_DISPOSITION_READ,
  ],
  operator: [
    PERM_PROJECT_DELIVERY,
    PERM_PROJECT_META_READ,
    PERM_PROJECT_KB_READ,
    PERM_PROJECT_DOC_UPLOAD,
    PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
    PERM_PROJECT_DISPOSITION_READ,
  ],
  auditor: [PERM_PROJECT_META_READ, PERM_PROJECT_KB_READ, PERM_PROJECT_AUDIT_READ],
};

export function computeEffectivePermissions(
  tenantRole: string | null | undefined,
  projectRole: string | null | undefined,
): ReadonlySet<Permission> {
  const perms = new Set<Permission>();
  if (tenantRole && tenantRole in TENANT_ROLE_PERMISSIONS) {
    for (const p of TENANT_ROLE_PERMISSIONS[tenantRole]) {
      perms.add(p);
    }
  }
  if (projectRole && projectRole in PROJECT_ROLE_PERMISSIONS) {
    for (const p of PROJECT_ROLE_PERMISSIONS[projectRole]) {
      perms.add(p);
    }
  }
  return perms;
}

export function hasAnyPermission(
  granted: ReadonlySet<Permission>,
  required?: readonly Permission[],
): boolean {
  if (!required || required.length === 0) {
    return true;
  }
  return required.some((perm) => granted.has(perm));
}

export const TENANT_ROLE_LABELS: Record<string, string> = {
  tenant_owner: "集团所有者",
  tenant_admin: "集团管理员",
  tenant_member: "集团成员",
};

export const PROJECT_ROLE_LABELS: Record<string, string> = {
  project_admin: "业务线管理员",
  analyst: "业务分析员",
  operator: "资料管理员",
  auditor: "合规审计员",
};
