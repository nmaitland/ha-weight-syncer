# Weight Syncer

<img src="custom_components/weight_syncer/brand/icon.png" alt="Scale with a dial" width="64" height="64">

An unofficial Home Assistant integration that copies your weigh-ins to **Garmin Connect** and, if you like, to your **Strava** profile. It keeps the time of each weigh-in and includes body fat when available.

It reads weigh-ins from one of two sources:

| Source | What it reads | When it syncs |
| --- | --- | --- |
| **Google Health** | Every weight in one Google account, whichever scale or app it came from | At a set interval |
| **Aria Reborn** | A first-generation Fitbit Aria that uploads straight to Home Assistant, without the cloud | As soon as you step off the scale |

**Everything starts in preview mode.** Nothing is sent until you turn that off.

## Requirements

- For Garmin: cyberjunky's [Garmin Connect](https://github.com/cyberjunky/home-assistant-garmin_connect) integration, set up with the account that should receive the weigh-ins. **Developer tools → Actions** must list `garmin_connect.add_body_composition`.
- For Google Health: exactly one account in the [Google Health](https://www.home-assistant.io/integrations/google_health/) integration, with **Health metrics and measurements** granted.
- For Aria Reborn: [this fork of Aria Reborn](https://github.com/nmaitland/hass-aria-reborn), 0.4.0 or later, with a user profile for you.
- For Strava: your own Strava API application (see [Connect Strava](#connect-strava)).

You only need the source you use.

## Install

**With HACS or the Marketplace:** add `https://github.com/nmaitland/ha-weight-syncer` as a custom repository of the type **Integration**, then download **Weight Syncer**.

**By hand:** copy `custom_components/weight_syncer` into the `custom_components` folder beside your `configuration.yaml`.

Then restart Home Assistant and choose **Settings → Devices & services → Add integration → Weight Syncer**.

## Settings

Change these at any time under **Configure**.

| Setting | Meaning |
| --- | --- |
| Read weigh-ins from | Google Health or Aria Reborn |
| Your name in Aria Reborn | The name of your user profile there. Only weigh-ins it accepted as yours are sent |
| First weigh-in date (UTC) | Older weigh-ins are ignored |
| Days to recheck | How far back to look for late arrivals in Google Health, 1–90 |
| Hours between syncs | 1–24 |
| Preview all uploads | Log what would be sent, and send nothing |
| Preview Strava uploads | The same, for Strava only |
| Garmin weight sensor | Picks the receiving account if you have several |

## Try it out

1. Leave both preview switches on. Turn on logging in **Developer tools → Actions → YAML mode**:

   ```yaml
   action: logger.set_level
   data:
     custom_components.weight_syncer: info
   ```

2. Run the action `weight_syncer.sync`. In **Settings → System → Logs → Home Assistant Core → Show raw logs**, look for `DRY RUN Garmin upload` and check each weight and time. With Aria Reborn, weigh yourself first: it only sees weigh-ins from after it was set up.
3. Turn off **Preview all uploads**. A sync runs about 45 seconds later. Check that Garmin has the weigh-in once, then run the action again: it should report 0 new uploads.

To pause, turn **Preview all uploads** back on. Uploads can't be undone from Home Assistant. Remove personal measurements before you share logs.

## Connect Strava

Strava only stores your current weight, so it gets the newest weigh-in and no history.

1. Create an application in the [Strava settings](https://www.strava.com/settings/api). For Home Assistant's default redirect, set **Authorization Callback Domain** to `my.home-assistant.io`. Strava may require a subscription for this.
2. Add its client ID and secret under **Settings → Devices & services → ⋮ → Application credentials**, choosing **Weight Syncer**.
3. On the Weight Syncer entry, choose **⋮ → Reconfigure → Connect or reconnect Strava** and allow it to update your profile.
4. Run a sync, look for `DRY RUN Strava profile weight` in the log, then turn off **Preview Strava uploads**.

To unlink it, choose **Reconfigure → Disconnect Strava**.

## How it works

**Google Health.** Each sync reads weights from the first weigh-in date, or from the last upload minus the days to recheck, whichever is later. Body fat is added if it was measured within five minutes of the weight. A weigh-in more than 3 kg from the median of the last seven is held back with a warning, so that someone else on the scale isn't uploaded. Three in a row on different days that agree with each other count as a real change and are sent.

**Aria Reborn.** It has already worked out whose weigh-in it is, so the 3 kg check is skipped. Guest, uncertain and dismissed weigh-ins are never sent. One you confirm later is sent then, with its original time.

**Both.** Weights outside 30–250 kg are ignored. Failed uploads are retried at the next sync. What was sent is recorded in `.storage/weight_syncer`, so keep that file in your backups: Garmin itself isn't checked for duplicates. If the connection drops in the middle of an upload, a duplicate is possible.

You can switch sources without losing the upload record. They don't overlap as long as your scale uploads to only one of them.

## Coming from Google Health Weight Sync

This is the same integration under a new name. To move:

1. Remove any `google_health_garmin_weight_sync:` block from `configuration.yaml`. Settings are no longer read from there.
2. Install Weight Syncer beside the old folder and restart.
3. Add the **Weight Syncer** integration. It offers to copy the settings, upload record and Strava connection, and disables the old entry.
4. Once syncing works, delete the old entry and the folder `custom_components/google_health_garmin_weight_sync`. Update automations that used the old `sync` action.

## Tests

```sh
docker run --rm --entrypoint python -v "$PWD:/repo:ro" -w /repo \
  ghcr.io/home-assistant/home-assistant:2026.10.4 -B -m unittest discover -s tests
```

## License

[MIT](LICENSE). Not affiliated with Garmin, Google, Fitbit or Strava.
