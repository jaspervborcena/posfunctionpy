import unittest

from ai_engine.exceptions.ai_exceptions import AccessDeniedError
from ai_engine.security.permissions import (
    resolve_store_scope,
)


class ReportingPermissionTests(unittest.TestCase):
    def setUp(self):
        self.user = {
            "auth_email": "admin@example.com",
            "auth_email_verified": True,
            "email": "admin@example.com",
            "permissions": {"roleId": "admin"},
        }

    def test_admin_gets_global_company_and_store_scope(self):
        scope = resolve_store_scope(self.user)
        self.assertTrue(scope.all_companies)
        self.assertEqual(scope.store_ids_by_company, ())

    def test_store_roles_are_limited_to_assigned_store_ids_and_company(self):
        for role_id in ("manager", "owner", "creator"):
            user = {
                **self.user,
                "permissions": {
                    "companyId": "company-1",
                    "storeId": "store-1",
                    "roleId": role_id,
                },
            }
            with self.subTest(role_id=role_id):
                scope = resolve_store_scope(user)
                self.assertFalse(scope.all_companies)
                self.assertEqual(
                    scope.store_ids_by_company,
                    (("company-1", ("store-1",)),),
                )

    def test_multiple_store_assignments_are_grouped_by_company(self):
        self.user["permissions"] = [
            {"companyId": "company-1", "storeId": "store-b", "roleId": "manager"},
            {"companyId": "company-1", "storeId": "store-a", "roleId": "owner"},
            {"companyId": "company-2", "storeId": "store-c", "roleId": "creator"},
        ]
        scope = resolve_store_scope(self.user)
        self.assertEqual(
            scope.store_ids_by_company,
            (
                ("company-1", ("store-a", "store-b")),
                ("company-2", ("store-c",)),
            ),
        )

    def test_admin_role_in_permission_list_grants_global_scope(self):
        self.user["permissions"] = [
            {"companyId": "company-1", "storeId": "store-1", "roleId": "manager"},
            {"roleId": "admin"},
        ]
        scope = resolve_store_scope(self.user)
        self.assertTrue(scope.all_companies)
        self.assertEqual(scope.store_ids_by_company, ())

    def test_unsupported_or_incomplete_permissions_are_denied(self):
        variants = [
            {**self.user, "auth_email": "other@example.com"},
            {**self.user, "permissions": {"companyId": "company-1", "roleId": "cashier"}},
            {**self.user, "permissions": {"companyId": "company-1", "roleId": "manager"}},
            {**self.user, "auth_email_verified": False},
        ]
        for user in variants:
            with self.subTest(user=user):
                with self.assertRaises(AccessDeniedError):
                    resolve_store_scope(user)

    def test_denied_user_cannot_resolve_store_scope(self):
        self.user["permissions"] = {
            "companyId": "company-1",
            "storeId": "store-1",
            "roleId": "cashier",
        }
        with self.assertRaises(AccessDeniedError):
            resolve_store_scope(self.user)


if __name__ == "__main__":
    unittest.main()
