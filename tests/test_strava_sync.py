"""Exercise the registered sync action with synthetic Google, Garmin and Strava data."""

from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from custom_components import google_health_garmin_weight_sync as bridge
from custom_components.google_health_garmin_weight_sync.config_flow import StravaConfigFlow, SyncOptionsFlow, settings_form


class SyncTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.hass = MagicMock()
        self.hass.services.has_service.return_value = True
        self.hass.services.async_call = AsyncMock()
        self.weights = [(1, 72), (3, 70), (2, 71)]
        self.google = SimpleNamespace(weight=Mock(), body_fat=Mock())
        self.google.weight.list = AsyncMock(side_effect=lambda **kw: self.pages(self.weights))
        self.google.body_fat.list = AsyncMock(side_effect=lambda **kw: self.pages([]))
        body = SimpleNamespace(api=self.google)
        self.entry = MagicMock()
        self.entry.data = {"token": {"refresh_token": "test-token"}}
        self.entry.options = {}
        google_entry = SimpleNamespace(runtime_data=SimpleNamespace(body_coordinator=body))
        self.hass.config_entries.async_entries.side_effect = (
            lambda domain: [self.entry] if domain == bridge.DOMAIN else [google_entry]
        )
        self.hass.config_entries.async_update_entry.side_effect = (
            lambda entry, **updates: vars(entry).update(updates)
        )
        self.response = MagicMock(status=200)
        context = MagicMock()
        context.__aenter__.return_value = self.response
        self.put = AsyncMock(return_value=context)
        self.garmin = None
        self.store = MagicMock()
        self.store.async_load = AsyncMock(side_effect=lambda: deepcopy(self.garmin))
        self.store.async_save = AsyncMock(side_effect=self.save)
        self.enterContext(patch.object(bridge, "Store", return_value=self.store))
        self.interval = self.enterContext(patch.object(bridge, "async_track_time_interval"))
        self.startup = self.enterContext(patch.object(bridge, "async_call_later"))

    async def pages(self, weights):
        for day, kg in weights:
            data = SimpleNamespace(start_time=f"2026-11-0{day}T07:00:00Z", weight_grams=1000 * kg)
            yield SimpleNamespace(data_points=[SimpleNamespace(name=str(day), data=data)])

    def save(self, value):
        self.garmin = deepcopy(value)

    async def setup_action(self, **options):
        self.entry.options = bridge.stored_options({"start_date": "2026-11-01", **options})
        await bridge.async_setup_entry(self.hass, self.entry)
        self.entry.runtime_data.strava = SimpleNamespace(async_request=self.put)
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

    async def test_datetime_timestamps_from_new_google_client(self):
        async def pages(**kwargs):
            data = SimpleNamespace(start_time=datetime(2026, 11, 2, 7, tzinfo=UTC), weight_grams=71000)
            fat = SimpleNamespace(start_time=datetime(2026, 11, 2, 7, tzinfo=UTC), percentage=15.5)

            async def result(point):
                yield SimpleNamespace(data_points=[SimpleNamespace(name="new", data=point)])
            return result(data), result(fat)

        weight, fat = await pages()
        self.google.weight.list = AsyncMock(return_value=weight)
        self.google.body_fat.list = AsyncMock(return_value=fat)
        run = await self.setup_action(dry_run=False)
        await run(None)
        sent = self.hass.services.async_call.await_args.args[2]
        self.assertEqual(sent, {"weight": 71.0, "timestamp": "2026-11-02T07:00:00+00:00", "percent_fat": 15.5})

    async def test_outlier_is_held_from_garmin_and_strava(self):
        self.weights = [(1, 66.9), (2, 66.6), (3, 66.5), (4, 73.31)]
        run = await self.setup_action(dry_run=False, strava_dry_run=False)
        with self.assertLogs(bridge.__name__, level="WARNING") as logs:
            await run(None)
        self.assertIn("Holding back 73.31 kg", "\n".join(logs.output))
        sent = [call.args[2]["weight"] for call in self.hass.services.async_call.await_args_list]
        self.assertEqual(sent, [66.9, 66.6, 66.5])
        self.assertEqual(self.put.await_args.kwargs["data"], {"weight": "66.5"})
        self.weights.append((5, 65.8))
        with self.assertNoLogs(bridge.__name__, level="WARNING"):
            await run(None)
        self.assertEqual(self.hass.services.async_call.await_args.args[2]["weight"], 65.8)

    def test_split_outliers_releases_a_sustained_change(self):
        def rows(*weights):
            return [(datetime(2026, 11, day, tzinfo=UTC), str(day), kg) for day, kg in enumerate(weights, 1)]

        change = rows(70, 70, 70, 64, 64.5, 65)
        self.assertEqual(bridge.split_outliers(change), (change, []))
        strays = rows(70, 70, 70, 64, 70, 64, 70, 64)
        accepted, held = bridge.split_outliers(strays)
        self.assertEqual([row[1] for row in held], ["4", "6", "8"])
        self.assertEqual(len(accepted), 5)

    async def test_garmin_only_install(self):
        self.entry.data = {}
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

    async def test_missing_credentials_resumes_existing_oauth_flow(self):
        flow = StravaConfigFlow()
        missing = {"type": "abort", "reason": "missing_credentials"}
        authorize = {"type": "external", "step_id": "auth"}
        with patch.object(flow, "async_step_pick_implementation", side_effect=[missing, missing, authorize]):
            with patch.object(flow, "async_show_form") as form:
                await flow.async_step_connect_strava()
                self.assertEqual(form.call_args.kwargs["step_id"], "connect_strava")
                self.assertEqual(form.call_args.kwargs["errors"], {})
                await flow.async_step_connect_strava({})
                self.assertEqual(form.call_args.kwargs["errors"], {"base": "credentials_not_found"})
                self.assertEqual(await flow.async_step_connect_strava({}), authorize)

    async def test_legacy_yaml_with_strava_imports_only_once(self):
        original_data = {**self.entry.data, "last_weight_at": "2026-11-03T07:00:00+00:00"}
        self.entry.data = original_data
        config = bridge.CONFIG_SCHEMA({bridge.DOMAIN: {
            "start_date": "2026-11-03", "dry_run": False, "interval_hours": 7,
            "overlap_days": 5, "entity_id": "sensor.garmin_weight",
        }})
        await bridge.async_setup(self.hass, config)
        self.assertEqual(self.entry.options, {
            "start_date": "2026-11-03", "dry_run": False, "interval_hours": 7,
            "strava_dry_run": True, "overlap_days": 5, "entity_id": "sensor.garmin_weight",
            "source": "google_health",
        })
        self.entry.options = {**self.entry.options, "interval_hours": 4}
        await bridge.async_setup(self.hass, config)
        await bridge.async_setup(self.hass, {})
        self.assertEqual(self.entry.options["interval_hours"], 4)
        self.assertEqual(self.entry.data, original_data)
        self.hass.config_entries.flow.async_init.assert_not_called()

    async def test_import_without_strava_and_new_ui_setup(self):
        self.hass.config_entries.async_entries.side_effect = None
        self.hass.config_entries.async_entries.return_value = []
        config = bridge.CONFIG_SCHEMA({bridge.DOMAIN: {"dry_run": False}})
        await bridge.async_setup(self.hass, config)
        kwargs = self.hass.config_entries.flow.async_init.call_args.kwargs
        self.assertEqual(kwargs["context"], {"source": "import"})
        self.assertFalse(kwargs["data"]["dry_run"])
        flow = StravaConfigFlow()
        with patch.object(flow, "_async_current_entries", return_value=[]):
            with patch.object(flow, "async_create_entry") as create:
                await flow.async_step_import(kwargs["data"])
                self.assertFalse(create.call_args.kwargs["options"]["dry_run"])
                self.assertEqual(create.call_args.kwargs["data"], {})
            with patch.object(flow, "async_show_form") as form:
                await flow.async_step_user()
                defaults = form.call_args.kwargs["data_schema"]({})
            self.assertTrue(defaults["dry_run"])
            self.assertTrue(defaults["strava_dry_run"])

    async def test_options_clear_optional_sensor_and_reload_scheduler(self):
        old_action = await self.setup_action(entity_id="sensor.garmin_weight")
        form = settings_form(self.entry.options)
        submitted = form({"interval_hours": 8})
        flow = SyncOptionsFlow()
        with patch.object(flow, "async_create_entry") as create:
            await flow.async_step_init(submitted)
        updated = create.call_args.kwargs["data"]
        self.assertNotIn("entity_id", updated)
        self.assertEqual(updated["interval_hours"], 8)
        await bridge.async_unload_entry(self.hass, self.entry)
        for call in self.entry.async_on_unload.call_args_list:
            call.args[0]()
        self.interval.return_value.assert_called_once()
        self.startup.return_value.assert_called_once()
        self.hass.services.async_remove.assert_called_once_with(bridge.DOMAIN, "sync")
        await old_action(None)
        self.google.weight.list.assert_not_called()
        self.entry.options = updated
        await bridge.async_setup_entry(self.hass, self.entry)
        self.assertEqual(self.interval.call_args.args[2].total_seconds(), 8 * 3600)

    async def setup_aria(self, **options):
        await self.setup_action(source="aria_reborn", aria_person="Alex", dry_run=False, strava_dry_run=False, **options)
        call = self.hass.bus.async_listen.call_args
        self.assertEqual(call.args[0], "aria_reborn_measurement")

        async def weigh(day, kg, status="accepted", user="Alex", fat=15.5, key=None):
            data = {
                "measurement_id": key or f"{day}-{kg}", "status": status, "user": user, "weight_kg": kg,
                "body_fat_percent": fat, "measured_at": f"2026-11-0{day}T07:00:00+00:00",
            }
            if call.kwargs["event_filter"](data):
                await call.args[1](SimpleNamespace(data=data))
        return weigh

    def sent(self):
        return [(c.args[2]["weight"], c.args[2].get("percent_fat")) for c in self.hass.services.async_call.await_args_list]

    async def test_aria_sends_only_accepted_weighins_of_this_person(self):
        weigh = await self.setup_aria()
        await weigh(1, 66.5)
        await weigh(2, 69.3, status="pending", user=None)
        await weigh(2, 73.3, status="guest", user=None)
        await weigh(2, 60.1, user="Sam")
        await weigh(3, 65.8, fat=None)
        await weigh(3, 65.8, fat=None)
        self.assertEqual(self.sent(), [(66.5, 15.5), (65.8, None)])
        self.assertEqual(self.put.await_args.kwargs["data"], {"weight": "65.8"})
        self.google.weight.list.assert_not_called()
        # One confirmed later goes to Garmin, but Strava keeps the newest.
        await weigh(2, 69.3)
        self.assertEqual(self.sent()[-1], (69.3, 15.5))
        self.assertEqual(self.put.await_count, 2)

    async def test_aria_keeps_weighins_until_garmin_is_back(self):
        weigh = await self.setup_aria()
        self.hass.services.async_call.side_effect = RuntimeError("offline")
        with self.assertLogs(bridge.__name__, level="ERROR"):
            await weigh(1, 66.5)
        self.assertEqual(self.garmin["seen"], {})
        self.hass.services.async_call = AsyncMock()
        await self.setup_aria()
        await self.hass.services.async_register.call_args.args[2](None)
        self.assertEqual(self.sent(), [(66.5, 15.5)])

    async def test_aria_works_without_google_health(self):
        self.hass.config_entries.async_entries.side_effect = lambda domain: []
        weigh = await self.setup_aria()
        await weigh(1, 66.5)
        self.assertEqual(self.sent(), [(66.5, 15.5)])

    async def test_google_source_ignores_aria(self):
        await self.setup_action(dry_run=False)
        self.hass.bus.async_listen.assert_not_called()

    async def test_switching_back_keeps_upload_history(self):
        weigh = await self.setup_aria()
        await weigh(4, 66.5)
        run = await self.setup_action(dry_run=False)
        await run(None)
        await run(None)
        self.assertEqual(len(self.sent()), 4)
        self.assertEqual(len(self.garmin["seen"]), 4)

    async def test_aria_needs_a_person(self):
        flow = SyncOptionsFlow()
        values = settings_form(bridge.stored_options({}))({"source": "aria_reborn"})
        with patch.object(flow, "async_show_form") as form:
            await flow.async_step_init(values)
        self.assertEqual(form.call_args.kwargs["errors"], {"aria_person": "person_required"})
        with patch.object(flow, "async_create_entry") as create:
            await flow.async_step_init({**values, "aria_person": " Alex "})
        self.assertEqual(create.call_args.kwargs["data"]["aria_person"], "Alex")
