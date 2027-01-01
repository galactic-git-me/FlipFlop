from datetime import timedelta
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase


class _Scalars:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return _Scalars(self._rows)


class _Session:
    def __init__(self, rows):
        self.rows = rows
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement)
        return _Result(self.rows)


def _run(job_id, status, started_at, heartbeat_at=None):
    from app.models.playbook_refresh_run import PlaybookRefreshRun
    return PlaybookRefreshRun(
        job_id=job_id, actor_id=1, mode='refresh', status=status,
        phase='working', started_at=started_at, heartbeat_at=heartbeat_at,
    )


class ActiveRefreshJobsAuthTests(IsolatedAsyncioTestCase):
    def test_playbook_router_requires_admin_authentication(self):
        from app.api import playbook_service as api
        from app.routes.admin_auth import get_current_admin

        guards = [d.dependency for d in api.router.dependencies]
        self.assertIn(get_current_admin, guards)

    def test_active_jobs_route_is_mounted_on_the_admin_router(self):
        from app.api import playbook_service as api

        paths = {getattr(r, 'path', '') for r in api.router.routes}
        self.assertIn('/playbook-service/refresh/jobs/active', paths)


class ActiveRefreshJobsDataTests(IsolatedAsyncioTestCase):
    async def test_returns_persisted_active_jobs_with_stale_flags(self):
        from app.services import playbook_service as svc

        now = svc._utcnow()
        fresh = _run('fresh-job', 'running', now - timedelta(minutes=1), now - timedelta(seconds=5))
        stale = _run('stale-job', 'queued', now - timedelta(minutes=30))
        session = _Session([fresh, stale])

        payload = await svc.list_active_playbook_refresh_jobs(session, limit=20, offset=0)

        self.assertEqual([j['job_id'] for j in payload['jobs']], ['fresh-job', 'stale-job'])
        self.assertEqual(payload['jobs'][0]['status'], 'running')
        self.assertFalse(payload['jobs'][0]['progress_stale'])
        self.assertTrue(payload['jobs'][1]['progress_stale'])
        self.assertIsNone(payload['next_offset'])

    async def test_empty_table_returns_an_empty_real_result_not_placeholder_data(self):
        from app.services import playbook_service as svc

        payload = await svc.list_active_playbook_refresh_jobs(_Session([]), limit=20, offset=0)

        self.assertEqual(payload, {'jobs': [], 'next_offset': None})

    async def test_pagination_returns_next_offset_only_when_more_rows_exist(self):
        from app.services import playbook_service as svc

        now = svc._utcnow()
        rows = [_run(f'job-{i}', 'queued', now - timedelta(minutes=i)) for i in range(3)]
        session = _Session(rows)  # limit=2 fetches limit+1 rows, so a third row means more pages

        payload = await svc.list_active_playbook_refresh_jobs(session, limit=2, offset=4)

        self.assertEqual([j['job_id'] for j in payload['jobs']], ['job-0', 'job-1'])
        self.assertEqual(payload['next_offset'], 6)

    async def test_only_queued_and_running_rows_are_queried(self):
        from app.services import playbook_service as svc

        session = _Session([])
        await svc.list_active_playbook_refresh_jobs(session, limit=5, offset=0)

        compiled = str(session.statements[0].compile(compile_kwargs={'literal_binds': True}))
        self.assertIn("status IN ('queued', 'running')", compiled)
