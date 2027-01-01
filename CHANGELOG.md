# Changelog

## 0.11.1

**Fixed**
- `ilumi.send_command` allows command 42 again, only to switch off a bulb whose built-in circadian mode is still running: command `42`, payload `00`. Do not send it without a payload, a bulb appears to take that as "switch on".

## 0.11.0

**Removed**
- Everything around the circadian mode built into the bulb: the services `set_circadian` and `upload_day_profile`, the alarm action `circadian` (`set_alarm` now takes `colour` or `off`), command 42 in `send_command`, and the old "always circadian" logic. The day rhythm (own colours, stored as alarms) replaces it. A bulb without day rhythm now comes back after a power cut with its last colour.

## 0.10.2

**Fixed**
- Day rhythm: a bulb that gets power now receives the colour of the running stage right away. Before, only the power-up colour for the next time was stored, so a bulb that had no power during a stage change stayed in the old colour.
- "Read status" no longer sends the circadian command without a value. A bulb appears to take it as "switch the circadian mode on".

## 0.10.1

**Changed**
- The scale of the colour setting is turned around and called **colour temperature**: 100 is clear white, lower is warmer, 0 is a new, deeper warm (a dark orange). The default colours of the four stages are unchanged (Day 100, Morning 90, Evening 40, Night 20). Setting names changed from `<stage>_warmth` to `<stage>_temperature`; set them again under Configure if you had changed them.
- New default brightness: Morning 75 %, Day 100 %, Evening 75 %, Night 50 %.

## 0.10.0

**Changed**
- **Warmth instead of four colour numbers:** each stage of the day rhythm has a warmth in the settings (turned around in 0.10.1, see above). An own colour `red, green, blue, white` is still possible and replaces the warmth.
- **Night starts 2 hours after sunset** (was 3).
- **Nothing is read from the bulb any more** for the day rhythm: Home Assistant remembers what it wrote (kept over a restart) and writes the alarms again only when a time moved by more than 10 minutes, a setting changed, or the switch is turned on. Starting a bulb and the nightly check no longer need the bulb to answer. The alarms are no longer read at start-up either. "Read status" still reads them.
- Turning the day rhythm on shows the colour of the running stage first and writes the alarms afterwards (about half a minute).

**Removed**
- The switch **Always circadian**, the button **Start circadian** and the sensor **Alarms** (the day rhythm replaces them). Their entities are removed automatically. The services `set_circadian`, `upload_day_profile`, `set_alarm` and `clear_alarms` stay.

## 0.9.0

**New**
- **Day rhythm (switch per bulb):** the bulb runs four stages through the day by itself, timed by the sun: **Morning** (from dawn, warm neutral white, 70 %), **Day** (30 minutes after sunrise, clear white, 100 %), **Evening** (from sunset, warm white with a little yellow, 80 %) and **Night** (3 hours after sunset, soft warm white, 60 %). The bulb fades from one stage to the next over 15 minutes. The idea comes from the old Ilumi app's "circadian suggestion" (it wrote four daily alarms into the bulb, found in the app's code), but the times follow Home Assistant's sun instead of a wake-up time. The stages are stored in the bulb as alarms (slots 0 to 3, every day), so they keep running without Home Assistant, and the bulb's battery clock keeps the time over a power cut.
- **Settings for the stages** (Settings, Devices & services, Ilumi, Configure): for each stage the minutes after its sun event, the brightness in percent and the colour as `red, green, blue, white`; and the fade time in minutes (0 = no fade). Wrong values fall back to the defaults.
- **Sensor "Day stage"** (per bulb): shows the stage that runs now (morning, day, evening, night), or `off`.
- Home Assistant reads the alarms first and only rewrites them when one is missing or the sun has moved it by more than 10 minutes (less flash wear). A full check runs every night at 03:10; that also corrects the hour after a clock change. Without sun data the fixed times 07:15, 08:15, 17:30 and 20:30 are used.
- The power-up colour of the bulb is set to the stage that runs now, at every stage change and when the bulb comes back after a power cut, so a bulb that gets power starts in the right colour instead of an old one. While the day rhythm is on, the integration does not teach the bulb the last colour any more. A bulb cannot work out the stage from its clock at power-up, so with Home Assistant stopped it starts in the colour of the last stage that was written.
- Turning the day rhythm on also switches off the bulb's own circadian curve, so the two do not fight.
- The day rhythm and "Always circadian" exclude each other. Turning one on turns the other off (the stage alarms are removed from the bulb).
- New file `rhythm.py` (calculations only) and `tests/test_rhythm.py`.

