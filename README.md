# Lexman BLE CCT HA for Home Assistant

An experimental custom integration for Lexman CCT bulbs that advertise as `CCT smart bulb`. It uses Home Assistant's built-in Bluetooth stack and Python's `bleak` package; it does not install the older `lexman-ble` PyPI library.

This integration uses the Home Assistant domain `lexman_ble_ha`, so it can be installed alongside davidsmfreire's integration without replacing its `custom_components/lexman_ble` files. The protocol constants and command layout were adapted from the MIT-licensed [lexman-ble project](https://github.com/davidsmfreire/lexman-ble). It has not yet been validated against a physical bulb.

## Install

1. Install this repository through HACS, or copy `custom_components/lexman_ble_ha` into the Home Assistant configuration folder.
2. Restart Home Assistant.
3. Open **Settings → Devices & services → Add integration** and search for **Lexman BLE CCT HA**. If discovery appears, select the discovered bulb; otherwise enter its Bluetooth address.
4. Ensure Home Assistant Bluetooth is enabled and a connectable Bluetooth adapter or ESPHome Bluetooth proxy is in range.

## Supported controls

- On/off
- Brightness
- White color temperature (2700–6500 K)

Some Bluetooth proxies can receive advertisements but cannot establish active connections; those setups will not control this bulb. If the bulb is paired or connected to the Enki app or another controller, disconnect it before testing.

## Validation status

The supplied BLE advertisement confirms the device name and advertised service used for discovery. The GATT UUIDs and command format come from the reference project. A successful connection, characteristic lookup, notification response, and physical light change still need confirmation on the actual Home Assistant host and bulb.
