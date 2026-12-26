"""Configure weight sync and optionally link a Strava account."""

import logging

import voluptuous as vol

from homeassistant.config_entries import SOURCE_REAUTH, OptionsFlowWithReload
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.config_entry_oauth2_flow import AbstractOAuth2FlowHandler
from homeassistant.util import dt as dt_util

from . import CONF_ARIA_PERSON, CONF_SOURCE, DOMAIN, SOURCE_ARIA, SOURCE_GOOGLE, stored_options
from .legacy import async_legacy_entry, async_take_over


def form_errors(values):
    if values[CONF_SOURCE] == SOURCE_ARIA and not values.get(CONF_ARIA_PERSON, "").strip():
        return {CONF_ARIA_PERSON: "person_required"}
    return {}


def settings_form(values):
    entity = vol.Optional("entity_id", description={"suggested_value": values.get("entity_id")})
    person = vol.Optional(CONF_ARIA_PERSON, description={"suggested_value": values.get(CONF_ARIA_PERSON)})
    return vol.Schema({
        vol.Required(CONF_SOURCE, default=values.get(CONF_SOURCE, SOURCE_GOOGLE)): selector.SelectSelector(
            selector.SelectSelectorConfig(options=[SOURCE_GOOGLE, SOURCE_ARIA], translation_key=CONF_SOURCE)
        ),
        person: selector.TextSelector(),
        vol.Required("start_date", default=values["start_date"]): selector.DateSelector(),
        vol.Required("overlap_days", default=values["overlap_days"]): selector.NumberSelector(
            selector.NumberSelectorConfig(min=1, max=90, step=1, mode=selector.NumberSelectorMode.BOX)
        ),
        vol.Required("interval_hours", default=values["interval_hours"]): selector.NumberSelector(
            selector.NumberSelectorConfig(min=1, max=24, step=1, mode=selector.NumberSelectorMode.BOX)
        ),
        vol.Required("dry_run", default=values["dry_run"]): selector.BooleanSelector(),
        vol.Required("strava_dry_run", default=values["strava_dry_run"]): selector.BooleanSelector(),
        entity: selector.EntitySelector(selector.EntitySelectorConfig(
            filter={"domain": "sensor", "integration": "garmin_connect", "device_class": "weight"}
        )),
    })


class SyncOptionsFlow(OptionsFlowWithReload):
    async def async_step_init(self, user_input=None):
        errors = {}
        if user_input is not None:
            if not (errors := form_errors(user_input)):
                return self.async_create_entry(title="", data=stored_options(user_input))
        values = user_input or self.config_entry.options
        return self.async_show_form(step_id="init", data_schema=settings_form(values), errors=errors)


class WeightSyncerConfigFlow(AbstractOAuth2FlowHandler, domain=DOMAIN):
    DOMAIN = DOMAIN

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return SyncOptionsFlow()

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if async_legacy_entry(self.hass):
            return await self.async_step_migrate()
        errors = {}
        if user_input is not None:
            if not (errors := form_errors(user_input)):
                return self.async_create_entry(title="Weight Syncer", data={}, options=stored_options(user_input))
        defaults = user_input or stored_options({"start_date": dt_util.utcnow().date().isoformat()})
        return self.async_show_form(step_id="user", data_schema=settings_form(defaults), errors=errors)

    async def async_step_migrate(self, user_input=None):
        """Continue with the settings and Strava link of the previous name."""
        if user_input is None:
            return self.async_show_form(step_id="migrate")
        if (old := async_legacy_entry(self.hass)) is None:
            return await self.async_step_user()
        await self.async_set_unique_id(old.unique_id)
        await async_take_over(self.hass, old)
        return self.async_create_entry(title="Weight Syncer", data=dict(old.data), options=stored_options(dict(old.options)))

    async def async_step_reconfigure(self, user_input=None):
        steps = ["connect_strava"]
        if "token" in self._get_reconfigure_entry().data:
            steps.append("disconnect_strava")
        return self.async_show_menu(step_id="reconfigure", menu_options=steps)

    async def async_step_connect_strava(self, user_input=None):
        result = await self.async_step_pick_implementation()
        if result.get("reason") == "missing_credentials":
            # HA's generic credential dialog restarts setup as a new entry.
            return self.async_show_form(
                step_id="connect_strava",
                data_schema=vol.Schema({}),
                errors={"base": "credentials_not_found"} if user_input is not None else {},
            )
        return result

    async def async_step_disconnect_strava(self, user_input=None):
        if user_input is None:
            return self.async_show_form(step_id="disconnect_strava")
        return self.async_update_reload_and_abort(self._get_reconfigure_entry(), unique_id=None, data={})

    @property
    def logger(self):
        return logging.getLogger(__name__)

    @property
    def extra_authorize_data(self):
        return {"scope": "profile:write", "approval_prompt": "force"}

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        if user_input is None:
            return self.async_show_form(step_id="reauth_confirm")
        return await self.async_step_connect_strava()

    async def async_oauth_create_entry(self, data):
        token = data["token"]
        if "profile:write" not in token.get("scope", "").replace(",", " ").split():
            return self.async_abort(reason="missing_profile_write")
        athlete_id = str(token["athlete"]["id"])
        entry = self._get_reauth_entry() if self.source == SOURCE_REAUTH else self._get_reconfigure_entry()
        if entry.unique_id and entry.unique_id != athlete_id:
            return self.async_abort(reason="wrong_account")
        return self.async_update_reload_and_abort(entry, unique_id=athlete_id, data_updates=data)
