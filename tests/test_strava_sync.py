"""Exercise the registered sync action with synthetic Google, Garmin and Strava data."""

from copy import deepcopy
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from custom_components import google_health_garmin_weight_sync as bridge
from custom_components.google_health_garmin_weight_sync.config_flow import StravaConfigFlow


class SyncTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.hass = MagicMock()
        self.hass.async_create_background_task.side_effect = lambda coro, name: coro.close()
        self.hass.services.has_service.return_value = True
        self.hass.services.async_call = AsyncMock()
        self.weights = [(1, 72), (3, 70), (2, 71)]
        self.google = SimpleNamespace(weight=Mock(), body_fat=Mock())
        self.google.weight.list = AsyncMock(side_effect=lambda **kw: self.pages(self.weights))
        self.google.body_fat.list = AsyncMock(side_effect=lambda **kw: self.pages([]))
        body = SimpleNamespace(api=self.google)
        self.hass.config_entries.async_entries.return_value = [
            SimpleNamespace(runtime_data=SimpleNamespace(body_coordinator=body))
        ]
        self.entry = MagicMock()
        self.entry.data = {"token": {"refresh_token": "test-token"}}
        self.hass.config_entries.async_loaded_entries.return_value = [self.entry]
        self.hass.config_entries.async_update_entry.side_effect = (
            lambda entry, data: setattr(entry, "data", data)
        )
        self.response = MagicMock(status=200)
        context = MagicMock()
        context.__aenter__.return_value = self.response
        self.put = self.entry.runtime_data.async_request = AsyncMock(return_value=context)
        self.garmin = None
        self.store = MagicMock()
        self.store.async_load = AsyncMock(side_effect=lambda: deepcopy(self.garmin))
        self.store.async_save = AsyncMock(side_effect=self.save)
        self.enterContext(patch.object(bridge, "Store", return_value=self.store))
        self.enterContext(patch.object(bridge, "async_track_time_interval"))

    async def pages(self, weights):
        for day, kg in weights:
            data = SimpleNamespace(start_time=f"2026-11-0{day}T07:00:00Z", weight_grams=1000 * kg)
            yield SimpleNamespace(data_points=[SimpleNamespace(name=str(day), data=data)])

    def save(self, value):
        self.garmin = deepcopy(value)

    async def setup_action(self, **options):
        config = bridge.CONFIG_SCHEMA({bridge.DOMAIN: {"start_date": "2026-11-01", **options}})
        await bridge.async_setup(self.hass, config)
        return self.hass.services.async_register.call_args.args[2]

    async def test_preview_and_default_off_for_existing_live_garmin(self):
        for options in ({"dry_run": False}, {"dry_run": True, "strava_dry_run": False}):
            run = await self.setup_action(**options)
            with self.assertLogs(bridge.__name__, level="INFO") as logs:
                await run(None)
            self.assertIn("DRY RUN Strava profile weight: 70.000", "\n".join(logs.output))
        self.put.assert_not_awaited()
        self.assertNotIn("last_weight_at", self.entry.data)
        self.assertEqual(self.hass.services.async_call.await_count, 3)

    async def test_strava_failure_restart_retry_and_late_backfill(self):
        run = await self.setup_action(dry_run=False, strava_dry_run=False)
        self.response.status = 429
        await run(None)
        self.assertNotIn("last_weight_at", self.entry.data)
        self.assertEqual(len(self.garmin["seen"]), 3)
        self.response.status = 200
        run = await self.setup_action(dry_run=False, strava_dry_run=False)
        await run(None)
        self.assertEqual(self.put.await_count, 2)
        self.assertEqual(self.put.await_args.args, ("PUT", "https://www.strava.com/api/v3/athlete"))
        self.assertEqual(self.put.await_args.kwargs["data"], {"weight": "70.0"})
        self.assertEqual(self.entry.data["last_weight_at"], "2026-11-03T07:00:00+00:00")
        self.assertEqual(self.entry.data["token"]["refresh_token"], "test-token")
        self.assertEqual(self.hass.services.async_call.await_count, 3)
        self.weights = [(1, 72)]
        await run(None)
        self.assertEqual(self.put.await_count, 2)

    async def test_garmin_unavailable_then_recovers(self):
        run = await self.setup_action(dry_run=False, strava_dry_run=False)
        self.hass.services.has_service.return_value = False
        await run(None)
        self.hass.services.async_call.assert_not_awaited()
        self.put.assert_awaited_once()
        self.weights = [(2, 71)]
        await run(None)
        self.put.assert_awaited_once()
        self.weights = [(1, 72), (2, 71), (3, 70)]
        self.hass.services.has_service.return_value = True
        await run(None)
        self.assertEqual(self.hass.services.async_call.await_count, 3)
        self.put.assert_awaited_once()

    async def test_garmin_only_install(self):
        self.hass.config_entries.async_loaded_entries.return_value = []
        run = await self.setup_action(dry_run=False)
        await run(None)
        self.assertEqual(self.hass.services.async_call.await_count, 3)
        self.put.assert_not_awaited()

    async def test_oauth_requires_profile_write(self):
        flow = StravaConfigFlow()
        self.assertEqual(flow.extra_authorize_data["scope"], "profile:write")
        with patch.object(flow, "async_abort") as abort:
            await flow.async_oauth_create_entry({"token": {"scope": "read"}})
        abort.assert_called_once_with(reason="missing_profile_write")
