# Teufel TSSDK local protocol

Unofficial notes on the local network API of Teufel devices that use the
"TSSDK" firmware, written for interoperability and tested against a
Teufel STEREO M 2 (firmware 1.5.1). Names marked "other models" are not
registered on the STEREO M 2 and are expected on other devices (e.g. soundbars
with distance/level calibration).

## Discovery

- mDNS: `_teufelstreaming._tcp`, port = WAMP port. TXT: `deviceId`, `modelName`,
  `firmwareVersion`, `macAddress`.
- UDP: send `{"discoveryType": "device", "discoveryVersion": 1}` to port 8000
  (broadcast or unicast). Reply:
  `{colorId, colorName, deviceId, deviceName, discoveryType, discoveryVersion,
  firmwareVersion, macAddress, modelId, modelName, productName, wampPort}`.
  Other versions answer `{"error": "discovery request had unsupported version"}`.

## Transport

- WAMP v2, JSON serializer, WebSocket `ws://<host>:<wampPort>` (8001),
  subprotocol `wamp.2.json`, realm `teufel`, no authentication.
- Router roles: broker + dealer. No meta API (`wamp.registration.*` missing).
- The device does not answer WebSocket pings: disable client pings.
- Only exact-match subscriptions deliver events.

## Conventions

- Property `X`: read with call `X.get` (no args, result `[value]`), write with
  call `X.set` and the new value as the single positional argument
  (`[value]`, scalar or JSON object), event on topic `X` with `[value]`.
- Actions are plain calls (`playback.pause`).
- Errors: `wamp.error.no_such_procedure`, `wamp.error.invalid_argument`,
  `de.teufel.error.not_allowed`, `de.teufel.error.not_connected`, other
  `de.teufel.error.*`.

## Properties (get/set/topic)

Verified = read on a STEREO M 2. Example values from that device.

| Name | Type / values | Verified |
|---|---|---|
| device.id | uuid string, read-only | yes |
| device.name | string (set) | yes |
| airplay.name | string | yes |
| audiocontrol.volume | int 0–100 (set); also `audiocontrol.volume.change` (delta) | yes |
| audiocontrol.mute | bool (set) | yes |
| audiocontrol.balance | int (set) | yes |
| audiocontrol.channel_configuration | `MainLeft` / `MainRight` (set) | yes |
| audiocontrol.connection.secondary | `Wired` / `Wireless` (set) | yes |
| audiocontrol.sound_modes.mono | bool (set) | yes |
| audiocontrol.eq.graphic.bands | list of `{id, gain, min, max, step}`; ids treble, mid, bass | yes |
| audiocontrol.eq.graphic.band | get takes band id (`["bass"]`) → gain; set takes `{id, gain}` (topic carries `{id, gain}`) | get yes |
| audiocontrol.eq.position_based.{primary,secondary}.desk | `OnStand` / `OnDesk` (set) | yes |
| audiocontrol.eq.position_based.{primary,secondary}.wall | `FreeStanding` / `Wall` / `Corner` (set) | yes |
| hmi.aux_gain | int (set) | yes |
| hmi.aux_signal_detection_sensitivity | int (set) | yes |
| hmi.brightness.top_elements | int 0–100 (set) | yes |
| hmi.brightness.status_indicator | int 0–100 (set) | yes |
| hmi.locked | bool (set) | yes |
| hmi.proximity_sensing | bool (set) | yes |
| hmi.sound_icons_enabled | bool (set) | yes |
| power.standby.state | `Active` / `Standby` | yes |
| power.standby.timeout | int seconds (set) | yes |
| power.auto_off.timeout | int (set) | yes |
| playback.source | TssdkSource (see below) | yes |
| playback.playback_state | `NoMediaPresent` / `Playing` / `Paused` / `Transitioning` / `Error` | yes |
| playback.metadata | `{title, subtitle, artist, album, playlist, station, duration (s), imageUrl (http on device port 8005 for AirPlay), albumImageUrl, sourceDevice, contextType, audioProperties{channels, samplerate, encodingFormat}}` | yes |
| playback.position | int seconds, event every second while playing; `not_allowed` for line sources | yes |
| playback.allowed_actions | list, e.g. `Pause`/`Resume`, `Next`, `Previous`, `Position` (seek needs its own entry) | yes |
| playback.repeat_mode | `Off` / … | yes |
| playback.shuffle_mode | `Off` / … | yes |
| playback.history | list of `{id, context, metadata, …}`; topics `.added/.removed/.changed` | yes |
| playback.presets | list of TssdkPreset `{id, source, context, metadata, timestamps{created, updated}}`; no `name`, a TuneIn preset has `metadata.station` and `metadata.title`; a preset stored on button 1 has the id `button-0` | yes |
| playback.presets.slots | list (3 on STEREO M 2) of TssdkPreset or null; topic `playback.presets.slots.changed` | yes |
| spotify.active_device | bool | yes |
| spotify.username | string | yes |
| chromecast.version | string | yes |
| chromecast.tos.status | `Unknown` / `TosAccepted` / `TosNotAccepted` | yes |
| chromecast.usage_reports_enabled | bool (set) | yes |
| chromecast.user_setup.is_required | bool | yes |
| connectivity.connected_networks | list of `{bssid, channel, frequencyInMhz, security[], signalInPercent, ssid, type, v4address, v6address}` | yes |
| connectivity.signal_strength | int % | yes |
| connectivity.wifi.state / ethernet.state | `Connected` / `Disabled` / … | yes |
| connectivity.wifi.dhcp / ethernet.dhcp | `{isEnabled}` (set); ethernet `not_connected` when unplugged | yes |
| connectivity.bluetooth.devices | list of `{id, address, connectionState, name}`; states `AudioConnected` / `Connected` / `NotConnected` | yes |
| connectivity.bluetooth.discoverable | bool | yes |
| stereo_pairing.wireless.status | `{state, connected}` | yes |
| reporting.crash_report_mode | `Off` / `Full` / … (set) | yes |
| system.update.state | `Idle` / `CheckingForUpdate` / `Downloading` / `ReadyToInstall` / `AcPowerDisconnected` | yes |
| system.update.progress | int % | yes |
| system.update.last_update_status | e.g. `Success` | yes |
| system.update.channel | e.g. `Beta` | yes |
| system.update.version.installed | string | yes |
| system.update.version.pending | null or `{version, type, description}` | yes |

