from ai_engine.exceptions.ai_exceptions import AccessDeniedError
from ai_engine.models.query_plan import StoreScope


ADMIN_ROLE_ID = "admin"
STORE_SCOPED_ROLE_IDS = frozenset({"manager", "owner", "creator"})


def _verified_user(user_data: dict) -> bool:
    token_email = str(user_data.get("auth_email") or "").strip().lower()
    stored_email = str(user_data.get("email") or "").strip().lower()
    return bool(
        token_email
        and token_email == stored_email
        and user_data.get("auth_email_verified") is True
    )


def _permission_entries(user_data: dict) -> list[dict]:
    permissions = user_data.get("permissions")
    if isinstance(permissions, dict):
        return [permissions]
    if isinstance(permissions, list):
        return [item for item in permissions if isinstance(item, dict)]
    return []


def resolve_store_scope(user_data: dict) -> StoreScope:
    if not _verified_user(user_data):
        raise AccessDeniedError("AI reporting access is not permitted.")

    stores_by_company: dict[str, set[str]] = {}
    for permission in _permission_entries(user_data):
        role_id = permission.get("roleId")
        company_id = permission.get("companyId")
        if not isinstance(role_id, str):
            continue
        role_id = role_id.strip().lower()
        if role_id == ADMIN_ROLE_ID:
            return StoreScope(all_companies=True)
        if role_id in STORE_SCOPED_ROLE_IDS and isinstance(company_id, str):
            company_id = company_id.strip()
            if not company_id:
                continue
            store_id = permission.get("storeId")
            if isinstance(store_id, str) and store_id.strip():
                stores_by_company.setdefault(company_id, set()).add(store_id.strip())

    if not stores_by_company:
        raise AccessDeniedError("AI reporting access is not permitted.")

    return StoreScope(
        store_ids_by_company=tuple(
            (company_id, tuple(sorted(store_ids)))
            for company_id, store_ids in sorted(stores_by_company.items())
        ),
    )
