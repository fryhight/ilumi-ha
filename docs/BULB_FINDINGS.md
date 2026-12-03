# What a bulb can store, and how

Found out on real Ilumi bulbs (model number 65, firmware 399, bootloader 262,
BLE stack 103), A19 and BR30, with this integration and its `ilumi.send_command`
service. The protocol itself comes from the community
[ilumi-sdk](https://github.com/GimpyHand/ilumi-sdk), which is reverse-engineered
and unofficial. Where the SDK and a real bulb disagreed, the bulb is right.

## Packets

A packet is: network key (4 bytes, little endian), sequence number (1 byte),
command (1 byte), payload. Answers come as notifications: byte 0 is the
command, bytes 2-3 the size of the payload, the payload starts at byte 4.
Messages longer than 20 bytes travel as command 52 (data chunk): total length
(2 bytes), offset (2 bytes) and 10 bytes of the message, zero padded.

## What the bulb keeps over a power cut

| What | Command | Result |
|---|---|---|
| Clock | 12 set, 13 read | Unix time in UTC, `uint32` little endian. A battery keeps it running over a power cut. |
| Circadian mode on or off | 42 | Stays on. The state cannot be read: the answer has no payload. |
| Start action | 50 add action, 56 default action | Runs at power-up, see below. |
| Last colour | 0 set colour | **Not kept.** After a power cut the bulb starts white (or with its start action). |
| Colour read-back | 16 | Works for fixed colours. In circadian mode it shows a white-dominated colour that is not the real one. |

## Start action (the important one)

```
add action (command 50), sent chunked, payload:
  action index      1 byte   (the integration uses 10)
  next action       1 byte   0xFF = none
  interval          2 bytes  0
  unit              1 byte   0
  flag              1 byte   0
  length            2 bytes  length of the command below
  command           the COMPLETE command: 6-byte header + payload
                    (the header can be zero except for the command byte)

default action (command 56), payload: the action index (0xFF = none)
```

Examples of the command inside the action: `00 00 00 00 00 2a 01` starts the
circadian mode (command 42, payload 1); `00 00 00 00 00 00 R G B W level 00 00`
sets a colour (command 0).

Without the 6-byte header the bulb ran the action wrongly and stayed dark at
power-up. Setting the default action to `0xFF` and deleting the action
(command 51 with the index) brings a bulb back.

## Alarms

- `SET_DAILY_ALARM` (command 9): `alarm index, action index, hour, minute, weekday mask`. Hour and minute are **BCD** and in **UTC** (the bulb has no time zone). Mask: Sunday = 1, Monday = 2, ... Saturday = 64, 127 = every day.
- Tested on a real bulb: with the plain number format (`0e 11` for 14:17) nothing happens, with BCD (`14 17`) the action ran on the minute (lamp changed to the stored colour).
- The alarm runs a stored action (command 50, same format as the start action, with the 6-byte command header). The integration uses action 20 + alarm slot.
- Read: command 75 with the slot. Empty slot: command 75 answer `deadbeef`. Used slot: command 66 (16 bytes: `4b001400 | kind(02) action 00 20 | minute(BCD) hour(BCD) 00 20 | ?? mask 00 00`) and command 67 (same in every answer). Example: alarm at 14:36 UTC, every day, action 20: `4b00140002140020361400200e7f0000`. One byte before the mask (0a, 0e) is not understood.
- Delete: command 14 (one, payload = index) and 15 (all). Read: command 75 with the index; empty memory answers `deadbeef`.
- Local midnight crosses the UTC date: Monday 00:30 in Germany in winter is Sunday 23:30 UTC, so the weekday mask is turned as well.
- Tested on a real bulb: a colour alarm (red) and a circadian alarm (back to the day rhythm) both ran on the minute, set through `ilumi.set_alarm`. Home Assistant does not notice when an alarm changes the bulb, so the light keeps showing the old colour until the next command.
- Not tried: calendar events (command 10, one time).

## Fade and brightness

- **Fade** (command 37), payload: time (2 bytes, little endian), unit (1 byte, 0 = milliseconds, 1 = seconds), r, g, b, w, brightness, 0, delay in seconds. Tried: green to blue over 5 s and blue to red over 8 s, both faded smoothly.
- **Brightness alone** (command 61), payload: one byte. Tried: 64 dims red to 64/255 with a short fade, the colour stays (read back with command 16).
- **Node id** (command 22) and **group ids** (command 25) are readable. One bulb: node 4, group 1.

## Tried, did nothing useful (firmware 399)

- Ping (84, payload `deadbeef`): no echo.
- Random colour (48): nothing happened.
- Random colour sequence (38): the bulb went dark until a colour was set again.

## Other findings

- Hardware type (command 70): 2 on three A19 bulbs, 3 on a BR30 bulb (answer: command, 0, length 2, uint16). Used to choose the shape automatically.
- Alarm memory (command 75 with an index): `0xdeadbeef` while empty.
- Alarms (command 9: index, action, hour, minute, days mask) are accepted and stored,
  but did not fire with a binary time and with a BCD time (UTC, every day).
  Calendar events (command 10) are untested.
- Several answers can arrive for one request (the same notification more than once).
  The clock read-back of one BR30 bulb looked delayed by tens of seconds. That does
  not matter for a day-long colour rhythm, but a clock reading is not exact.

## Mesh

- Neighbour table (command 31, no payload): the answer is command 31, a size (uint16) and 8 bytes per neighbour: address (little endian), hops, RSSI (signed). Seen: neighbours at 1 hop, -95 dBm (bathroom bulb) and -80 dBm (bulb upstairs).
- Forwarding (command 28): `ttl` (47 for inner messages up to 17 bytes, else 15), number of addresses (1), length (address plus inner message), address (little endian), the complete inner message with its own 6-byte header. The whole message goes out as data chunks. Colour commands and read commands reached bulbs in other rooms.
- Answers of the target come back through the relay as command 28 (ttl, 1, address, length, command number, payload; no `0` and no length field in between), and again as chunks 66 and 67. Both arrive twice.
- Not known yet: alarm lists through the mesh, and whether more than one hop works.

## Not tried

Changing groups and node ids, mesh routing with command 68 (tree mesh proxy), deleting patterns and actions, firmware update (DFU).
Erasing all user data (20) and the config command (65) are deliberately not
reachable from `ilumi.send_command`.


## Day rhythm (2026-12-01)

- The old Ilumi app's "circadian suggestion" is not a curve in the bulb. The app (`ConfigureScheduleActivity.writeCircadianSchedules`) writes four schedules into the bulb: Energize, Focus, Relax (brightness 0.8) and Sleep (0.6). Each one is a colour pattern, an action that starts it and a daily alarm (`setDailyAlarm`: alarm index, hour and minute as BCD in GMT, weekday mask, action index). The colours came from the Ilumi server, which is gone; the app only holds fallback values.
- The standard circadian of the bulb (command 42) is a fixed profile (05:30, 11:00, 14:00, 17:00, 20:00, 22:00) that runs on the bulb's UTC clock and ignores brightness. Evening: yellow-green and fully bright.
- Alarm action with a white part: `ADD_ACTION` with a set-colour command (r, g, b, w, level), then `SET_DAILY_ALARM`. Tested on a BR30: it fired at the set minute, read back as r=255 g=110 b=0 w=200 brightness=204, and the alarm slot was still there after a power cut at the wall switch.
- The bulb keeps its clock over a power cut (battery), within a few seconds of the real time.
- At power-up the bulb runs its default action (command 56), not the alarms. An alarm only fires at its minute. So the default action has to be the colour of the stage that runs now.
- Reading the alarm memory (command 75) needs the slot number as payload. Without a payload it always answers "empty".
- One bulb (living room table) shows a warm colour (r=255 g=0 b=0 w=205, brightness 205) at 19:40 with no alarms in slots 0 and 1; why is still unknown.
- Fade in an alarm: an alarm action with SET_COLOR_SMOOTH (command 37, fade time in milliseconds, or in seconds above 65 s) fades to the colour when the alarm fires; tested with a 60 second fade, too soft to see jumping.
- The stage colours were picked by looking at them on a BR30 (living room sofa): morning r100 g80 b55 w255 at 70 %, day r90 g90 b60 w255 at 100 %, evening r255 g110 b0 w200 at 80 %, night r255 g100 b0 w160 at 60 %.
- Since 0.11.0 the integration no longer uses the bulb's own circadian mode (command 42). Sent without a payload (as a read) it appears to switch the mode on; not proven.
