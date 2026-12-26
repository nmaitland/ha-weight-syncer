"""Sync the current Strava profile weight independently of Garmin history."""

from datetime import datetime
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.config_entry_oauth2_flow import OAuth2Session, async_get_config_entry_implementation

_LOGGER = logging.getLogger(__name__)
ATHLETE_URL = "https://www.strava.com/api/v3/athlete"


async def async_sync_strava_weight(
    hass: HomeAssistant,
    entry: ConfigEntry,
    instant: datetime,
    kg: float,
    *,
    dry_run: bool,
) -> None:
    """Send at most the newest unprocessed weight for this athlete."""
    last_weight_at = entry.data.get("last_weight_at")
    if last_weight_at and instant <= datetime.fromisoformat(last_weight_at):
        _LOGGER.info("Strava already processed this or a newer weigh-in")
        return
    weight = round(kg, 3)
    if dry_run:
        _LOGGER.info("DRY RUN Strava profile weight: %.3f kg from %s", weight, instant)
        return

    try:
        if entry.runtime_data.strava is None:
            implementation = await async_get_config_entry_implementation(hass, entry)
            entry.runtime_data.strava = OAuth2Session(hass, entry, implementation)
        async with await entry.runtime_data.strava.async_request(
            "PUT", ATHLETE_URL, data={"weight": str(weight)}, timeout=30, allow_redirects=False,
        ) as response:
            if response.status != 200:
                _LOGGER.error("Strava profile update failed (HTTP %s)", response.status)
                if response.status in (401, 403):
                    entry.async_start_reauth(hass)
                return
    except Exception:
        _LOGGER.exception("Could not update the Strava profile. Will retry on the next sync")
        return

    # Use the current entry data so a rotated OAuth token is retained.
    hass.config_entries.async_update_entry(entry, data={**entry.data, "last_weight_at": instant.isoformat()})
    _LOGGER.info("Updated Strava profile weight from the weigh-in at %s", instant)
