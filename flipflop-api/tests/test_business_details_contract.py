"""Standalone business disclosure validation, using temporary files only."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from pydantic import ValidationError
from app.services.business_details import BusinessDetails, read_business_details, save_business_details


class BusinessDetailsContract(unittest.TestCase):
    def test_nonlocal_settings_requests_require_admin_authentication(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from fastapi import HTTPException
        from app.routes.admin_auth import get_current_admin
        db=AsyncMock()
        with self.assertRaises(HTTPException) as error:
            asyncio.run(get_current_admin(SimpleNamespace(client=SimpleNamespace(host='198.51.100.1')),authorization=None,db=db))
        self.assertEqual(error.exception.status_code,401)
        db.execute.assert_not_called()

    def test_production_loopback_requests_still_require_admin_authentication(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from fastapi import HTTPException
        from app.routes.admin_auth import get_current_admin
        db=AsyncMock()
        with patch('app.routes.admin_auth.get_settings', return_value=SimpleNamespace(app_env='production')):
            with self.assertRaises(HTTPException) as error:
                asyncio.run(get_current_admin(SimpleNamespace(client=SimpleNamespace(host='127.0.0.1')),authorization=None,db=db))
        self.assertEqual(error.exception.status_code,401)
        db.execute.assert_not_called()

    def test_development_loopback_requests_require_auth_by_default(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from fastapi import HTTPException
        from app.routes.admin_auth import get_current_admin
        db=AsyncMock()
        with patch('app.routes.admin_auth.get_settings', return_value=SimpleNamespace(app_env='dev',dev_loopback_admin_auth=False)):
            with self.assertRaises(HTTPException) as error:
                asyncio.run(get_current_admin(SimpleNamespace(client=SimpleNamespace(host='127.0.0.1')),authorization=None,db=db))
        self.assertEqual(error.exception.status_code,401)
        db.execute.assert_not_called()

    def test_development_loopback_admin_shortcut_requires_explicit_opt_in(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from app.routes.admin_auth import get_current_admin
        db=AsyncMock()
        admin=SimpleNamespace(id=1,is_active=True)
        db.execute=AsyncMock(return_value=SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: admin)))
        with patch('app.routes.admin_auth.get_settings', return_value=SimpleNamespace(app_env='dev',dev_loopback_admin_auth=True)):
            result=asyncio.run(get_current_admin(SimpleNamespace(client=SimpleNamespace(host='127.0.0.1')),authorization=None,db=db))
        self.assertIs(result,admin)
        db.execute.assert_awaited_once()

    def test_test_environment_does_not_enable_implicit_loopback_admin(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from fastapi import HTTPException
        from app.routes.admin_auth import get_current_admin
        db=AsyncMock()
        with patch('app.routes.admin_auth.get_settings', return_value=SimpleNamespace(app_env='test',dev_loopback_admin_auth=False)):
            with self.assertRaises(HTTPException) as error:
                asyncio.run(get_current_admin(SimpleNamespace(client=SimpleNamespace(host='::1')),authorization=None,db=db))
        self.assertEqual(error.exception.status_code,401)
        db.execute.assert_not_called()

    def test_debug_and_log_routers_are_admin_protected(self):
        from app.api.debug import router as debug_router
        from app.api.logs import router as logs_router
        for router in (debug_router, logs_router):
            self.assertTrue(router.dependencies)

    def test_debug_queue_recovery_is_covered_by_router_admin_dependency(self):
        from app.api.debug import router as debug_router
        route = next(route for route in debug_router.routes if route.path == "/debug/queue-recovery")
        self.assertTrue(route.dependant.dependencies or debug_router.dependencies)

    def test_defaults_do_not_invent_a_proprietor_or_weee_membership(self):
        with TemporaryDirectory() as folder, patch('app.services.business_details.BUSINESS_DETAILS_PATH', Path(folder)/'business.json'):
            result=read_business_details()
            self.assertEqual(result.legalName,'')
            self.assertEqual(result.weeeTakebackRoute,'unconfirmed')

    def test_settings_round_trip_without_database_changes(self):
        with TemporaryDirectory() as folder, patch('app.services.business_details.BUSINESS_DETAILS_PATH', Path(folder)/'business.json'):
            details=BusinessDetails(legalName='Test Proprietor',tradingName='Test Shop',address='Public business address',phone='01234567890')
            self.assertEqual(save_business_details(details),details)
            self.assertEqual(read_business_details(),details)
            self.assertEqual(len(list(Path(folder).iterdir())),1)

    def test_invalid_email_route_and_unexpected_private_fields_are_rejected(self):
        for invalid in ({'email':'not-an-email'},{'weeeTakebackRoute':'invented'},{'openrouter_api_key':'must-not-be-published'}):
            with self.assertRaises(ValidationError): BusinessDetails(**invalid)


if __name__=='__main__': unittest.main()
