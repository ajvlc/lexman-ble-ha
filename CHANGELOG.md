# Cambios

## 0.3.0

- Reintenta las operaciones BLE con un límite, reconectando y resolviendo las
  características GATT en cada intento.
- Serializa la selección del comando, escrituras GATT, notificaciones y cambios
  de estado.
- Cancela temporizadores de inactividad y espera las tareas de desconexión al detener.
- Respeta el nivel de logging de Home Assistant y añade diagnóstico BLE/GATT.
- Añade pruebas simuladas para fallos BLE, concurrencia, limpieza y respuestas del protocolo.
