# Lexman BLE — adaptación compatible

Adaptación de la integración original de [davidsmfreire/lexman-ble](https://github.com/davidsmfreire/lexman-ble) para evitar que Home Assistant tenga que resolver `lexman-ble==0.1.0` y `bluetooth-data-tools==1.20.0`.

La integración conserva el descubrimiento Bluetooth por el nombre `CCT smart bulb` y la lógica BLE de la implementación original. La biblioteca de protocolo va incluida en `custom_components/lexman_ble/vendor`; no necesita instalar el paquete PyPI `lexman-ble` ni `bluetooth-data-tools`.

## Instalación y actualización manual

La versión `0.3.0` conserva el dominio `lexman_ble` y los UUID, mensajes y comandos de las bombillas CCT existentes.

1. Haz una copia de seguridad de `config/custom_components/lexman_ble` si existe.
2. Actualiza la carpeta `config/custom_components/lexman_ble` con la carpeta `custom_components/lexman_ble` de esta integración. No la instales bajo otro dominio.
3. Si también tienes `config/custom_components/lexman_ble_ha`, elimínala para evitar dos integraciones Lexman simultáneas.
4. Reinicia Home Assistant. No es necesario eliminar y volver a añadir la entrada existente.

Esta versión no añade dependencias: Bleak y `bleak-retry-connector` siguen siendo proporcionados por Home Assistant. `hacs.json` conserva el mínimo declarado de Home Assistant `2024.1.0`.

La primera conexión activa puede tardar varios segundos. Si no conecta, comprueba que Home Assistant (o el proxy ESPHome) puede conectarse a la bombilla y que no está ocupada por la app Enki u otro controlador.

## Diagnóstico y pruebas

Los errores de conexión, reintento y GATT se registran con el intento correspondiente; el nivel de logging lo controla Home Assistant. Las pruebas automatizadas usan dobles de Bleak y no requieren una bombilla.

La comunicación física con la bombilla no se puede confirmar sin probarla en un Home Assistant con hardware BLE real.

El código original está bajo licencia MIT; se conserva el aviso en `LICENSE`.
