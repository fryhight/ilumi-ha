# Test plan for 0.7.0

Run on a bulb that is **not** in Adaptive Lighting. Adaptive Lighting keeps
sending colours, and every colour ends the bulb's circadian mode.

## Done on real bulbs (A19 and BR30, model 65, firmware 399)

| Test | Result |
|---|---|
| Read status (model, firmware, colour, clock, hardware type, alarm memory) | works, shown as a notification |
| Set clock, read it back | clock is Unix time in UTC, correct to a few seconds on the A19 |
| Clock over a power cut (2 minutes) | keeps running, so the bulb has a battery |
| Circadian mode over a power cut | stays on, the bulb starts in its rhythm |
| Set a colour while circadian runs | the colour stays and ends the mode |
| Always circadian **on**: power cut | the bulb starts in the circadian colour by itself (BR30 and A19) |
| Always circadian **off**, green set: power cut | the bulb starts green by itself, no white flash |
| Button Start circadian from a set colour | the bulb changes to the circadian colour |
| Wrong action format (without header) | the bulb stays dark at power-up, fixed by default action 0xFF |
| Alarms (binary and BCD time) | stored, but did not fire |

- Alarm (BCD, UTC) fires on the minute and runs the stored action (colour changed). Plain number format does not fire.
- Clock: after setting it was 4 s behind (delay of the connection), then stable within a second over minutes.

- `ilumi.set_alarm` through Home Assistant: colour alarm and circadian alarm both fire on the minute; the alarms are read back (attribute `alarms`) and survive a Home Assistant restart.

## To do
- Do alarms survive a power cut of the bulb?
- Sensor "Alarms" on the dashboard (needs the update).

1. **Bulb in the bedroom** (needs a Bluetooth proxy in range): Set clock, Always circadian on, Start circadian, power cut.
2. **Long run:** leave a bulb on Always circadian for a day. Does the colour follow the day without a jump at midnight? Does the displayed colour in Home Assistant stay close to what you see?
3. **Clock drift of the BR30:** read the clock several times over an hour and compare with the real time.
4. **Wall switch while Home Assistant is down** (restart Home Assistant, switch the bulb off and on): the bulb starts by itself.
5. **Own day profile:** `ilumi.upload_day_profile` with three points, watch the fades.
6. **Effects after circadian:** pick an effect while circadian runs, then power cut. The bulb should start by its stored action (circadian or colour), not with the effect.

7. **Mesh fallback:** a bulb that the proxy does not hear (bedroom upstairs), with another bulb nearby that is heard. Wait a few minutes after the update: the light should become available. Turn it on, change the colour, switch Always circadian. Then switch off the relay bulb: the light should become unavailable after a while. Check `light.turn_on` with a colour, "Read status" and the colour shown in Home Assistant.

8. **Shape from the bulb:** add a bulb with the wrong shape selected. The device should show the right model (A19 or BR30) and the icon of a BR30 is the spot bulb. Existing bulbs are corrected once, without anything to do.

9. **Clock sync:** switch a bulb off and on at the wall switch. About 15 seconds later its clock should be right ("Read status": within a second or two). A bulb that stays on is set again after a day. Open question: at which time of day does a bulb in circadian mode turn warm and cold? The bulb's clock is UTC; if its day curve follows UTC, it is one hour (winter) or two (summer) off from local time.

## Commands for the notes

```yaml
action: ilumi.read_status
target:
  entity_id: light.ilumi_2
```

```yaml
action: ilumi.send_command
target:
  entity_id: light.ilumi_2
data:
  command: 13   # read the clock
```

`ilumi.send_command` returns what the bulb answers. Dangerous commands are not allowed.


## Day rhythm

1. Turn **Day rhythm** on for one bulb. Within a few seconds the bulb takes the colour of the running stage.
2. Read the alarms (button "Read status", attribute `alarms`): slots 0 to 3, every day, at dawn, sunrise+30 min, sunset, sunset+3 h (local time).
3. Turn the bulb off and on at the wall switch. Expect: the colour of the running stage, not white, not an old colour; the alarms are still there; the clock is within a few seconds.
4. Wait for the next stage time (or set the stage alarm two minutes ahead with `ilumi.send_command`) and check that the bulb changes colour by itself with Home Assistant stopped.
5. Turn "Always circadian" on: the day rhythm switches off and the stage alarms disappear.
6. After the clock change: the nightly check (03:10) rewrites alarms that are an hour off.
7. Under Configure change the brightness of one stage; after the next nightly check (or turning the switch off and on) the stage shows the new value.
8. The sensor "Day stage" shows morning, day, evening or night, and `off` when the switch is off.
9. Fade: set a stage alarm two minutes ahead; the bulb changes over the fade time instead of jumping. Turning the bulb off and on at the wall switch in the middle of a fade: Home Assistant puts the bulb on the stage colour within seconds.

## 0.10.0 day rhythm checks

| Step | Expected |
|---|---|
| Switch Day rhythm on | the stage colour shows first, the four alarms (slots 0 to 3) follow within about a minute |
| Wall switch off and on | the bulb starts in the running stage colour |
| Read status | alarms at dawn, sunrise + 30, sunset, sunset + 120 minutes (UTC in the bulb) |
| Change Night warmth in Configure | the alarms are written again once |
| Restart Home Assistant | nothing is written (no alarm change), the bulbs keep their stages |
