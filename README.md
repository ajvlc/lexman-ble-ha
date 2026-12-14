# Lexman BLE — adaptación compatible

Adaptación de la integración original de [davidsmfreire/lexman-ble](https://github.com/davidsmfreire/lexman-ble) para evitar que Home Assistant tenga que resolver `lexman-ble==0.1.0` y `bluetooth-data-tools==1.20.0`.

La integración conserva el descubrimiento Bluetooth por el nombre `CCT smart bulb` y la lógica BLE de la implementación original. La biblioteca de protocolo va incluida en `custom_components/lexman_ble/vendor`; no necesita instalar el paquete PyPI `lexman-ble` ni `bluetooth-data-tools`.

## Instalación manual de prueba

1. Haz una copia de seguridad de `config/custom_components/lexman_ble` si existe.
2. Sustituye `config/custom_components/lexman_ble` por la carpeta `custom_components/lexman_ble` de este paquete.
3. Elimina `config/custom_components/lexman_ble_ha` si tienes instalada también la integración nueva, para evitar dos integraciones Lexman simultáneas.
4. Reinicia Home Assistant.
5. En **Ajustes → Dispositivos y servicios**, elimina la integración Lexman anterior y vuelve a añadir **LexmanBLE**. Debería ofrecer el dispositivo detectado `CCT smart bulb`.

La primera conexión activa puede tardar varios segundos. Si no conecta, comprueba que Home Assistant (o el proxy ESPHome) puede conectarse a la bombilla y que no está ocupada por la app Enki u otro controlador.

## Estado de validación

Se ha comprobado localmente la estructura, los manifiestos JSON, las importaciones y la sintaxis Python. La comunicación física con la bombilla solo se puede confirmar al instalarlo en tu Home Assistant y probarla allí.

El código original está bajo licencia MIT; se conserva el aviso en `LICENSE`.
