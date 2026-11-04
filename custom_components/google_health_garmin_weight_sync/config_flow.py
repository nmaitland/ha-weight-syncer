"""Authorize the optional Strava profile destination."""

import logging

from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.helpers.config_entry_oauth2_flow import AbstractOAuth2FlowHandler

from . import DOMAIN


class StravaConfigFlow(AbstractOAuth2FlowHandler, domain=DOMAIN):
    DOMAIN = DOMAIN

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
        return await self.async_step_user()

    async def async_oauth_create_entry(self, data):
        token = data["token"]
        if "profile:write" not in token.get("scope", "").replace(",", " ").split():
            return self.async_abort(reason="missing_profile_write")
        athlete_id = str(token["athlete"]["id"])
        await self.async_set_unique_id(athlete_id)
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data_updates=data)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=f"Strava athlete {athlete_id}", data=data)
