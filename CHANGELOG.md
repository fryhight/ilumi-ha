# Changelog

## 0.7.0

**New**
- **Start circadian is a button now.** The bulb cannot tell whether its circadian mode is running, so the old "Circadian mode" switch could only guess. A button says what it does. You may have to remove the old switch entity from the entity list once.
- **The bulb remembers its power-up behaviour itself:** the integration stores a start action in the bulb (found out on a real bulb). With "Always circadian" the bulb starts its circadian mode by itself, otherwise it starts with the last colour you set, with no white flash and without Home Assistant. It is written a few seconds after the last change and only when it changed.
- **Experiments:** the service `ilumi.send_command` sends one command to a bulb and returns what it answers.
- **Always circadian:** a second switch per bulb (on by default). While it is on, the bulb goes back into its own circadian mode after a power cut and when the light is turned off and on again. A colour you set stays until then, and the "Circadian mode" switch shows the real state. While the mode runs, the light shows the colour of the time of day (an estimate from the standard profile, the bulb does not report it). Switch it off to get the last colour back after a power cut instead.
- **A colour ends the circadian mode:** setting a colour, brightness or effect on a bulb switches its Circadian mode entity off (the bulb keeps the colour, tested). A plain "turn on" starts the bulb's own circadian mode again when it is wanted.
- **Last colour on power-up:** when a bulb gets power again (for example from a wall switch), the integration sends it the colour and brightness it had before, as soon as the connection is up. Before, the bulb stayed on bright white until Adaptive Lighting or a scene changed it. A short white flash while the bulb connects remains, because Bluetooth needs a few seconds. A bulb that never had a colour still starts white. Adaptive Lighting corrects the colour to the current time of day afterwards.
- **Each bulb has new entities** (on its device page and for dashboards):
  - Switch **Circadian mode**: on means the bulb runs its own circadian mode and the integration brings it back after a power cut. When switched on, the bulb is asked first: its clock is only set if it is off by more than 2 minutes (or unreadable), and the mode is only started if it is not running. Off means the bulb gets its last colour back after a power cut. The state is the last one set or read, the bulb is not polled.
  - Button **Set clock** (setting) and button **Read status** (diagnostic, shows the answer as a notification).
- **Services for the bulb's own functions** (ported from the ilumi-sdk, not yet tried on a real bulb):
  - `ilumi.sync_time` sets the clock inside the bulb.
  - `ilumi.set_circadian` switches the bulb's own circadian mode on or off.
  - `ilumi.read_status` reads the bulb (model number, firmware, colour, circadian state, clock) and shows the answers as a notification. It changes nothing.
  - `ilumi.upload_day_profile` stores a colour profile for the whole day in the bulb (a list of `time` and `color`, e.g. `[{"time": "07:00", "color": "FFD7A0"}]`). The bulb fades between the points by itself and repeats every 24 hours, with a loop of exactly 24 hours. A power loss restarts the pattern, so upload it again after that.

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
