"""Take over from this integration's previous name."""

from homeassistant.components.application_credentials import DATA_COMPONENT, async_import_client_credential
from homeassistant.config_entries import ConfigEntry, ConfigEntryDisabler
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from . import DOMAIN, STORAGE_KEY

LEGACY_DOMAIN = "google_health_garmin_weight_sync"
LEGACY_STORAGE_KEY = "aria_garmin_sync.json"


@callback
def async_legacy_entry(hass: HomeAssistant) -> ConfigEntry | None:
    return next(iter(hass.config_entries.async_entries(LEGACY_DOMAIN)), None)


async def async_take_over(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Stop the old entry, then copy its upload record and Strava credentials.

    The old entry is disabled first so that the two never upload side by side.
    Nothing of it is deleted.
    """
    await hass.config_entries.async_set_disabled_by(entry.entry_id, ConfigEntryDisabler.USER)

    store = Store(hass, 1, STORAGE_KEY)
    if await store.async_load() is None and (record := await Store(hass, 1, LEGACY_STORAGE_KEY).async_load()):
        await store.async_save(record)

    # The token names the credential it belongs to, so keep that name.
    name = entry.data.get("auth_implementation")
    if credential := hass.data[DATA_COMPONENT].async_client_credentials(LEGACY_DOMAIN).get(name):
        await async_import_client_credential(hass, DOMAIN, credential, name)
