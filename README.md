<img src="custom_components/dahua_vto_talk/brand/icon.png" width="96" align="right" alt="">

# Dahua VTO Talk – two-way audio with a Dahua door station in Home Assistant

**English** · [Polski](README.pl.md)

This integration adds the missing half of a door station to Home Assistant:
**your voice at the gate**. You keep getting the picture and the sound from the
gate through the camera you already have (for example the Dahua integration by
rroller). This integration talks to the door station on its own, without go2rtc,
without a SIP server and without Asterisk.

On top of that you get a ready card, a "Someone is at the gate" popup for wall
tablets, quick replies spoken at the gate, a courier autopilot, phone
notifications with reply buttons, a ring history with pictures (plus a
**Picture** button to save a photo of who is at the gate) and a doorbell on
your speakers.

It was built on a **Dahua VTO2202F-P** (firmware 4.511), but it should work with
any VTO that has an ONVIF audio backchannel (VTO2202F-P-S2/S3, VTO2211G,
VTO2311R…).

![What it looks like: the "Someone is at the gate" popup, the door card, ring history, phone notification and settings in Home Assistant's dark theme](docs/images/en/collage.png)

## Supported door stations

Based on user reports. Your model is missing or behaves differently?
[Report it](https://github.com/RystV121/dahua-vto-talk/issues/new?template=model.yml)
– every report goes into the table.

| Model | Firmware | Status | Notes |
|---|---|---|---|
| VTO2202F-P | 4.511 | ✅ Works | The model the integration was built on |
| VTO2111D-P-S2 | 4.511 | ✅ Works | Picture through `camera_card` with WebRTC Camera and `#backchannel=0`. A preview through `camera_entity` (WebRTC in HA) holds the talk channel – you then get error 404. TTS through `play_media` works |
| VTO2202F | 4.500 (2021) | 🟡 With a workaround | The talk channel checks separate ONVIF users – add an ONVIF user with the same login and password on the door station |
| VTO2211G-WP | 4.511 | ✅ Works | Confirmed by a user. Error 503 when other systems (NVR, Synology, UniFi Protect) take all RTSP streams – leave one free |
| VTO2111D-P-S3 | 4.700 | ✅ Works | Since 0.4.7. In the integration's options set "Button that cancels the VTO call" to "Cancel Call" from the Dahua integration – otherwise the door station keeps ringing and you cannot talk. Its talk track lists AAC first; the integration picks G.711 by itself (since 0.4.4) |
| VTO2211G-WP-S2 | 4.800 | 🟡 With a workaround | Separate "ONVIF users" list with another password: enter the web page account in the integration and the ONVIF account in the ONVIF fields (since 0.4.2). The refused HTTP API login is fixed in 0.4.7. Confirmed working by other users (#5); the talk track is PCMA/16000 and the card adapts by itself. Turn off two-way audio in the Dahua integration, or its stream holds the talk channel |
| VTO2202F-P-S2 / S3 | – | ❔ Not tested | Should work (ONVIF backchannel) |
| VTO2311R-WP | 4.810 | ✅ Works | Picture, sound and talking (#2) |
| Other VTOs with ONVIF | – | ❔ Not tested | Become a beta tester and let us know |

✅ works out of the box · 🟡 works after changing a setting · 🧪 being checked · ❔ nobody has reported it yet

**How to check your door station before installing:** open
`rtsp://LOGIN:PASSWORD@IP:554/cam/realmonitor?channel=1&subtype=0&unicast=true&proto=Onvif`
in VLC. If you see the picture, the integration should be able to log in. After
adding the integration press **Test tone** – three seconds of beeping at the
gate means talking works.

## What it solves (why it did not work before)

1. **The codec.** The VTO sends and accepts audio as `L16/16000` (PCM). In that
   format the call connects, but **the speaker at the gate stays silent**. Only
   G.711A 8 kHz works. On top of that the VTO **goes back to PCM on its own**
   after a few minutes.
   → The integration sets G.711A right **before every talk**, checks what the
   door station really offers, and keeps an eye on the codec in the background
   (a watchdog every 30 s).
2. **go2rtc cannot talk in L16.** Even when everything looks fine, the browser
   cannot send L16 and go2rtc does not transcode it.
   → The integration has its **own RTSP connection** to the door station and
   **encodes the audio itself** in the format the VTO wants.
3. **Only one client can hold the talk channel at a time.** If the camera
   preview in HA opens the backchannel, nobody else can talk.
   → The instructions below say what to turn off. The integration shows a clear
   "talk channel busy" error.

How it works:

```
iPad / phone (card)             Home Assistant                       VTO at the gate
microphone → AudioWorklet  ──►  websocket (binary, like Assist) ──►  RTSP DESCRIBE/SETUP/PLAY
48 kHz → 8 kHz PCM16            G.711A encoder, steady pace          trackID=5 (a=sendonly)
                                packets like go2rtc (1024 B)    ──►  speaker
```

## Installation

**With HACS (recommended, one-click updates):**
1. HACS → ⋮ (top right) → **Custom repositories**.
2. Repository: `https://github.com/RystV121/dahua-vto-talk`, type: **Integration** → Add.
3. Find "Dahua VTO Talk" → **Download**.
4. Restart Home Assistant.

**Manually:** copy the `custom_components/dahua_vto_talk` folder to
`/config/custom_components/` (Samba, Studio Code Server, SSH) and restart HA.

**Setup:**

1. **Settings → Devices & services → Add integration → "Dahua VTO Talk".**
   - Address: the door station's IP (e.g. `192.168.1.108`)
   - User and password: the same as for the door station's web page (`admin` …)
   - RTSP port `554`, HTTP port `80`, channel `1`

   The integration checks right away whether the door station offers a talk
   channel. If it does not, it says so.

   **Separate login for talking (ONVIF)**: leave it empty. Fill it in only when
   the door station's web page has a separate "ONVIF users" list with another
   password (e.g. newer firmware 4.800) and the integration shows the ONVIF
   error: put the web page account above and the ONVIF account here.

   **Without the HTTP API (talking only)**: leave it unticked. Tick it only when
   the door station refuses the HTTP API login while talking works. Then set
   the audio codec to G.711A, 8000 Hz on the door station's web page once. The
   integration will not keep it and takes no pictures for the ring history.
2. **In the Dahua integration (rroller)** → the door station device → Configure:
   turn on **"Don't open the two-way audio channel when streaming"**. Then the
   camera preview does not hold the talk channel. (The built-in Labs talk button
   disappears, which is fine – this integration replaces it.)
3. On the door station's camera (Dahua integration) **turn off "Preload
   stream"**: a preview that is always open can hold the door station's channel.

## First test (2 minutes, do this first)

The "Door station – talk" device has a **"Test tone"** button. Press it and
listen at the gate (or leave a phone recording there):

| What you hear at the gate | What it means |
|---|---|
| 3 seconds of beeping | **It works.** Go on to the card. |
| Nothing | Try **"Test tone (20 ms packets)"**, then **"Test tone (HTTP postAudio)"**. Tell us which one worked. |
| Noise / crackling instead of beeping | The door station stayed on L16. Check the "Talk track format" sensor (should be `PCMA/8000`) and press "Set G.711A codec now". |
| "Talk channel is busy" error | Close DMSS and any preview with the backchannel (step 2 and 3 of the setup). |

Useful (diagnostic) sensors:
- **Talk**: idle / connecting / talking / error (attributes: last error, packet count, microphone level),
- **Main stream audio codec**: should be `G.711A/8000`,
- **Talk track format**: should be `PCMA/8000`,
- **Codec reverts**: how many times the door station went back to PCM on its own (the watchdog fixes it).

## Card for the dashboard

<img src="docs/images/en/card.png" width="420" alt="The door card in the dark theme">

Dashboard → Edit → Add card → Manual:

```yaml
type: custom:dahua-vto-talk-card
camera_entity: camera.door_main           # camera from the Dahua integration
open_door_entity: button.door_open_door   # "Open Door" button from the Dahua integration (a script, lock or switch works too)
mode: toggle            # toggle = click start/stop, hold = hold to talk
mute_while_talking: false
```

Check the entity names in your setup (Settings → Devices → door station). The
card loads by itself, you do not need to add it under "Resources".

On the card: the picture from the gate, round buttons **Sound** (off by default
so the door station does not hiss in the background), **Talk**, **Open gate**, a
microphone level bar and a status line (`Talking • PCMA/8000 • packets: …`).
When someone rings, the card shows "Someone is at the gate" and the
**Answer / Decline** buttons (see below). The card follows the language of your
Home Assistant profile (English and Polish).

### Quick replies: "Let the courier in" and other messages at the gate

Under the card's buttons you can have ready messages played on the door
station's speaker through TTS. They work in the "Someone is at the gate" popup
too, so you answer the courier with one tap, without talking.

```yaml
quick_replies: true        # three ready buttons
```

The ready buttons are **Let the courier in** (opens the gate and asks to leave
the parcel at the door – shown only with `open_door_entity`), **Leave at the
door** and **Coming down**. The card picks the TTS engine from HA by itself;
set another one with `tts_engine`.

The language of the messages is set in the integration, not in the card: the
**"Gate message language"** entity (`select`: Polish / English / German /
Spanish) of the door station device. You can put it on a separate, technical
dashboard. It starts with HA's language. The card asks the TTS engine whether it
speaks that language; if not, the gate is not opened and the card says why. A
single card can have its own language: `reply_language: en`.

Your own buttons:

```yaml
tts_engine: tts.google_translate_en_com
quick_replies:
  - name: Let the courier in
    icon: mdi:package-variant
    open_door: true          # open the gate first
    message: The gate is open, please leave the parcel at the door. Thank you!
  - name: Nobody home
    message:                 # text in several languages – the selected one plays
      en: Nobody is home, please leave a notice.
      de: Niemand ist zu Hause, bitte hinterlassen Sie eine Nachricht.
  - name: Chime
    media: media-source://media_source/local/chime.mp3   # any file instead of TTS
```

### Courier autopilot (nobody at home)

<img src="docs/images/en/card-autopilot.png" width="420" alt="The card with the courier autopilot on"> <img src="docs/images/en/settings.png" width="420" alt="Door station settings on a technical dashboard">

The **"Courier autopilot"** switch of the door station device: while it is on,
the integration answers every ring by itself – after 2 seconds it says
"Hello. Please leave the parcel at the door. Thank you!" on the speaker (in the
language of the "Gate message language" entity). It runs in HA, so no card has
to be open. **It never opens the gate** – on purpose, because anybody can ring.
If someone answers in time, the autopilot stays quiet. The `last_answered`
attribute shows when it last answered.

The door card also has a round **Autopilot** button next to "Open gate" (green =
on) – in the popup too. Hide it with `courier_auto: false`.

The switch is meant for automations, e.g. when a parcel tracking integration
(17TRACK, Parcels, …) knows a courier is on the way today, or when nobody is
home:

```yaml
alias: Courier on the way – autopilot at the gate
triggers:
  - trigger: state
    entity_id: sensor.parcels_out_for_delivery   # your parcel tracking entity
    to: ~
conditions:
  - condition: numeric_state
    entity_id: sensor.parcels_out_for_delivery
    above: 0
actions:
  - action: switch.turn_on
    target: { entity_id: switch.door_courier_autopilot }
---
alias: Courier autopilot off in the evening
triggers:
  - trigger: time
    at: "20:00:00"
actions:
  - action: switch.turn_off
    target: { entity_id: switch.door_courier_autopilot }
```

Check the entity names in your setup. The message is read by a TTS engine from
HA (first one that speaks the selected language).

### Phone notification with reply buttons

When someone rings, your phone gets a picture from the gate and the buttons
**Let the courier in**, **Leave at the door**, **Coming down** and **Open gate**.
You reply from the lock screen without opening the app, also away from home.
The message plays on the door station's speaker from Home Assistant, so no
tablet has to be on.

Setup: **Settings → Devices & services → Dahua VTO Talk → Configure**:

* **Phone notification when someone rings**: pick the phones with the Home
  Assistant app (`notify.mobile_app_…`),
* **What opens the gate**: the button, lock, script or switch of your gate.
  Without it the notification only has "Leave at the door" and "Coming down".
  For the opening buttons the iPhone asks for Face ID / the passcode first.

The picture comes from the door station itself (`snapshot.cgi`), so you do not
have to set a camera. When someone answers at home or declines on the tablet,
the notification disappears from the phones. Android shows the first three
buttons (a system limit). The **"Ring notifications on the phone"** switch turns
them off, e.g. at night.

**Tap the notification to answer.** The notification only has quick replies;
to talk, set **"Dashboard opened by tapping the notification"** to the view with
the card, e.g. `lovelace/doorbell`. A tap then opens that view on the phone and
the popup with **Answer** shows up there while it still rings (switch the popup
on once on that phone with the bell chip of the card). Empty = the app opens as
usual.

### Ring history

<img src="docs/images/en/history.png" width="420" alt="Ring history in the card"> <img src="docs/images/en/history-picture.png" width="420" alt="A ring picture enlarged in the history">

Every ring goes into the history: the time, a picture from the door station and
what happened (missed, answered, declined, courier autopilot, reply from the
phone). The door card has a **history** button in the corner of the picture;
tap a thumbnail to enlarge the picture. Hide the button with `history: false`.

The integration keeps the last 50 rings. The pictures are in the media folder
(Media → My media → `dahua_vto_talk`). The **"Last ring"** sensor holds the time
of the last ring, and in its attributes `outcome`, `image` and the `history`
list – for your own cards and automations. No pictures: untick **"Save a picture
from the door station on every ring"** in the options. To clear it: the
`dahua_vto_talk.clear_history` action.

### Picture of who is at the gate

<img src="docs/images/en/photo-button.png" width="420" alt="The Picture button in the call popup">

While it rings and during a call, the card and the popup have a **Picture**
button. One tap saves a picture from the door station's camera, e.g. the face
of a visitor or a courier with the parcel. It goes to that ring in the history
(small thumbnails under the ring; tap to enlarge) and to the media folder. You
can take several pictures during one ring (up to 10). It works even with the
automatic ring pictures switched off. Hide the button with
`snapshot_button: false`.

The same from an automation: the `dahua_vto_talk.snapshot` action. It returns
the picture's address and fires the `dahua_vto_talk_snapshot` event (with
`image`), so you can, for example, send the picture to Telegram.

Keep in mind that the door camera usually sees the street and people who did
not agree to be recorded. Check the rules where you live, keep the pictures
only as long as you need them, and clear them with
`dahua_vto_talk.clear_history`.

### Doorbell on speakers

In the integration's options, **"Doorbell on speakers"**: pick speakers (Sonos,
Google, Alexa, anything HA sees as a `media_player`). When someone rings, they
say "Someone is at the gate." in Home Assistant's language. Put your own text in
**"Message on the speakers"**. Speakers that support it play it as an
announcement (they lower the music and go back to it). The **"Doorbell on
speakers"** switch turns it off, e.g. in the evening when the kids sleep.

### A separate "Door" view + a button on the home screen

Dashboard → Edit → ⋮ → Raw configuration editor, add a view (`panel: true` =
the card across the full width, handy on an iPad):

```yaml
  - title: Door
    path: door
    icon: mdi:doorbell-video
    panel: true
    cards:
      - type: custom:dahua-vto-talk-card
        title: Gate
        camera_card:
          type: custom:webrtc-camera
          url: door_sub
          muted: true
        open_door_entity: button.door_open_door
```

and a tile on the home screen that leads to it:

```yaml
type: button
name: Door
icon: mdi:doorbell-video
tap_action:
  action: navigate
  navigation_path: door      # the view path from above
```

### A lighter, smooth preview (WebRTC + sub stream)

HA's built-in preview can be heavy (main stream, often H.265) and on an iPad it
may show only a still frame. The sub stream (subtype=1, H.264, low resolution)
through go2rtc / WebRTC works better. With the **WebRTC Camera** integration
(AlexxIT) installed, put it inside the card:

```yaml
type: custom:dahua-vto-talk-card
camera_card:
  type: custom:webrtc-camera
  url: rtsp://admin:PASSWORD@192.168.1.108:554/cam/realmonitor?channel=1&subtype=1#backchannel=0
  muted: true
open_door_entity: button.door_open_door
```

Sound in the preview: by default the VTO's sub stream has its audio off or in
PCM 16 kHz, which a browser cannot play through WebRTC. The integration sets the
sub stream's audio **on, G.711A 8 kHz** by itself (the "Sub stream audio: G.711A
too" option, on by default). Turn the sound on with the 🔊 button on the card.

**Preview sound away from home (iPad / Safari):** when WebRTC cannot connect
(e.g. over the internet, from another network), the WebRTC card falls back to
MSE. go2rtc then packs G.711 audio into FLAC, which Safari does not play in MSE:
you get the picture without sound. The fix: in `go2rtc.yaml` (the same folder as
`configuration.yaml`) define a stream that also has AAC audio:

```yaml
streams:
  door_sub:
    - rtsp://admin:PASSWORD@192.168.1.108:554/cam/realmonitor?channel=1&subtype=1#backchannel=0
    - ffmpeg:door_sub#audio=aac
```

and use `url: door_sub` in the card. WebRTC still gets G.711, MSE (Safari) gets
AAC. Restart HA (or the go2rtc add-on) after the change.

**Why the preview starts in MSE and switches to RTC after "Talk":** Safari hides
the iPad's address from WebRTC until the page uses the microphone. The card
works around it by itself: if the app already has microphone permission, it
switches the preview to RTC right after opening, otherwise after tapping 🔊.

`#backchannel=0` matters: go2rtc then does not take the talk channel that the
**Talk** button uses. Instead of the full address you can also give a stream
name from `go2rtc.yaml` (e.g. `url: door_sub`).

### Does my voice reach the gate?

After talking, the card shows `Sent 6.2 s • loudest 35%` and a **▶ Play back what
went to the gate** button: it plays exactly the audio the integration sent to
the door station. You hear yourself clearly = everything is fine on the HA side.
If the level is close to 0%, the iPad's microphone gave silence (the HA app's
microphone permission, or try Safari).

### Sensors for troubleshooting

* **Card report: talking** – after every talk from the card: `OK: 5.2 s, max 30%`
  or where the sound got lost (`the microphone gave only silence`, `the sound did
  not reach Home Assistant`, …). Attributes: what the browser saw (microphone,
  AudioContext, frame count) and what HA got (seconds, level, packets).
* **Card report: preview** – after tapping 🔊: player mode (RTC/MSE), whether
  there is an audio track, whether the video is muted.
* **Sub stream sound (preview)** – what the door station really sends in subtype=1.

All of this is also in the device diagnostics (⋮ → Download diagnostics).

### Option: end the ringing before talking

Settings → Dahua VTO Talk → Configure → **"Button that cancels the VTO call"** →
pick `button.door_cancel_call`. The integration presses it before opening the
talk channel. Note: this also ends the ringing in DMSS on the phones.

## iPad: the HA app or Safari?

The microphone in a browser needs **HTTPS** (e.g. `https://your-ha.example.com`
or Nabu Casa). This also applies to the HA app on the home network: if the app
connects to `http://192.168.x.x:8123`, the card shows a microphone error. Set an
address with a certificate in the app (App settings → Servers → internal/external
URL).

- **Home Assistant app**: try this first. On the first "Talk" iOS should ask for
  the microphone. If the card says "Microphone access denied": iPad → Settings →
  Home Assistant → Microphone → on.
- **Plan B: Safari.** Open HA in Safari → Share → **Add to Home Screen**. Such an
  "app" always gets the microphone (standard WebKit). For a wall iPad turn on
  **Guided Access** as well.
- **Brave on a computer** blocked the sound. Use Chrome for HA or turn Brave's
  shields off for the HA address.

## The "Someone is at the gate" popup (wall iPad and any other screen)

![The "Someone is at the gate" popup over a dashboard](docs/images/en/popup.png)

No extra add-ons (no browser_mod needed). When someone rings, a popup with the
preview appears on **the devices you choose** (e.g. the wall iPad):

* **Answer** – turns on the microphone and the sound from the gate (one tap),
* **Microphone** – mutes / unmutes your microphone during the call,
* **Open gate**,
* **Hang up** – stops talking, mutes the preview and closes the popup,
* **Decline** – closes the popup without answering.

When someone answers on one screen, the popup disappears on the others
("Answered on another screen"). It closes by itself after the time set in the
options (60 s by default).

Setup (once):

1. **Settings → Devices & services → Dahua VTO Talk → Configure → "Doorbell
   entity"**: pick the entity that says someone pressed the button on the door
   station (e.g. the button sensor / event from the Dahua integration). Instead,
   you can also call `dahua_vto_talk.ring` in any automation:

   ```yaml
   alias: Door – popup
   triggers:
     - trigger: state
       entity_id: binary_sensor.door_button_pressed   # your doorbell entity
       to: "on"
   actions:
     - action: dahua_vto_talk.ring
   ```

2. **Pick which devices ring** (none by default – phones and other tablets stay
   quiet): on the wall tablet tap the **bell** in the corner of the card until it
   shows "popup" (the ringtone plays once). Only that tablet shows the popup and
   rings. Do nothing on the other devices.
3. The popup's look (camera, gate button) comes from the card with
   `call_popup: true` – add that line to the card on the tablet's dashboard:

   ```yaml
   type: custom:dahua-vto-talk-card
   call_popup: true          # the popup looks like this card
   camera_card:
     type: custom:webrtc-camera
     url: door_sub
     muted: true
   open_door_entity: button.door_open_door
   ```

4. **Ringtone**: in the "Door station – talk" device pick the **Ringtone**
   (Ding-dong, Bells, Marimba, Drops, Harp, Off) and the **Ringtone volume**.
   After a change the tablet plays it once. It rings in a loop until you answer,
   decline or close the popup. If the tablet does not play after reloading the
   page, touch the screen once – browsers block sound until the first touch (the
   HA app usually does not).

Test without leaving the house: **Developer tools → Actions →
`dahua_vto_talk.ring`**. The **"Call"** sensor (none / ringing / answered) is
handy for your own automations (e.g. wake the screen, pause the music). The
popup appears while the HA app is open on the screen.

## Actions (e.g. for automations)

- `dahua_vto_talk.play_test_tone`: test tone (`seconds`, `frequency`, `transport: rtsp|http`, `packet_bytes`, `zero_timestamp`)
- `dahua_vto_talk.play_media`: play a file / URL / **TTS** on the door station's speaker, e.g. "Please leave the parcel at the gate"
- `dahua_vto_talk.fix_codec`: set G.711A and return what the door station offers
- `dahua_vto_talk.stop`: close the talk channel
- `dahua_vto_talk.ring`: show the "Someone is at the gate" popup on all screens
- `dahua_vto_talk.dismiss`: close the popup / end the ringing
- `dahua_vto_talk.reply`: quick reply at the gate (`reply: courier | leave | coming | open`), like the notification buttons
- `dahua_vto_talk.snapshot`: save a picture from the door station now (kept with the current ring); returns `image`, fires `dahua_vto_talk_snapshot`
- `dahua_vto_talk.clear_history`: clear the ring history and its pictures

## Options (Configure)

| Option | Default | What for |
|---|---|---|
| Doorbell entity | – | Shows the "Someone is at the gate" popup, records the ring in the history. |
| Phone notification when someone rings | – | Phones with the HA app: picture and reply buttons. |
| Dashboard opened by tapping the notification | – | E.g. `lovelace/doorbell`: a tap opens the card with the popup, so you can answer. |
| What opens the gate | – | For "Let the courier in" and "Open gate" in the notification. |
| Doorbell on speakers | – | Speakers that say "Someone is at the gate". |
| Save a picture on every ring | yes | Pictures for the history (last 50). |
| Set G.711A before every talk | yes | The most important fix. |
| Restore the original codec after talking | no | If DMSS crackles on G.711A: G.711A only while HA talks. Disables the watchdog. |
| Codec watchdog interval (s) | 30 | Background watchdog ("Keep G.711A codec" switch). |
| RTP packet size | 1024 | What go2rtc sends to Dahua doorbells. Smaller = lower delay (try 320). |
| RTP timestamp always 0 | yes | Like go2rtc. |
| L16 little-endian | no | Only if the door station keeps staying on L16. |
| Also SETUP the door microphone track | no | In case some firmware does not accept the talk track alone. |

## How it was tested

- **A fake VTO2202F** that copies the real one's behaviour: the exact same SDP,
  RTSP digest valid on one connection only, `Content-Base` ending in
  `proto=Onvif/`, starting in PCM 16 kHz, going back to PCM by itself, one
  talker at a time, and a speaker that only plays G.711 8 kHz.
- **Real go2rtc 1.9.15** against the fake: it negotiates exactly like with a real
  Dahua and is silent with L16 too, so the fake is faithful. go2rtc's packets
  (1024 B, timestamp 0, marker) are identical to this integration's, with the
  same RTSP request sequence.
- **Automated tests** in a real Home Assistant (config flow, options, watchdog,
  test tone, websocket, busy channel, wrong password, disconnects, codec restore,
  diagnostics, notifications, history, speakers).
- **A full test in real Chrome**: Home Assistant with its frontend, the card on a
  dashboard, a fake microphone playing 600 Hz and a real click on "Talk". The
  fake door station "heard" 600 Hz in PCMA, and after "Stop" the channel was
  free. The screenshots above come from that setup.
- **Real door stations** of users from the HA community – see the table above.

## Diagnostics to send

Settings → Devices → "Door station – talk" → ⋮ → **Download diagnostics**. The
file has the door station's current audio settings and the full RTSP answer
(without the password).

## Updates

HACS shows "Update available" when a new release is out. Click Update, restart
HA and reload the app/browser (the card updates together with the integration).
Changes: [CHANGELOG.md](CHANGELOG.md).

## Tests (for developers)

Preview with sound in a real browser (go2rtc + WebRTC Camera + HA + Chrome,
analysing the sound of the `<video>` after clicking 🔊):
`tests/e2e/preview_audio_e2e.py` (how to run it is in the file's header).

```
pip install pytest-homeassistant-custom-component pytest-timeout
pytest tests                                   # integration tests, including the fake VTO
GO2RTC_BIN=/path/to/go2rtc pytest tests        # + comparison with real go2rtc
npm i jsdom && node tests/js/card.test.js      # card: resampler, buttons, camera
node tests/js/quick_replies.test.js            # quick replies (TTS, gate)
node tests/js/history.test.js                  # ring history in the card
node tests/js/photo.test.js                    # Picture button, pictures in the history
```

## Authors

Made by [RystV121](https://github.com/RystV121) together with Claude (Anthropic):
the idea, tests on a real door station and contact with users on RystV121's
side, code and documentation written together. Thanks to everyone who tests
their door stations and reports the results.
