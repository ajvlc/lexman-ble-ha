# Lexman BLE CCT for Home Assistant

An experimental custom integration for Lexman CCT bulbs that advertise as `CCT smart bulb`. It uses Home Assistant's built-in Bluetooth stack and Python's `bleak` package; it does not install the older `lexman-ble` PyPI library.

The protocol constants and command layout were adapted from the MIT-licensed [lexman-ble project](https://github.com/davidsmfreire/lexman-ble). This integration has not been tested against the physical bulb yet. It targets advertisements named `CCT smart bulb` with the Lexman CCT service UUID used in the reference project.


## Install

1. Copy `custom_components/lexman_ble` into the `custom_components` directory in the Home Assistant configuration folder.
2. Restart Home Assistant.
3. Open **Settings → Devices & services → Add integration** and search for **Lexman BLE CCT**. If discovery appears, select the discovered bulb; otherwise enter its Bluetooth address.
4. Ensure the Home Assistant Bluetooth integration is enabled and a connectable Bluetooth adapter or ESPHome Bluetooth proxy is in range.

## Supported controls

- On/off
- Brightness
- White color temperature (2700–6500 K)

This integration connects to the bulb to read and set state. Some Bluetooth proxies can receive advertisements but cannot establish active connections; those setups will not control this bulb.

## Validation status

The BLE advertisement confirms the device name and advertised service used for discovery. The GATT UUIDs and command format come from the reference project. A successful connection, characteristic lookup, notification response, and physical light change still need confirmation on the actual Home Assistant host and bulb. If the device is paired or connected to the Enki app or another controller, disconnect it there before testing.