**Found out on real bulbs (see docs/BULB_FINDINGS.md)**
- An alarm can set a colour with a white part (the action is a normal set-colour command); it fired on time and survived a power cut at the wall switch.
- The power-up colour is a separate stored action. An alarm does not change it, which is why a bulb came back in an old colour after the wall switch.

**Changed**
- Setup wizard: if no bulb is heard, it no longer lists every Bluetooth device. It offers to search again, to show all devices or to enter the address.

**New**
- **Setup wizard shows who hears a bulb:** every bulb in the list now says which Bluetooth adapters or proxies hear it and how strongly, e.g. `heard by Everything Presence Lite 02 -62 dBm, hci0 -80 dBm`. A proxy is shown with the name it has in Home Assistant (the device name), not the long host name.

**Changed**
- **The shape is no longer asked.** Adding a bulb does not ask for A19 or BR30 any more, and the bulb's menu does not offer it. The shape is read from the bulb (hardware type 2 = A19, 3 = BR30). A bulb that does not answer starts as A19 and is corrected when it is first reachable, like every bulb that is already set up.

**Fixed**
- **Reload after adding a bulb hung.** Unloading waited for a bulb that was still trying to connect, so the entry stayed in "unloading" for minutes and no entities showed. It now waits 5 seconds at most.
- **Setup wizard hung while looking for bulbs:** a bulb that is not set up yet has no network key, but a failed connection still started the mesh search (a round of questions to every set-up bulb, behind a lock), so the list of found bulbs could take minutes. Bulbs that are not set up are now only tried directly, and the wizard shows its list after 20 seconds at the latest (bulbs that did not light up are listed by name only).
- **Slow Home Assistant start:** the start-up work of the bulbs (reading the bulb's shape and alarms, clock sync, mesh search, circadian after power up) ran as normal tasks, which Home Assistant waits for while it starts ("Setup timed out for bootstrap"). They now run as background tasks and no longer hold the start back.
- **Thread error in the log:** the timer that refreshes the circadian colour was started through a plain lambda, so Home Assistant ran it in a worker thread and `async_write_ha_state` raised "calls async_write_ha_state from a thread other than the event loop" (which may crash Home Assistant or corrupt data). The timer callback is now marked as an event-loop callback.

## 0.8.0

**New**
- **Fade (transition):** the light supports `transition` now. A `light.turn_on` or `light.turn_off` with a transition time makes the bulb fade by itself (the bulb's command 37, tried on a real bulb). Colour, brightness and off all fade.

- **Alarms inside the bulb:** `ilumi.set_alarm` sets a daily alarm (time, weekdays, slot 0 to 7) that the bulb runs by itself, without Home Assistant: start circadian, set a colour or switch off. `ilumi.clear_alarms` deletes one or all. You give the time in your local time; the integration turns it into UTC for the bulb (the bulb has no time zone). After the clock change in spring and autumn the alarm must be set again, or it is an hour off.
- **Sensor "Alarms"** (per bulb): shows the alarms in one line on the dashboard, e.g. `15:36 daily; 06:30 mon,tue`, or `none`.
- **The light shows its alarms:** the attribute `alarms` of the light lists the alarms the bulb holds (slot, local time, weekdays, action number). They are read when Home Assistant starts, when the bulb comes back after a power cut, after `set_alarm` / `clear_alarms` and with the button "Read status".
- **Clock is set more exactly:** the time is taken when the packet is sent, not before the connection is made. Before, the bulb was set 3 to 5 seconds behind.

- **`ilumi.send_via_proxy` (experiment):** one bulb passes a colour on to another bulb through the Bluetooth mesh (command 28, layout from the ilumi-sdk); with `command` and `payload` it passes on any allowed command, e.g. a read. Meant to find out whether a bulb out of reach of the Bluetooth proxy can be controlled through a bulb that is in reach.

- **Mesh fallback:** a bulb that no Bluetooth proxy hears is reached through another bulb that is heard and has it as mesh neighbour (commands 31 and 28). Direct is always tried first; the relay is chosen by the integration itself (strongest neighbour signal, no setting), so a bulb that is switched off is simply not used. Commands and short reads (colour, clock, circadian state, device info) work this way, and the light shows as available while a relay hears it. Long answers (the alarm list) are not passed on, so alarms of such a bulb stay unknown. The neighbour tables are asked at most every 5 minutes.

- **Shape (A19 or BR30) from the bulb:** the bulb reports its hardware type (command 70): 2 is an A19, 3 is a BR30. When a bulb is added, the integration reads it and uses it instead of the shape you picked (the pick is only the fallback for a bulb that does not answer or reports an unknown number). Bulbs that are already set up are checked once when they are first reachable, and the setup is corrected if it differs (the entry reloads once).

- **Clock sync when a bulb is reachable:** the integration sets the clock of a bulb once after Home Assistant starts, whenever the bulb comes back after being off (a bulb that is switched off at night is not asked at night), and again after 24 hours while it stays reachable. Also through the mesh. The bulbs' clocks drift a few seconds a day.

**Findings**
- Hardware type (command 70): 2 on three A19 bulbs, 3 on a BR30 bulb. The earlier note "the same number for both" was wrong: the bulb that was thought to be a BR30 is an A19.
- Mesh forwarding (command 28) works between real bulbs: a colour sent through one bulb arrived at another one in the bathroom and one upstairs (-80 dBm). The target answers through the relay (command 28 with the target's address, then the answer as command number plus payload; the same answer follows as chunks 66 and 67 and the answers come twice).
- Mesh neighbours (command 31): an answer holds 8 bytes per neighbour (address little endian, hops, RSSI as a signed byte). A bulb saw its neighbour at 1 hop and -95 dBm, which is very weak.
- Alarms (command 9): index, action index, hour, minute, weekdays mask (Sunday = 1 ... Saturday = 64). Hour and minute are **BCD** (14:17 is `14 17`) in UTC. The plain number format never fired (tested twice); BCD fired on the minute. The alarm runs a stored action (the same format as the start action), here action 20 + slot.
- Reading an alarm (command 75 with the slot): an empty slot answers `deadbeef` (command 75); a used slot answers with command 66 (16 bytes) plus command 67. In command 66: byte 4 of the data is the kind (2 = daily), byte 5 the action number, bytes 8 and 9 minute and hour as BCD in UTC, byte 13 the weekday mask.
- The bulb's clock is accurate: a few seconds off over hours. What looked like drift was mostly the delay of setting the clock.
- Fade (command 37): time (2 bytes, milliseconds), unit (0 = ms, 1 = s), r g b w, brightness, 0, delay (seconds).
- Brightness alone (command 61, one byte) works on a real bulb: the colour stays, the brightness changes with a short fade. The light keeps using the colour command for brightness.
- Node id (command 22) and group ids (command 25) are readable. A bulb answered node 4 and group 1.
- Ping (command 84) gets no answer. Random colour (48) does nothing. Random colour sequence (38) switches the bulb off, so `ilumi.send_command` does not allow 38 and 48. Not built.
- `ilumi.send_command` also allows ping (84) and the mesh routing query (31).

## 0.7.0

The bulb's own functions are used now: its battery-backed clock, its circadian
mode and a start action it runs at power-up. Everything below was tried on
real bulbs (model 65, firmware 399), except where it says otherwise.

**New**
- **The bulb starts by itself after a power cut, without Home Assistant and without a white flash.** The integration stores a *start action* in the bulb (an action plus the "default action", commands 50 and 56 of the protocol). With **Always circadian** on, the action starts the bulb's circadian mode. With it off, the action sets the last colour you chose. It is written a few seconds after the last change and only when it changed, so sliders do not flood the bulb.
- **Switch "Always circadian"** (per bulb, on by default): the bulb returns to its circadian mode after a power cut and when the light is turned off and on again. A colour you set stays until then. Off: the bulb starts with the last colour you set.
- **Button "Start circadian":** starts the bulb's own day rhythm now. The clock is read first and only set when it is more than 2 minutes off or unreadable.
- **A colour, brightness or effect ends the circadian mode.** The bulb keeps the colour you set (tested).
- **While the circadian mode runs, the light shows the colour of the time of day** (an estimate from the standard profile, because the bulb does not report its real colour in that mode). It is refreshed every 5 minutes.
- **Last colour on power-up** (for bulbs with "Always circadian" off): Home Assistant also sends the colour when it sees the bulb come back, as a fallback.
- **Buttons "Set clock"** (setting) and **"Read status"** (diagnostic: model number, firmware, colour, clock, hardware type and alarm memory as a notification, it only reads).
- **Services:** `ilumi.sync_time`, `ilumi.set_circadian`, `ilumi.read_status`, `ilumi.upload_day_profile` (own colour profile for the day) and `ilumi.send_command` (experiments: sends one command and returns the answers; dangerous commands such as erasing user data or the bootloader are not allowed).

**Findings** (details in `docs/BULB_FINDINGS.md`)
- The clock is a Unix time in UTC and is kept by a battery over a power cut.
- The circadian mode is stored in the bulb and survives a power cut. Its on/off state cannot be read.
- An action must hold a *complete* command with a 6-byte header. Without the header the bulb stays dark at power-up.
- Both bulb shapes (A19 and BR30) report hardware type 2 and model number 65, so the shape cannot be told from the bulb.
- Alarms did not fire with either time format that was tried. Not built.

**Known limits**
- A very short power cut is not noticed by Home Assistant (it shows the old state until the next command). The bulb itself starts correctly.
- Remove a bulb from Adaptive Lighting if it should use its own circadian mode. Adaptive Lighting keeps sending colours, and every colour ends the mode.
- The old "Circadian mode" switch is gone. Remove its leftover entity once.

## 0.6.1

**Fixed**
- The light is no longer reported with an assumed state. Home Assistant then shows one normal switch instead of two lightning buttons (on and off), and the icon takes the colour of the bulb while it is on.

## 0.6.0

**New**
- **Add bulb:** every reset bulb in the list lights up in its own colour (red, green, blue, yellow, cyan, magenta, violet) and the list shows that colour in front of the address, for example `Red (E1:71:DA:73:0A:E1, -60 dBm)`. Pick the colour of the bulb you want. The other bulbs turn white again. If you close the dialog without picking, the bulbs turn white by themselves. A bulb without a colour was not reset or could not be reached.
- **Parallel connections:** new setting on the Ilumi entry (*Configure*), 1 to 3. With 2 or 3, several bulbs are connected at the same time, so scenes with many bulbs switch faster. The default is 1, as before. A Bluetooth proxy has a limited number of connection slots (3 for an ESPHome proxy), so with 3 other Bluetooth devices may find no free slot.

## 0.4.6

**Changed**
- **Add bulb:** the raw advertisement data is no longer shown in the list. It turned out that a bulb sends changing message types, so the bulb shape cannot be read from it. The shape stays a choice (A19 or BR30) when adding a bulb.

## 0.4.5

**Changed**
- All texts are English now. The German translation and the German labels in the bulb list are gone, Home Assistant shows the English texts in every language.

## 0.4.4

**Changed**
- **Add bulb:** a bulb recognised by its advertised service but without a heard name is listed as "Ilumi bulb" (not "no name"), and the name field is pre-filled with "Ilumi".
- The list shows the raw advertisement data of a device as hex (manufacturer data, service data, TX power). This is meant to find out whether A19 and BR30 bulbs send different bytes, so that the shape could be read automatically later.

## 0.4.3

**Changed**
- **Add bulb** also recognises a bulb by the Ilumi service in its advertisement, not only by its name, because Home Assistant often does not hear the name.
- Devices without a name now show what they send besides the address (manufacturer id and service ids, e.g. `[mfr 0059; uuid f000f0c0]`). This helps to tell the bulbs apart from other devices.

## 0.4.2

**Fixed**
- **Add bulb** did not list bulbs whose Bluetooth name Home Assistant had not heard (it then shows the address in place of the name). The dialog now asks for five seconds of active scanning before it builds the list, because names are only sent in the scan response. If no bulb with a name is found, the list shows the devices without a name, not every device nearby. "Show all Bluetooth devices" is still there.

## 0.4.1

**Changed**
- When **Add bulb** does not recognise a bulb by its Bluetooth name, it now lists all Bluetooth devices that Home Assistant hears (strongest signal first, unnamed ones marked) instead of showing an empty address field. There is also a "Show all Bluetooth devices" entry in the normal list. That shows at once whether Home Assistant hears a bulb and under which name.

## 0.4.0

One entry for all bulbs. Contains everything from 0.3.0 too, which was never released on its own.

**Changed (action needed when upgrading from 0.2.x)**
- There is now **one** Ilumi entry that holds the network key. Every bulb is a sub-entry of it and shows up as its own device, added with **Add bulb**. Before, every bulb was a separate entry.
- Delete the old per-bulb entries before updating, reset your bulbs (switch off and on five times) and add them again under the new entry.

**New**
- Bulb shape: pick **A19** or **BR30** per bulb. It sets the model of the device, and the BR30 gets a spot-bulb icon. Name and shape can be edited later on the bulb.
- **Effects:** the 17 effects of the original app (Aurora, Ocean, Fireworks, Galaxy, Forest, Volcanic, ...) and a **Candle** mode, chosen in the light's *Effect* menu. The colour list is uploaded to the bulb once and the bulb plays it by itself until you choose a colour, another effect or switch it off. The brightness slider dims the effect. (0.3.0)

## 0.2.1

**Fixed**
- A bulb that comes back after a power cut could stay "unavailable". Home Assistant only reports changed Bluetooth advertisements, so the integration now also asks every 15 seconds whether the bulb is heard.

## 0.2.0

**New**
- Bulbs are set up from Home Assistant itself: reset a bulb (five times off and on), pick it from the list, done. The integration writes the shared network key into the bulb. A set up bulb starts bright white without the red-green-blue-white startup animation.
- A bulb that loses power becomes "unavailable" and comes back as "on, bright white", so Adaptive Lighting can set the right colour. Home Assistant needs up to about five minutes to notice a bulb that is gone.
- Bulb pick list with signal strength, German and English texts.
- The Ilumi app icon is shown as the integration icon (Home Assistant 2026.3 or newer).

**Fixed**
- The short white flash when switching a bulb on from Home Assistant is gone. Colour and brightness alone now switch the bulb on, off is brightness 0.
- Colour brightness and white brightness sliders dim as expected.

## 0.1.0

First version: on/off, RGBW colour, brightness, several bulbs through Home Assistant's Bluetooth or an ESPHome Bluetooth proxy.
