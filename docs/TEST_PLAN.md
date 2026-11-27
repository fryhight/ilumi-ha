# Test plan for the bulb's own functions

Use one bulb that is not important (for example `light.ilumi_2`). All steps are
done in Home Assistant under Developer tools > Actions, in YAML mode. Start with
step 1, every step only reads or sets things the SDK documents.

## 1. Read the bulb (changes nothing)

```yaml
action: ilumi.read_status
target:
  entity_id: light.ilumi_2
```

Result: a notification "Ilumi status ...". Note the **model number**. Do this
once on an A19 and once on a BR30 bulb. If the numbers differ, the shape can be
detected automatically later. Also note the line "clock": its bytes are a guess
until we see a real answer.

## 2. Does the clock survive a power cut (is there a battery)?

```yaml
action: ilumi.sync_time
target:
  entity_id: light.ilumi_2
```

Then run `ilumi.read_status` and note the clock line. Switch the wall switch off
for 10 minutes, switch it on and run `ilumi.read_status` again.

- Clock is about 10 minutes later than before: it kept running, there is a battery.
- Clock restarted from zero or the same value: no battery, the clock has to be set after every power-up.

## 3. The bulb's own circadian mode

```yaml
action: ilumi.set_circadian
target:
  entity_id: light.ilumi_2
data:
  enabled: true
```

Watch the colour for a while, then run `ilumi.read_status`: "circadian mode: on".
Cut the power and switch on again. If the mode is still on, it is stored in the bulb.

## 4. Circadian mode as a switch, also after a power cut

Open the device page of the bulb: there is a switch **Circadian mode** and the
buttons **Set clock** and **Read status**. Turn the switch on. Switch the bulb
off and on with the wall switch and watch the colour.

After the power cut the integration asks the bulb first: the clock is only set
when it is more than 2 minutes off (or unreadable), and the mode is only started
if it is not running. If the clock line of step 1 looks odd (the layout is a
guess), the clock is simply set every time, which does no harm. Send me the
status text and I fix the reading.

Also try: while the switch is on, set a colour on the light. Does the bulb keep
fading by itself or does the colour stay? That decides whether the switch has to
turn itself off when a colour is set.

## 5. Own day profile (optional)

```yaml
action: ilumi.upload_day_profile
target:
  entity_id: light.ilumi_2
data:
  profile:
    - {time: "07:00", color: "FFD7A0"}
    - {time: "12:00", color: "FFFFFF"}
    - {time: "22:00", color: "FF7A00"}
```

## Not built yet (format unknown, needs the answers of step 1 and 2)

- Alarms and calendar events (the SDK's code and its test disagree on the format).
- Start action (command 56) and default colour (command 1).
