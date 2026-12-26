# Weight Syncer

<img src="custom_components/weight_syncer/brand/icon.png" alt="Scale with a dial" width="64" height="64">

A Home Assistant integration that copies your weigh-ins to **Garmin Connect**
and, if you like, your weight to **Strava**. Body fat and the time of each
weigh-in are kept.

It can read weigh-ins from:

- **Google Health:** every weight in one Google account, whichever scale or app
  it came from. Checked every few hours.
- **Aria Reborn:** a 1st generation Fitbit Aria that uploads straight to Home
  Assistant. Sent as soon as you step off the scale.

## Requirements

- The [Garmin Connect](https://github.com/cyberjunky/home-assistant-garmin_connect)
  integration, set up with your account
- One of:
  - The [Google Health](https://www.home-assistant.io/integrations/google_health/)
    integration with one account, and **Health metrics and measurements** allowed
  - [This fork of Aria Reborn](https://github.com/nmaitland/hass-aria-reborn)
    0.4.0 or later, with a user profile for you

## Installation

1. Go to **Settings → Marketplace** and choose **Add from link**. (On Home
   Assistant before 2026.11, add a custom repository in HACS instead.)
2. Enter `https://github.com/nmaitland/ha-weight-syncer` and choose
   **Integration** if asked for the type.
3. Install **Weight Syncer** and restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration → Weight Syncer**.

To install it by hand, copy `custom_components/weight_syncer` into your
`config/custom_components/` folder and restart.

## Setup

Nothing is sent until you turn off the preview settings.

1. Choose where to read weigh-ins from. For Aria Reborn, enter the name of your
   user profile there.
2. Turn on logging in **Developer tools → Actions**:

   ```yaml
   action: logger.set_level
   data:
     custom_components.weight_syncer: info
   ```

3. Run the **Sync weigh-ins** action and look for `DRY RUN Garmin upload` in the
   Home Assistant Core log. With Aria Reborn, weigh yourself first.
4. If the weights look right, go to **Configure** and turn off **Preview all
   uploads**.

Uploads can't be undone from Home Assistant.

### Strava

Strava only keeps your current weight, so it gets the newest weigh-in.

1. Create an application in your
   [Strava settings](https://www.strava.com/settings/api), with
   `my.home-assistant.io` as the **Authorization Callback Domain**.
2. In **Settings → Devices & services → ⋮ → Application credentials**, add its
   client ID and secret for **Weight Syncer**.
3. On the Weight Syncer entry, choose **⋮ → Reconfigure → Connect or reconnect
   Strava**.
4. Run a sync, look for `DRY RUN Strava profile weight` in the log, then turn
   off **Preview Strava uploads**.

## How it works

- Each weigh-in is sent once. What was sent is recorded in
  `.storage/weight_syncer`; Garmin itself isn't checked.
- Failed uploads are tried again at the next sync.
- Weights outside 30–250 kg are ignored.
- **Google Health:** a weight more than 3 kg from your recent median is held
  back, in case it was someone else. Three in a row that agree are accepted as a
  real change.
- **Aria Reborn:** only weigh-ins it accepted as yours are sent. One you assign
  to yourself later is sent then, with its original time.

## Coming from Google Health Weight Sync

This is the same integration under a new name.

1. Remove any `google_health_garmin_weight_sync:` block from
   `configuration.yaml`.
2. Install Weight Syncer and add the integration. It copies your settings,
   upload record and Strava connection, and disables the old entry.
3. Once syncing works, delete the old entry and
   `custom_components/google_health_garmin_weight_sync`.

## Limitations

- One person per Home Assistant.
- If the connection drops during an upload, Garmin may get it twice.

## Development

```bash
docker run --rm --entrypoint python -v "$PWD:/repo:ro" -w /repo \
  ghcr.io/home-assistant/home-assistant:2026.10.4 -B -m unittest discover -s tests
```

## Credits

Not affiliated with Garmin, Google, Fitbit or Strava. [MIT license](LICENSE).
