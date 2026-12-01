# Ilumi Bluetooth Bulbs for Home Assistant

Local control of the Ilumi Bluetooth bulbs (Kickstarter "Ilumi", the vendor and its app are gone) in Home Assistant. No cloud, no account, no MQTT, no extra hardware. The bulbs are reached through Home Assistant's own Bluetooth, which includes ESPHome Bluetooth proxies.

## Features

- RGBW colour and brightness, on/off, assumed state
- Works with Adaptive Lighting and scenes
- Bulbs are set up from Home Assistant itself: reset a bulb, pick it from the list, done
- One Bluetooth connection at a time, picks the best adapter or proxy by itself
- A bulb that loses power becomes unavailable and comes back as "on, bright white"
- Effects: the 17 effects of the original app (aurora, ocean, fireworks, ...) and a candle mode, chosen in the light's *Effect* menu. The bulb stores and plays them itself

## Requirements

- Home Assistant with working Bluetooth (adapter or ESPHome Bluetooth proxy)
- Home Assistant 2026.3 or newer for the integration icon (the rest works with older versions, but it is only tested on a recent one)

## Install

With [HACS](https://hacs.xyz): *HACS → three dots → Custom repositories* → add `https://github.com/fryhight/ilumi-ha` as type *Integration*, download it, restart Home Assistant.

Manually: copy `custom_components/ilumi` into `/config/custom_components/` and restart.

## Set up

1. *Settings → Devices & services → Add integration → Ilumi Bluetooth Bulbs*. A network key is suggested, keep it. All bulbs share this one key. There is only one Ilumi entry, all bulbs are added under it.

## Add a bulb

1. Reset the bulb: switch it off and on **five times** in a row. It runs red, green, blue, white. It now has network key 0.
2. On the Ilumi entry click **Add bulb**.
3. Pick the bulb from the list. The closest bulb has the strongest signal. Every reset bulb lights up in its own colour and the list shows it, pick the colour of the bulb you want.
4. Give it a name and leave "Set up the bulb now" ticked. The bulb lights up white when it worked. The shape (A19 or BR30) is not asked: the bulb reports it itself.

A bulb that is set up starts bright white without the red-green-blue-white startup animation. A bulb that was never set up (key 0) plays the animation at every power-up.

Untick "Set up the bulb now" only for a bulb that already has the key of the entry. The name can be changed later on the bulb's own menu. The shape the bulb reports sets the model in the device and a fitting icon for the light; bulbs that are already set up are checked once when they are first reachable.

If you upgrade from 0.2 or 0.3: those versions made one entry per bulb. Delete those entries, add Ilumi once as described above, reset your bulbs (five times off and on) and add them again.

## Effects

Open a light and pick an effect. The integration sends the colour list to the bulb once, the bulb then plays it on its own and keeps playing it until you choose a colour, another effect or switch it off. The brightness slider dims the effect. *Candle* flickers in the colour you chose.

Several bulbs with the same effect do not run in step, each starts when its list arrives. The effect colour lists are taken from [ilumi-sdk](https://github.com/GimpyHand/ilumi-sdk) (MIT licence), which took them from the original app.

## Notes and limits

- The state is assumed. The bulb is not read back.
- Several bulbs in one scene are sent one after the other, about one to two seconds per bulb.
- A very short power cut may go unnoticed. Home Assistant then still shows the old state until the next command.
- Setting up writes a network key into the bulb. The protocol is taken from the reverse-engineered [ilumi-sdk](https://github.com/GimpyHand/ilumi-sdk), which warns that wrong setup commands can lock a bulb for good. This integration sends exactly the command that SDK sends.
- Not affiliated with Ilumi. The logo belongs to its owners.

## Bulbs out of reach (mesh)

The bulbs form a Bluetooth mesh. A bulb that no Bluetooth proxy hears is reached through another bulb that is heard and has it as neighbour. Home Assistant finds the relay by itself, tries the direct way first and shows the light as available while a relay hears it. Answers that are long (the alarm list) do not come back this way. A relay has to be switched on, and a stable spot with a good signal (about -85 dBm or better) matters more than anything else.

## Settings

**Parallel connections** (Ilumi entry, *Configure*): how many bulbs may be connected at the same time, 1 to 3. 1 is the default. 2 or 3 make scenes with many bulbs faster, but use more connection slots of your Bluetooth adapter or proxy.

## Entities per bulb

- Light.
- Switch **Always circadian**: the bulb starts its own day rhythm after a power cut and when the light is turned on again. Off: it starts with the last colour you set. Both are stored in the bulb itself, so it starts without Home Assistant and without a white flash.
- Switch **Day rhythm**: four stages through the day, timed by the sun (Morning from dawn, Day 30 minutes after sunrise, Evening from sunset, Night 3 hours after sunset), stored in the bulb as alarms with a 15 minute fade. They keep running without Home Assistant and after a power cut. Home Assistant moves them only when the sun has moved more than 10 minutes. Colours, brightness, times and the fade can be changed under Configure. It replaces "Always circadian" (they exclude each other). Turn it on per bulb; turning it off removes the stage alarms. The sensor **Day stage** shows the stage that runs now.
- Button **Start circadian**: starts the day rhythm now (the clock is checked first). A colour you set ends it.
- Buttons **Set clock** and **Read status**.

For a bulb that should use its own circadian mode, take it out of Adaptive Lighting. Adaptive Lighting keeps sending colours and every colour ends the mode.

## Services

- `ilumi.sync_time`: set the clock inside the bulb.
- `ilumi.set_circadian`: switch the bulb's own circadian mode on or off.
- `ilumi.upload_day_profile`: store your own colour profile for the day in the bulb. Put times in quotes in YAML (`"07:00"`).
- `ilumi.set_alarm`: daily alarm inside the bulb (time in your local time, weekdays, slot 0 to 7, action circadian / colour / off). Works without Home Assistant.
- Sensor `Alarms` per bulb shows them in one line. The light has the attribute `alarms` (what the bulb holds).
- `ilumi.clear_alarms`: delete one alarm (slot) or all.
- `ilumi.read_status`: read model, firmware, colour, clock, hardware type and alarm memory and show them as a notification.
- `ilumi.send_command`: for experiments. Sends one command and returns the answers. See `docs/BULB_FINDINGS.md`.

What the bulb stores, and how the commands look, is written down in `docs/BULB_FINDINGS.md`.