TssdkSource: `None, Uri, TuneIn, Hdmi, HdmiArc, Bluetooth, Spotify, Chromecast,
AirPlay, MyMusic, Aux, Optical, Tidal`. `playback.source.list` (call) returns the
ones a device supports.

## Actions (calls)

Verified on a STEREO M 2 (AirPlay): `playback.pause`, `playback.resume`,
`playback.next`, `playback.previous` (result `[null]`, state goes through
`Transitioning`; metadata event ~0.2 s later, cover URL may follow ~1 s later),
`power.standby.enter`, `power.standby.leave` (WebSocket stays connected in
standby; `power.standby.state` event fires immediately). `playback.seek` and
`playback.seek_relative` (int seconds) return `not_allowed` when
`allowed_actions` does not offer seeking (AirPlay). Every `X.set` of a property
above accepted the current value (no event is sent when nothing changes).

`playback.source.start.uri` takes one positional object `{uri, startPosition}`;
without `startPosition` it fails with `wamp.error.invalid_argument`. It works
from standby (the device wakes up, `playback.source` becomes `Uri`; an MP3 file
ends in `Paused`). `ux.bluetooth.enable_discoverability` and
`ux.bluetooth.disable_discoverability` toggle `connectivity.bluetooth.discoverable`
(event on change). `system.update.check` returns `[null]`; with no update
available `system.update.state` stays `Idle` and no event is sent.

`playback.source.start.aux` and `playback.source.start.optical` take no
arguments; `playback.source` follows at once, and the front LEDs show the new
input (TuneIn -> Optical also stopped the radio). Both wake the device from
standby. With `hmi.proximity_sensing` on, the LEDs only refresh when a hand
comes near, so they can show the previous input until then.
`playback.source.start.tunein` plays a station with
`{guideId, startPosition}` (no `containerId`); a station that cannot be played
fails with `de.teufel.error.unavailable`, and `playback.source` still becomes
`TuneIn`. `playback.presets.start` with `{id, resume: false}` returns `[null]`
and plays the preset (a TuneIn station, started from Optical).

Not yet verified:

- Playback: `playback.seek` (int), `playback.seek_relative` (int) on a source
  that allows seeking.
- Sources: `containerId` of `playback.source.start.tunein`,
  `.mymusic` `{path, startTrack, startPosition}`; Bluetooth context `{deviceId}`;
  Spotify context `{contextUri, trackUri, shuffleMode, repeatMode, startPosition}`.
- Presets: `resume: true` of `playback.presets.start`, `playback.presets.add`,
  `playback.presets.add_current`, `playback.presets.slots.assign` `{slot, id}`,
  `playback.presets.get_transient` (`not_allowed` when idle), `playback.history.start`.
- Bluetooth: `connectivity.bluetooth.connect`, `.disconnect`, `.devices.remove`,
  `ux.bluetooth.connect`.
- Volume via UI feedback path: `ux.audiocontrol.volume.set`, `ux.audiocontrol.volume.change`.
- Update: `system.update.accept`.
- Chromecast: `chromecast.tos.accept`, `chromecast.user_setup.finalize`.
- Pairing: `stereo_pairing.role.set` `{role, uid}`, `speaker_pairing.*` (other models).
- Other: `hmi.identify_left`, `hmi.identify_right` (not registered on the M 2;
  probably actions), `reporting.generate_user_report` `{email, phone, feedback}`,
  `content.mymusic.browse` (path argument format unknown).

## Other models (not registered on STEREO M 2)

`audiocontrol.{level(s), distance(s), delay, drc, dynamore, upmix,
dolby.virtualization, dts.virtualization, sound_modes.audio_mode}`,
`hmi.brightness.automatic_adjustment`, `speaker_pairing.*` — soundbar/surround features.
