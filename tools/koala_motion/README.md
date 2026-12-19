# Koala Motion

Koala Motion sends native iPhone accelerometer and gyroscope samples to Ubuntu over UDP (Wi-Fi or USB Personal Hotspot) or directly over the USB cable. The standalone receiver prints diagnostic rates, gaps, and time since the last sample. It writes a JSON Lines recording and runs independently of the KoalaPilot service.

## Run a USB Cable bench session

1. Install the updated Koala Motion app. On Ubuntu, install the USB device daemon and port forwarder with
   `sudo apt install usbmuxd libusbmuxd-tools`. Plug the iPhone into Ubuntu with a data cable, unlock it and tap **Trust** if prompted.
2. Leave Ubuntu connected to its usual Wi-Fi or Ethernet. Turn off **Personal Hotspot** on the phone. In Koala Motion, select
   **Edit receiver → Connection → USB Cable** and save using the same pairing key as before. Keep the app in the foreground.
3. With the vehicle interface unplugged, run the standalone receiver from this directory. It starts and stops its own USB-only
   `iproxy` forwarder. Keep only one standalone receiver or KoalaPilot instance using the USB stream at a time.

   ```sh
   python3 receive_motion.py --transport usb --pairing-key-file "$HOME/.config/koala-motion/motion.key" --output motion-usb.jsonl
   ```

4. Look for **IMU link: fresh and synchronized** and check both sensor rates and maximum sample age. Unplug the data cable and
   check that the receiver reports the stream stale. Plug it back in and check that synchronization returns. Check Ubuntu's
   default route before and during the test to confirm that Wi-Fi or Ethernet remains in use. To exercise native
   localization in the isolated tabletop harness, stop the standalone receiver and run `bench_locationd.py --transport usb`
   with the same `--pairing-key-file` from the KoalaPilot Python environment.

The app listens on its own loopback TCP port 8766. The laptop connects to that port through `usbmuxd`. No hotspot IP, DNS, or
default-route changes are required. The wire stream prefixes each existing authenticated packet with a two-byte big-endian
length. Expiry still uses the capture timestamp, so TCP data buffered during a stall cannot restore health unless it is fresh.

## Run a UDP session

1. Open `iphone/KoalaMotion.xcodeproj` in Xcode on a Mac. Select the iPhone and your signing team, then build and run the KoalaMotion target. The app requires iOS 17 or later.
2. On Ubuntu, use `ip -4 -br address` to find the IPv4 address of the Wi-Fi or iPhone USB network interface. Generate a key once per phone and keep it private. Start the receiver with Python 3.10 or later, substituting the Ubuntu address.

   ```sh
   umask 077
   mkdir -p "$HOME/.config/koala-motion"
   python3 -c 'import secrets, sys; f = open(sys.argv[1], "x"); f.write(secrets.token_hex(32) + "\n"); f.close()' "$HOME/.config/koala-motion/motion.key"
   python3 receive_motion.py --bind 192.168.1.50 --pairing-key-file "$HOME/.config/koala-motion/motion.key" --output motion-session.jsonl
   ```

3. Enter the same address, port `8765`, and the key from `motion.key` in Koala Motion. Save and allow local network access if prompted. The app stores the key in the iPhone Keychain and starts when the UDP socket is ready.
4. Check both rates on the phone. **Sending** reports a successful local send. **Receiver responding** means the phone received a recent authenticated clock probe. Wait for **IMU link: fresh and synchronized** on Ubuntu. Leaving the app stops live capture until it comes back to the foreground.
5. Tap **Pause** on the iPhone to keep the stream off until you tap **Resume**. Press **Ctrl+C** on Ubuntu to stop the receiver. Use a new output filename for each receiver run.

## Location for KoalaNav

Koala Motion 1.4 requests iOS location permission when streaming starts. While the app is in the foreground and unpaused,
it sends fresh Core Location fixes over the existing USB Cable or UDP session once the authenticated receiver advertises
location support. Each fix includes position, horizontal accuracy, capture time, and any available speed, course, and
their accuracy estimates. Approve **Allow While Using App** and keep **Precise Location** enabled for turn guidance.

KoalaPilot publishes these fixes on `koalaPhoneLocation`. KoalaNav uses an accurate phone fix when the native GPS source
has no usable fix, and discards old fixes. Routes and voice cues use the current position. Road overlays also need a
valid direction of travel.

## Timing and health

The app requests 100 Hz per sensor and drops samples whose capture timestamps are over 75 ms old or over 5 ms ahead of the iPhone's monotonic clock. Its Details view reports those drops separately.

The receiver uses an authenticated four-timestamp exchange every 250 ms to estimate the offset between the phone and Ubuntu. It selects the lowest-delay estimate from the last second, discards clock exchanges over 30 ms, and uses a 75 ms sample freshness limit that accounts for estimated timing uncertainty. Both sensors have to stay fresh for the link to report healthy. The JSON Lines log keeps the original phone timestamp, the aligned Ubuntu monotonic timestamp, the arrival time, and clock quality fields.

Motion packets use protocol version 2 with an HMAC-SHA256 tag and a new session ID after a capture restart. The receiver requires a matching key and a fresh clock exchange. It drops unsigned v1 packets and duplicate, reordered, and stale samples. Accelerometer values remain in g with gravity included. Gyroscope values remain in radians per second. Both retain the phone's device axes for installation-specific calibration.

## KoalaPilot integration on a Linux PC

At startup, the Ubuntu launcher reads `.koalapilot-local/phone-imu.json` through the KoalaPilot manager. The staged profile is disabled. On Ubuntu, generate the pairing key as above, fill in the interface address and measured rotation, then set `"enabled": true` in the profile before relaunching. If the enabled profile is incomplete, the manager logs a warning and leaves the phone IMU off. For a one-off run, `KOALA_PHONE_IMU_CONFIG` can point to a different JSON file and takes precedence over this profile.

On a Linux PC, the configured receiver listens as soon as KoalaPilot launches, so the phone icon beside Settings can show the connection. The adapter publishes IMU readings once KoalaPilot enters its started state. For the first test, keep vehicle actuation disconnected. Close the standalone receiver before starting KoalaPilot with the same endpoint.

For USB Cable, set `"transport": "usb"` and leave `bind` and `port` absent to use the default loopback endpoint `127.0.0.1:8766`.
For UDP, use `"transport": "udp"` or omit the transport, set `bind` to the Ubuntu interface's IPv4 address, and set `port` to the iPhone app's UDP port.
In either mode, set `pairing_key_file` to the same key used by the standalone receiver. A key path starting with `~/` uses the launcher's home directory. Other relative paths use the configuration file's directory. Supply a calibrated `phone_to_device` 3-by-3 matrix. It maps a vector in native iPhone axes to KoalaPilot's device frame, with X forward, Y right, and Z down. The daemon rejects missing, nonorthogonal, and reflected transforms. For example, a level face-up phone with its top pointing forward has this rotation:

```json
{
  "enabled": true,
  "bind": "192.168.1.50",
  "port": 8765,
  "pairing_key_file": "motion.key",
  "phone_to_device": [[0, 1, 0], [1, 0, 0], [0, 0, -1]]
}
```

Use the rotation measured for the actual mount and camera. Verify gravity and the sign of each rotation axis on the bench before trusting the result. The daemon publishes to KoalaPilot only while both sensor streams are fresh. When either stream expires, it publishes invalid markers for both sensors and localization marks the motion estimate invalid.
