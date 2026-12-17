"""Fine-grained RBAC permissions and role mappings (never authorize by raw role names alone)."""

from __future__ import annotations

# Tenant-level permissions
PERM_TENANT_READ = "tenant:read"
PERM_TENANT_PROJECT_CREATE = "tenant:project:create"
PERM_TENANT_PROJECT_LIST_META = "tenant:project:list_meta"
PERM_TENANT_MEMBER_READ = "tenant:member:read"
PERM_TENANT_MEMBER_MANAGE_MEMBER = "tenant:member:manage_member"
PERM_TENANT_MEMBER_MANAGE_ADMIN = "tenant:member:manage_admin"
PERM_TENANT_AUDIT_READ = "tenant:audit:read"

# Project-level permissions
PERM_PROJECT_META_READ = "project:meta:read"
PERM_PROJECT_MEMBER_READ = "project:member:read"
PERM_PROJECT_MEMBER_MANAGE_REGULAR = "project:member:manage_regular"
PERM_PROJECT_MEMBER_MANAGE_ADMIN = "project:member:manage_admin"
PERM_PROJECT_KB_READ = "project:kb:read"
PERM_PROJECT_KB_MANAGE = "project:kb:manage"
PERM_PROJECT_DOC_UPLOAD = "project:doc:upload"
PERM_PROJECT_DOC_DELETE = "project:doc:delete"
PERM_PROJECT_QA_QUERY = "project:qa:query"
PERM_PROJECT_AUDIT_READ = "project:audit:read"
PERM_PROJECT_CLAIM_REVIEW = "project:claim:review"
PERM_PROJECT_AGENT_WORK_ORDER_CREATE = "project:agent:work_order:create"
PERM_PROJECT_AGENT_PRICE_ADJUST = "project:agent:price_adjust:request"
PERM_PROJECT_AGENT_WORK_ORDER_APPROVE = "project:agent:work_order:approve"
PERM_PROJECT_AGENT_PRICE_ADJUST_APPROVE = "project:agent:price_adjust:approve"
PERM_PROJECT_AGENT_APPROVAL_DECIDE = "project:agent:approval:decide"
PERM_PROJECT_DISPOSITION_READ = "project:disposition:read"
PERM_PROJECT_DELIVERY = "project:delivery:manage"
PERM_PROJECT_DISPOSITION_BATCH_CONFIRM = "project:disposition:batch:confirm"
PERM_PROJECT_INSPECTION_APPLY = "project:inspection:apply"

TENANT_ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "tenant_owner": frozenset(
        {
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
        }
    ),
    "tenant_admin": frozenset(
        {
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
        }
    ),
    "tenant_member": frozenset({PERM_TENANT_READ}),
}

PROJECT_ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "project_admin": frozenset(
        {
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
        }
    ),
    "analyst": frozenset(
        {
            PERM_PROJECT_META_READ,
            PERM_PROJECT_KB_READ,
            PERM_PROJECT_QA_QUERY,
            PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
            PERM_PROJECT_AGENT_PRICE_ADJUST,
            PERM_PROJECT_DISPOSITION_READ,
        }
    ),
    "operator": frozenset(
        {
            PERM_PROJECT_DELIVERY,
            PERM_PROJECT_META_READ,
            PERM_PROJECT_KB_READ,
            PERM_PROJECT_DOC_UPLOAD,
            PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
            PERM_PROJECT_DISPOSITION_READ,
        }
    ),
    "auditor": frozenset(
        {
            PERM_PROJECT_META_READ,
            PERM_PROJECT_KB_READ,
            PERM_PROJECT_AUDIT_READ,
        }
    ),
}


def compute_effective_permissions(
    *,
    tenant_role: str | None,
    project_role: str | None,
) -> frozenset[str]:
    """Compute effective permissions from active tenant and project memberships."""
    perms: set[str] = set()
    if tenant_role and tenant_role in TENANT_ROLE_PERMISSIONS:
        perms |= TENANT_ROLE_PERMISSIONS[tenant_role]
    if project_role and project_role in PROJECT_ROLE_PERMISSIONS:
        perms |= PROJECT_ROLE_PERMISSIONS[project_role]
    return frozenset(perms)
