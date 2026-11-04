# Google Health Weight Sync (Garmin Connect and Strava)

<img src="custom_components/google_health_garmin_weight_sync/brand/icon.png" alt="Scale with a dial" width="64" height="64">

This unofficial Home Assistant integration copies weigh-ins from Google Health to Garmin Connect, preserving the measurement time and including body fat percentage when available. It can pick up Fitbit Aria readings once they reach Google Health. It reads all weight sources in the selected Google account. **Dry-run mode is enabled by default.**

Optionally connect Strava to update the current athlete profile weight from the newest eligible weigh-in. Garmin keeps its dated measurement history. Both destinations share one settings screen and the existing manual sync action.

On November 4, 2026, a Home Assistant installation successfully previewed weigh-ins from two days and uploaded a weigh-in to Garmin Connect in live mode.

## Upgrade from YAML (0.1.x or 0.2.x)

1. Back up Home Assistant. Replace the entire `custom_components/google_health_garmin_weight_sync` folder with version 0.3.0. **Keep your existing YAML block for the first restart** so HA can import your settings.
2. Restart HA. Under **Settings → Devices & services → Google Health Weight Sync**, open **Configure** (gear icon). Verify the start date, overlap, interval, Garmin sensor, and both preview switches match your previous settings. If you already linked Strava, the integration reuses its account entry and tokens. Both upload checkpoints are preserved.
3. Once verified, remove only the `google_health_garmin_weight_sync:` block from `configuration.yaml`. Keep any `logger:` configuration you use for previews. Future edits belong in **Configure**. Options are saved immediately and survive restarts. Leaving the old block in place can re-import it if you later delete the entry.

If upgrading from an earlier differently named prototype, rename the old YAML key to `google_health_garmin_weight_sync` for the migration restart, replace the prototype folder, and update manual actions and logger names. Keep the checkpoint file in place.

## First test in Home Assistant

1. Configure exactly one **Google Health** account and grant **Health metrics and measurements**. Confirm a known weigh-in appears on its weight sensor. For Garmin uploads, install cyberjunky's **Garmin Connect** integration and configure the receiving account. In **Developer tools → Actions**, verify `garmin_connect.add_body_composition` exists. [Google Health setup](https://www.home-assistant.io/integrations/google_health/) · [Garmin Connect integration](https://github.com/cyberjunky/home-assistant-garmin_connect)
2. Copy the component folder into `custom_components` beside your HA configuration file and restart. Choose **Settings → Devices & services → Add integration → Google Health Weight Sync (Garmin Connect and Strava)**. Pick the UTC date of your test weigh-in. Set the overlap (1–90 days) and interval (1–24 hours). Select a Garmin weight sensor if you have multiple Garmin accounts. Leave **Preview all uploads** and **Preview Strava uploads** on.
3. For previews, enable the component logger at `info`. Under **Developer tools → Actions → YAML mode**, perform this action:

```yaml
action: logger.set_level
data:
  custom_components.google_health_garmin_weight_sync: info
```

4. Run `google_health_garmin_weight_sync.sync`. In **Settings → System → Logs → Home Assistant Core → Show raw logs**, search for `DRY RUN Garmin upload`. Verify each proposed weight, timestamp and optional body-fat reading. Dry runs leave the checkpoint untouched.
5. When the preview contains one intended reading missing from Garmin, open **Configure**, turn off **Preview all uploads**, keep **Preview Strava uploads** on and submit. A sync runs about 45 seconds after the settings reload. Confirm exactly one matching entry in Garmin, run the action again, then restart HA. With no intervening weigh-in, both repeats should show zero new Garmin uploads.
6. To pause uploads, enable **Preview all uploads**. To stop polling altogether, disable the entry. HA backups cannot undo cloud uploads. Check Garmin before retrying an uncertain upload, and redact personal measurements before sharing preview logs.

## Connect Strava

1. Register your own Strava API application. For the default Home Assistant OAuth redirect, use **my.home-assistant.io** as the **Authorization Callback Domain**. For a custom redirect URI use its hostname. Strava requires an active subscription for Standard Tier developers. [Strava application settings](https://www.strava.com/settings/api) · [Developer tier requirements](https://communityhub.strava.com/insider-journal-9/an-update-to-our-developer-program-13428)
2. Add the app's client ID and secret under **Settings → Devices & services → ⋮ → Application credentials**, selecting this integration. On the existing Weight Sync entry choose **⋮ → Reconfigure → Connect or reconnect Strava**. Authorize the receiving athlete and grant `profile:write`. HA stores and refreshes the tokens.
3. With **Preview Strava uploads** on, run the sync action and look for `DRY RUN Strava profile weight` in the raw Core log. When ready, turn off both preview switches under **Configure**. Check the Strava profile after the next sync. To pause only Strava, turn **Preview Strava uploads** back on. To unlink it, choose **Reconfigure → Disconnect Strava**.

Strava receives only the weight in kilograms. The integration saves the successful source timestamp on the Strava account entry. Older backfill cannot roll back a weight this integration already sent, and a failed Strava update is retried on the next scan with the newest eligible reading. Disconnecting Strava clears its checkpoint. [Strava athlete API](https://developers.strava.com/docs/reference/#api-Athletes-updateLoggedInAthlete)

## How backfill works

The first scan starts at `start_date`. Subsequent scans start at the later of that date and the last uploaded timestamp minus `overlap_days`. The bridge pages through weight and body-fat history, accepts weights between 30 and 250 kg, and pairs the closest body-fat reading within five minutes if it is between 1% and 70%. A missing match sends weight alone.

After each successful action the bridge saves the source ID and checkpoint in HA's `.storage/aria_garmin_sync.json`. Keep this file in your backups. Existing Garmin history is never compared. A crash or ambiguous network response between upload and save can produce a duplicate. Dry runs do not advance the checkpoint. Moving `start_date` backwards after a live test only reaches as far back as the overlap from that checkpoint (configurable from 1 to 90 days). Readings arriving outside the scan window can be missed.

The bridge uses the Google Health integration's internal client for historical data. Repeat the dry-run check after dependency upgrades. Keep live sync disabled for accounts with mixed sources or people unless all their eligible measurements belong in the same Garmin account.

## Install from HACS once published

In **HACS → ⋮ → Custom repositories**, add `https://github.com/nmaitland/homeassistant-health-syncer`, choose **Integration**, then download **Google Health Weight Sync (Garmin Connect and Strava)**. Follow the configuration and dry-run steps above. [HACS custom repository instructions](https://www.hacs.xyz/docs/faq/custom_repositories/)

## Maintainer checklist for the first release

1. Complete the repeat-run, restart, and catch-up checks above. Record the HA Core and Garmin Connect integration versions alongside the verified outcomes.
2. Publish this folder at `nmaitland/homeassistant-health-syncer` as a public GitHub repository with Issues enabled. Set a description and topics such as `home-assistant`, `hacs`, and `garmin-connect`. Keep the root layout, including `hacs.json`, `LICENSE`, and the single component under `custom_components`. [HACS repository requirements](https://www.hacs.xyz/docs/publish/start/)
3. Confirm **Validate HACS repository** passes in GitHub Actions. Download the default branch through HACS and repeat the dry run to verify the packaged install. Then publish a GitHub Release tagged to match the component manifest. Share the custom repository URL. Default-store inclusion is a separate, optional submission. [HACS integration publishing](https://www.hacs.xyz/docs/publish/integration/)
