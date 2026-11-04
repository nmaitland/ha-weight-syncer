"""Sync Google Health weigh-ins to Garmin Connect and optionally Strava."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import logging

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ENTITY_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.config_entry_oauth2_flow import (
    OAuth2Session,
    async_get_config_entry_implementation,
)
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .strava import async_sync_strava_weight

DOMAIN = "google_health_garmin_weight_sync"
_LOGGER = logging.getLogger(__name__)

CONF_START_DATE = "start_date"
CONF_OVERLAP_DAYS = "overlap_days"
CONF_INTERVAL_HOURS = "interval_hours"
CONF_DRY_RUN = "dry_run"

SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_START_DATE, default="2026-11-01"): cv.date,
        vol.Optional(CONF_OVERLAP_DAYS, default=14): vol.All(vol.Coerce(int), vol.Range(min=1, max=90)),
        vol.Optional(CONF_INTERVAL_HOURS, default=3): vol.All(vol.Coerce(int), vol.Range(min=1, max=24)),
        vol.Optional(CONF_DRY_RUN, default=True): cv.boolean,
        vol.Optional("strava_dry_run", default=True): cv.boolean,
        vol.Optional(CONF_ENTITY_ID): cv.entity_id,
    }
)
CONFIG_SCHEMA = vol.Schema({DOMAIN: SCHEMA}, extra=vol.ALLOW_EXTRA)


def _parse_time(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError(f"Source measurement has no timezone: {value}")
    return dt.astimezone(UTC)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Attach the optional Strava account to the YAML-configured sync."""
    implementation = await async_get_config_entry_implementation(hass, entry)
    entry.runtime_data = OAuth2Session(hass, entry, implementation)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """The sync only uses currently loaded entries."""
    return True


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    options = config.get(DOMAIN)
    if options is None:
        return True

    # Keep the prototype storage key so previous uploads are still recognized.
    store = Store(hass, 1, "aria_garmin_sync.json")
    persisted = await store.async_load() or {}
    lock = asyncio.Lock()
    start = datetime.combine(options[CONF_START_DATE], datetime.min.time(), UTC)
    seen: dict[str, str] = persisted.get("seen", {})
    checkpoint_raw = persisted.get("last_uploaded")
    checkpoint = _parse_time(checkpoint_raw) if checkpoint_raw else start

    async def sync() -> None:
        nonlocal checkpoint, seen
        if lock.locked():
            _LOGGER.info("Weight sync already running; skipping overlapping execution")
            return
        async with lock:
            google_entries = hass.config_entries.async_entries("google_health")
            if len(google_entries) != 1:
                _LOGGER.error("Expected exactly one Google Health account; found %s", len(google_entries))
                return
            runtime = getattr(google_entries[0], "runtime_data", None)
            body = getattr(runtime, "body_coordinator", None)
            if body is None:
                _LOGGER.error("Google Health body coordinator not ready; grant health measurements scope")
                return
            garmin_available = hass.services.has_service("garmin_connect", "add_body_composition")
            strava_entries = hass.config_entries.async_loaded_entries(DOMAIN)
            if not garmin_available:
                if not options[CONF_DRY_RUN]:
                    _LOGGER.error(
                        "Skipping Garmin uploads. Check that cyberjunky's Garmin Connect integration "
                        "is configured and garmin_connect.add_body_composition appears in Developer tools > Actions"
                    )
                    if not strava_entries:
                        return
                else:
                    _LOGGER.info("Garmin upload action unavailable. Continuing with a Google Health preview")
            api = body.api
            floor = max(start, checkpoint - timedelta(days=options[CONF_OVERLAP_DAYS]))
            now = dt_util.utcnow()
            # Fetch every page: a single latest-value sensor misses older measurements.
            weights = []
            fats = []
            try:
                for subapi, destination in ((api.weight, weights), (api.body_fat, fats)):
                    result = await subapi.list(start_time=floor, end_time=now, page_size=500)
                    async for page in result:
                        destination.extend(page.data_points)
            except Exception:
                _LOGGER.exception("Unable to download Google Health measurements")
                return

            fat_points = []
            for point in fats:
                try:
                    fat_points.append((_parse_time(point.data.start_time), float(point.data.percentage)))
                except (ValueError, TypeError, AttributeError):
                    _LOGGER.warning("Skipping unparseable body-fat data point")

            rows = []
            for point in weights:
                try:
                    instant = _parse_time(point.data.start_time)
                    kg = float(point.data.weight_grams) / 1000.0
                    if not (30 <= kg <= 250):
                        _LOGGER.warning("Skipping implausible weight %.2f kg at %s", kg, instant)
                        continue
                    # Stable Google resource ID; fall back to time+weight only if absent.
                    key = str(point.name or f"{instant.isoformat()}:{kg:.3f}")
                    rows.append((instant, key, kg))
                except (ValueError, TypeError, AttributeError):
                    _LOGGER.warning("Skipping unparseable weight data point")
            rows.sort(key=lambda row: (row[0], row[1]))
            _LOGGER.info("%d weights since %s, %d already tracked by Garmin", len(rows), floor, len(seen))

            uploaded = 0
            for instant, key, kg in rows:
                if key in seen:
                    continue
                nearest = min(fat_points, key=lambda x: abs((x[0] - instant).total_seconds()), default=None)
                fat = nearest[1] if nearest and abs((nearest[0] - instant).total_seconds()) <= 300 else None
                data = {"weight": round(kg, 3), "timestamp": instant.isoformat()}
                if fat is not None and 1 <= fat <= 70:
                    data["percent_fat"] = round(fat, 2)
                if options.get(CONF_ENTITY_ID):
                    data[CONF_ENTITY_ID] = options[CONF_ENTITY_ID]
                if options[CONF_DRY_RUN]:
                    _LOGGER.info("DRY RUN Garmin upload: %s", data)
                    continue
                if not garmin_available:
                    break
                try:
                    await hass.services.async_call("garmin_connect", "add_body_composition", data, blocking=True)
                except Exception:
                    _LOGGER.exception("Garmin upload failed for %s; stopping to preserve backlog", instant)
                    break
                # Record immediately after each successful call, so subsequent runs resume.
                seen[key] = instant.isoformat()
                checkpoint = max(checkpoint, instant)
                await store.async_save({"last_uploaded": checkpoint.isoformat(), "seen": seen})
                uploaded += 1

            if rows and strava_entries:
                latest_time, _, latest_kg = rows[-1]
                if latest_time >= checkpoint:
                    await async_sync_strava_weight(
                        hass, strava_entries[0], latest_time, latest_kg,
                        dry_run=options[CONF_DRY_RUN] or options["strava_dry_run"],
                    )

            # Retain IDs for a longer time than the overlap to handle late arrival.
            # No dropping of the checkpoint: outages can still be backfilled.
            expiry = checkpoint - timedelta(days=max(90, options[CONF_OVERLAP_DAYS] * 2))
            old = [key for key, instant in seen.items() if _parse_time(instant) < expiry]
            for key in old:
                del seen[key]
            if old:
                await store.async_save({"last_uploaded": checkpoint.isoformat(), "seen": seen})
            _LOGGER.info("Garmin sync finished: %d new uploads%s", uploaded, " (dry run)" if options[CONF_DRY_RUN] else "")

    async def run_service(call: ServiceCall) -> None:
        await sync()

    hass.services.async_register(DOMAIN, "sync", run_service)

    async def periodic(_now: datetime) -> None:
        await sync()

    async_track_time_interval(hass, periodic, timedelta(hours=options[CONF_INTERVAL_HOURS]))
    # Run once after startup; Google Health setup should have completed by then.
    async def run_later() -> None:
        await asyncio.sleep(45)
        await sync()

    hass.async_create_background_task(run_later(), "Google Health Weight Sync startup")
    return True
