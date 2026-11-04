# Google Health Weight Sync (Garmin Connect and Strava)

<img src="custom_components/google_health_garmin_weight_sync/brand/icon.png" alt="Scale with a dial" width="64" height="64">

This unofficial Home Assistant integration copies weigh-ins from Google Health to Garmin Connect, preserving the measurement time and including body fat percentage when available. It can pick up Fitbit Aria readings once they reach Google Health. It reads all weight sources in the selected Google account. **Dry-run mode is enabled by default.**

Optionally connect Strava to update the current athlete profile weight from the newest eligible weigh-in. Garmin keeps its dated measurement history. Both destinations use the same YAML key and manual sync action as earlier releases.

On November 4, 2026, a Home Assistant installation successfully previewed weigh-ins from two days and uploaded a weigh-in to Garmin Connect in live mode.

## First test in Home Assistant

If you installed an earlier prototype (`aria_garmin_sync`, `google_health_garmin_sync`, or `google_health_body_metrics_sync`), replace its component folder with `google_health_garmin_weight_sync`. Rename the YAML key, logger, and any automation calls as shown below, then restart in dry-run mode. Leave the existing checkpoint in place so the renamed integration recognizes earlier uploads.

1. Make a Home Assistant backup. Note your HA Core and Garmin Connect integration versions so you can record which combination passed.
2. Configure exactly one **Google Health** entry in **Settings → Devices & services**. Enable the Google Health API and grant **Health metrics and measurements** during authorization. Take a weigh-in from a scale that syncs to Google Health and check that the Google Health Weight sensor reflects it. Record its time and value privately. [Google Health setup](https://www.home-assistant.io/integrations/google_health/)
3. For live uploads, download **Garmin Connect** by **cyberjunky** in HACS, restart HA, and add the Garmin account under **Settings → Devices & services**. In **Developer tools → Actions**, search for `garmin_connect.add_body_composition`. Calling that action directly writes to Garmin. If it is missing, you can still preview Google Health readings with `dry_run: true`. Before the live test, confirm the action is available, identify the receiving Garmin account, and check that the proposed reading is absent from its weight history. [Garmin Connect integration](https://github.com/cyberjunky/home-assistant-garmin_connect)
4. Copy the **google_health_garmin_weight_sync** directory from this repository's `custom_components` into the `custom_components` directory beside your HA `configuration.yaml`. Create the parent directory if needed. On HA OS the resulting manifest path is `/config/custom_components/google_health_garmin_weight_sync/manifest.json`.
5. Add the YAML below to `configuration.yaml`. Replace the example date with the **UTC date of the test weigh-in**. If you already have a `logger:` block, merge the one component logger into its `logs:` mapping. With multiple Garmin accounts, uncomment `entity_id` and supply the actual Garmin weight sensor from step 3.

```yaml
google_health_garmin_weight_sync:
  start_date: "2026-11-04"  # Example. Scanning starts at midnight UTC.
  dry_run: true
  overlap_days: 14
  interval_hours: 3
  # entity_id: sensor.garmin_connect_weight

logger:
  logs:
    custom_components.google_health_garmin_weight_sync: info
```

6. Run **Developer tools → YAML → Check configuration** and restart Home Assistant after it passes. Allow about 45 seconds for the initial run. To repeat it, select **Developer tools → Actions → `google_health_garmin_weight_sync.sync` → Perform action**. This integration is configured in YAML.
7. In **Settings → System → Logs**, open the full Home Assistant Core log and search for `DRY RUN Garmin upload`. Compare **every** proposed row with the source. Check kilograms, timestamp (the log uses UTC), optional `percent_fat`, and destination entity if specified. Expect the same preview on a repeat run, a summary of zero uploads, and no new entry in Garmin. Zero proposed rows does not test the data path. Check the UTC date, Google account, sensor, and earlier error messages if your known reading is missing.
8. **Only enable live sync when the preview contains exactly one intended reading that Garmin does not already have.** If you have multiple readings that day, stay in dry run and use a fresh UTC day with one reading. The bridge has no source-device filter or one-row upload limit. Change only `dry_run` to `false`, check configuration, and restart. The startup run uploads automatically. Open Garmin Connect weight history and verify exactly one entry with the expected weight, local measurement time, and body fat if present.
9. Run `google_health_garmin_weight_sync.sync` again and restart HA once more with no intervening weigh-in. Both runs should report `0 new uploads` and Garmin should still contain one copy. To test scheduled catch-up, stop HA, take a second reading, let it reach Google Health, then start HA and check it arrives in Garmin once. Record the versions and results before sharing.

**Stopping the test.** Set `dry_run: true` and restart to resume previews, or remove the `google_health_garmin_weight_sync:` configuration and restart to stop the bridge. Check Garmin directly before retrying a failed upload. Remove any unwanted test entry in Garmin itself. An HA backup does not undo a cloud upload. The preview log contains personal measurements. Redact values, timestamps, and account identifiers before posting logs.

## Connect Strava

1. Install the updated component folder and restart HA. Keep your existing `google_health_garmin_weight_sync:` YAML block. If Garmin is already live, leave its settings as they are. Strava starts in preview mode.
2. Register your own Strava API application and note its client ID and secret. For the default Home Assistant OAuth redirect, use **my.home-assistant.io** as the **Authorization Callback Domain**. If you use a custom redirect URI, use its hostname. Strava requires an active subscription for Standard Tier developers. [Strava application settings](https://www.strava.com/settings/api) · [Developer tier requirements](https://communityhub.strava.com/insider-journal-9/an-update-to-our-developer-program-13428)
3. In **Settings → Devices & services → Add integration**, choose **Google Health Weight Sync (Garmin Connect and Strava)**. Enter the Strava app credentials when prompted, sign in as the receiving athlete, and grant permission to update your profile (`profile:write`). Home Assistant stores and refreshes the tokens. If the entry asks for reauthentication, reconnect the same athlete.
4. Run `google_health_garmin_weight_sync.sync` and search the raw Core log for `DRY RUN Strava profile weight` with the component logger at `info`. Check the weight and time, even if Garmin already synced the reading.
5. To go live, add `strava_dry_run: false` inside your existing YAML block. Live Strava updates require **both** `dry_run: false` and `strava_dry_run: false`. Restart HA and check your profile on Strava after the startup sync. Run the action again to verify it skips that weigh-in. To pause only Strava, restore `strava_dry_run: true` and restart HA.

Strava receives only the weight in kilograms. The integration saves the successful source timestamp on the Strava account entry. Older backfill cannot roll back a weight this integration already sent, and a failed Strava update is retried on the next scan with the newest eligible reading. Removing the Strava entry clears its checkpoint and disconnects that destination. [Strava athlete API](https://developers.strava.com/docs/reference/#api-Athletes-updateLoggedInAthlete)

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
