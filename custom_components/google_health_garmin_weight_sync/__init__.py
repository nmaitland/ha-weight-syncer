"""Sync Google Health or Aria Reborn weigh-ins to Garmin Connect and optionally Strava."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import logging
from statistics import median

import voluptuous as vol

from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.const import CONF_ENTITY_ID
from homeassistant.core import Event, HomeAssistant, ServiceCall, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.config_entry_oauth2_flow import OAuth2Session
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .strava import async_sync_strava_weight

DOMAIN = "google_health_garmin_weight_sync"
_LOGGER = logging.getLogger(__name__)

CONF_START_DATE = "start_date"
CONF_OVERLAP_DAYS = "overlap_days"
CONF_INTERVAL_HOURS = "interval_hours"
CONF_DRY_RUN = "dry_run"
CONF_SOURCE = "source"
CONF_ARIA_PERSON = "aria_person"

SOURCE_GOOGLE = "google_health"
SOURCE_ARIA = "aria_reborn"
ARIA_EVENT = "aria_reborn_measurement"

MAX_DEVIATION_KG = 3.0
BASELINE_SIZE = 7
MIN_BASELINE = 3
CONFIRMING_DAYS = 3

SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_START_DATE, default="2026-11-01"): cv.date,
        vol.Optional(CONF_OVERLAP_DAYS, default=14): vol.All(vol.Coerce(int), vol.Range(min=1, max=90)),
        vol.Optional(CONF_INTERVAL_HOURS, default=3): vol.All(vol.Coerce(int), vol.Range(min=1, max=24)),
        vol.Optional(CONF_DRY_RUN, default=True): cv.boolean,
        vol.Optional("strava_dry_run", default=True): cv.boolean,
        vol.Optional(CONF_ENTITY_ID): cv.entity_id,
        vol.Optional(CONF_SOURCE, default=SOURCE_GOOGLE): vol.In([SOURCE_GOOGLE, SOURCE_ARIA]),
        vol.Optional(CONF_ARIA_PERSON): vol.All(cv.string, str.strip),
    }
)
CONFIG_SCHEMA = vol.Schema({DOMAIN: SCHEMA}, extra=vol.ALLOW_EXTRA)


def _parse_time(value: str | datetime) -> datetime:
    # google-health-api 1.x (HA 2026.12) returns datetimes; 0.x returned strings.
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError(f"Source measurement has no timezone: {value}")
    return dt.astimezone(UTC)


def split_outliers(rows: list[tuple]) -> tuple[list[tuple], list[tuple]]:
    """Separate time-ordered (instant, key, kg) rows into accepted and held.

    A reading is held when it is too far from the median of recent accepted ones,
    for example because someone else used the scale. Consecutive held readings that
    agree with each other on several days are a real change, so they are released.
    """
    accepted: list[tuple] = []
    held: list[tuple] = []
    pending: list[tuple] = []
    baseline: list[float] = []
    for row in rows:
        kg = row[2]
        if len(baseline) < MIN_BASELINE or abs(kg - median(baseline)) <= MAX_DEVIATION_KG:
            accepted.append(row)
            baseline = [*baseline, kg][-BASELINE_SIZE:]
            held.extend(pending)
            pending = []
            continue
        pending.append(row)
        recent = pending[-CONFIRMING_DAYS:]
        weights = [item[2] for item in recent]
        if (
            len({item[0].date() for item in recent}) == CONFIRMING_DAYS
            and max(weights) - min(weights) <= MAX_DEVIATION_KG
        ):
            held.extend(pending[:-CONFIRMING_DAYS])
            accepted.extend(recent)
            baseline = weights
            pending = []
    return accepted, held + pending


def stored_options(values: dict) -> dict:
    """Validate options and keep the date JSON-serializable."""
    options = SCHEMA(values)
    return {**options, CONF_START_DATE: options[CONF_START_DATE].isoformat()}


@dataclass
class SyncRuntime:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    active: bool = True
    strava: OAuth2Session | None = None


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Let an in-flight upload persist its checkpoint before reloading."""
    entry.runtime_data.active = False
    async with entry.runtime_data.lock:
        pass
    return True


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Import legacy YAML once, retaining any existing Strava entry."""
    if DOMAIN in config:
        options = stored_options(config[DOMAIN])
        entries = hass.config_entries.async_entries(DOMAIN)
        if not entries:
            hass.async_create_task(hass.config_entries.flow.async_init(
                DOMAIN, context={"source": SOURCE_IMPORT}, data=options,
            ))
        elif not entries[0].options:
            hass.config_entries.async_update_entry(entries[0], options=options)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Run one scheduler for the saved settings and optional Strava account."""
    if not entry.options:
        hass.config_entries.async_update_entry(entry, options=stored_options({}))
    options = SCHEMA(dict(entry.options))
    runtime = entry.runtime_data = SyncRuntime()

    # Keep the prototype storage key so previous uploads are still recognized.
    store = Store(hass, 1, "aria_garmin_sync.json")
    persisted = await store.async_load() or {}
    start = datetime.combine(options[CONF_START_DATE], datetime.min.time(), UTC)
    seen: dict[str, str] = persisted.get("seen", {})
    checkpoint_raw = persisted.get("last_uploaded")
    checkpoint = _parse_time(checkpoint_raw) if checkpoint_raw else start
    use_aria = options[CONF_SOURCE] == SOURCE_ARIA
    # Aria Reborn announces each weigh-in once, so keep them until uploaded.
    aria: dict[str, dict] = persisted.get("aria", {})

    async def save() -> None:
        await store.async_save({"last_uploaded": checkpoint.isoformat(), "seen": seen, "aria": aria})

    reported: set[str] = set()

    async def read_google(body) -> list[tuple] | None:
        """Return (instant, key, kg, fat) rows from Google Health."""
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
        rows, held = split_outliers(rows)
        for instant, key, kg in held:
            if key not in seen and key not in reported:
                reported.add(key)
                _LOGGER.warning(
                    "Holding back %.2f kg at %s: more than %.0f kg from recent weigh-ins",
                    kg, instant, MAX_DEVIATION_KG,
                )
        _LOGGER.info("%d weights since %s, %d already tracked by Garmin", len(rows), floor, len(seen))
        paired = []
        for instant, key, kg in rows:
            nearest = min(fat_points, key=lambda x: abs((x[0] - instant).total_seconds()), default=None)
            fat = nearest[1] if nearest and abs((nearest[0] - instant).total_seconds()) <= 300 else None
            paired.append((instant, key, kg, fat))
        return paired

    def read_aria() -> list[tuple]:
        """Return (instant, key, kg, fat) rows that Aria Reborn accepted for this person."""
        rows = [(_parse_time(item["at"]), key, item["kg"], item["fat"]) for key, item in aria.items()]
        return sorted((row for row in rows if row[0] >= start), key=lambda row: (row[0], row[1]))

    async def sync(wait: bool = False) -> None:
        nonlocal checkpoint
        if not runtime.active:
            return
        if runtime.lock.locked() and not wait:
            _LOGGER.info("Weight sync already running; skipping overlapping execution")
            return
        async with runtime.lock:
            body = None
            if not use_aria:
                google_entries = hass.config_entries.async_entries("google_health")
                if len(google_entries) != 1:
                    _LOGGER.error("Expected exactly one Google Health account; found %s", len(google_entries))
                    return
                google_runtime = getattr(google_entries[0], "runtime_data", None)
                body = getattr(google_runtime, "body_coordinator", None)
                if body is None:
                    _LOGGER.error("Google Health body coordinator not ready; grant health measurements scope")
                    return
            garmin_available = hass.services.has_service("garmin_connect", "add_body_composition")
            strava_connected = "token" in entry.data
            if not garmin_available:
                if not options[CONF_DRY_RUN]:
                    _LOGGER.error(
                        "Skipping Garmin uploads. Check that cyberjunky's Garmin Connect integration "
                        "is configured and garmin_connect.add_body_composition appears in Developer tools > Actions"
                    )
                    if not strava_connected:
                        return
                else:
                    _LOGGER.info("Garmin upload action unavailable. Continuing with a Google Health preview")
            if use_aria:
                # Aria Reborn has already checked whose weigh-ins these are.
                rows = read_aria()
                _LOGGER.info("%d weights from Aria Reborn, %d already tracked by Garmin", len(rows), len(seen))
            elif (rows := await read_google(body)) is None:
                return

            uploaded = 0
            for instant, key, kg, fat in rows:
                if key in seen:
                    continue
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
                await save()
                uploaded += 1

            if rows and strava_connected:
                latest_time, _, latest_kg, _ = rows[-1]
                if latest_time >= checkpoint:
                    await async_sync_strava_weight(
                        hass, entry, latest_time, latest_kg,
                        dry_run=options[CONF_DRY_RUN] or options["strava_dry_run"],
                    )

            # Retain IDs for a longer time than the overlap to handle late arrival.
            # No dropping of the checkpoint: outages can still be backfilled.
            expiry = checkpoint - timedelta(days=max(90, options[CONF_OVERLAP_DAYS] * 2))
            old = [key for key, instant in seen.items() if _parse_time(instant) < expiry]
            for key in old:
                del seen[key]
                aria.pop(key, None)
            if old:
                await save()
            _LOGGER.info("Garmin sync finished: %d new uploads%s", uploaded, " (dry run)" if options[CONF_DRY_RUN] else "")

    async def run_service(call: ServiceCall) -> None:
        await sync()

    hass.services.async_register(DOMAIN, "sync", run_service)
    entry.async_on_unload(lambda: hass.services.async_remove(DOMAIN, "sync"))

    async def weighed(event: Event) -> None:
        """Keep a weigh-in Aria Reborn credited to this person, then sync it."""
        try:
            key = f"aria:{event.data['measurement_id']}"
            kg = float(event.data["weight_kg"])
            fat = event.data.get("body_fat_percent")
            item = {"at": _parse_time(event.data["measured_at"]).isoformat(), "kg": kg,
                    "fat": None if fat is None else float(fat)}
        except (KeyError, ValueError, TypeError, AttributeError):
            _LOGGER.warning("Skipping unparseable Aria Reborn weigh-in")
            return
        if key in aria or not 30 <= kg <= 250:
            return
        aria[key] = item
        await save()
        await sync(wait=True)

    @callback
    def is_ours(data: dict) -> bool:
        person = str(data.get("user") or "").casefold()
        return data.get("status") == "accepted" and person == options.get(CONF_ARIA_PERSON, "").casefold() != ""

    if use_aria:
        entry.async_on_unload(hass.bus.async_listen(ARIA_EVENT, weighed, event_filter=is_ours))

    async def periodic(_now: datetime) -> None:
        await sync()

    entry.async_on_unload(async_track_time_interval(hass, periodic, timedelta(hours=options[CONF_INTERVAL_HOURS])))
    entry.async_on_unload(async_call_later(hass, 45, periodic))
    return True
