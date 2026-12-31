# Referencia de Audatown para Python

[Inicio rápido](README.md) · [Pruebas](PRUEBAS.md)

## Qué abrir en cada caso

| Objetivo | Punto de entrada | Canal |
|---|---|---|
| Sincronizar un visor o una animación | `Clock()` | Reloj en memoria compartida |
| Usar trayectorias de claves XYZ | `Scene` y `ScenePlayer` | Cálculo local sobre la lectura |
| Consultar o modificar el proyecto | `Audatown()` | Protocolo local del puente |
| Pedir acciones a una IA | Servidor MCP de AudioControl | Proceso independiente |

La biblioteca permite abrir el reloj sin leer el archivo de órdenes. Una herramienta MCP puede pedir un salto o una pausa mientras el visor sigue recibiendo el tiempo. Evita basar la animación en consultas repetidas a `transport()`. Lee el reloj una vez por fotograma y comparte esa lectura con todos los objetos.

## Clock

`Clock(path=None, backend="auto")` intenta abrir `%LOCALAPPDATA%\AudatownAudioControl\sesion.ac.clock`. Para apuntar a otra sesión, usa la ruta de su archivo `.clock`. El descriptor está asociado al usuario local. No lo incluyas en una distribución. El lector funciona con permisos de lectura.

| Método o atributo | Uso |
|---|---|
| `sample()` | Consulta inmediata para el instante actual. Devuelve un `Frame`. |
| `sample(lead_ms=5)` | Pide la posición estimada para dentro de 5 ms. Acepta ajustes de -1000 a 1000 ms. |
| `sample_at_qpc(ticks)` | Instante absoluto de presentación en ticks del contador de Windows. |
| `now_qpc()`, `ticks_per_second` | Valor actual del contador y frecuencia local. |
| `frames(fps=60, duration=None, lead_ms=0, retry=1)` | Iterador bloqueante con reconexión periódica. `duration` y `retry` se expresan en segundos. Omite las entregas vencidas. |
| `wait_for_cursor(state=None, stable_ms=80, timeout=2)` | Espera un cursor estable tras detener o pausar. Acepta `"stopped"`, `"paused"` o `None`. Lanza `TimeoutError` si se agota el plazo. |
| `backend` | Implementación activa de búsqueda de intervalos, `"rust"` o `"python"`. |
| `contentions` | Número de veces que el escritor ocupaba el mapa. Puede existir una copia válida para responder. |
| `last_error` | Motivo de desconexión, si se conoce. |
| `reconnect()` | Reabre el descriptor y devuelve un booleano. Hazlo fuera del hilo de renderizado. |
| `close()` | Cierra el lector y libera sus recursos. También puedes usar `with Clock() as reloj`. |

La construcción y la reconexión pueden leer el disco. `sample()` intenta copiar el mapa sin esperar al mutex del escritor. Durante una colisión puede usar la copia anterior si aún es válida y cubre el instante solicitado. Si falla la validación del mapa o su latido supera 250 ms, el lector pasa a `offline`. Para un visor con bucle propio, programa `reconnect()` desde un hilo auxiliar cada segundo hasta recuperar la conexión. Consulta [probar_escena.py](probar_escena.py).

### Qué significa cada lectura

| `frame.quality` | Significado y acción recomendada |
|---|---|
| `output_estimate` | Hay un intervalo de salida para el instante solicitado. Actualiza la escena. |
| `cursor` | El editor está en pausa o detenido. Dibuja la posición del cursor. |
| `busy` | Lector ocupado y sin copia utilizable. Conserva la última pose brevemente. |
| `gap` | Falta una posición válida para ese instante. Evita inventar posiciones intermedias. |
| `offline` | Descriptor ausente, reloj caducado o datos incompatibles. Desconecta la escena y vuelve a abrir el reloj. |
| `no_project` | Todavía no hay proyecto o registros disponibles. |
| `recording` | El editor está grabando. Esta versión se centra en el reloj de reproducción. |

`frame.seconds` y `frame.time_ns` son opcionales. Comprueba `is not None` para distinguir la falta de posición del instante cero. `frame.state` toma los valores `stopped`, `playing`, `paused`, `recording` o `unknown`. El instante de reproducción se interpola entre los extremos de un único intervalo de salida. No se extrapola durante los saltos.

- `frame.segment` agrupa `session_id`, `project_id`, `stream_id` y `epoch`. Cuando `frame.discontinuous_from(anterior)` sea verdadero, descarta el suavizado, los rastros y las predicciones anteriores. Compara con la última lectura que tuviera posición válida.
- `sequence` cuenta publicaciones del puente. Dos imágenes pueden compartir publicación y tener tiempos diferentes por interpolación.
- `project_rate_hz` y `device_rate_hz` distinguen la frecuencia del proyecto de la del dispositivo. `sample_index(48000)` convierte el tiempo a un índice redondeado en la base indicada. No certifica una reproducción física exacta por muestra.
- `latency_ns` es la latencia publicada por el dispositivo, ya incorporada a la estimación de salida. `loop_ns` contiene los extremos del bucle cuando el intervalo los incluye.
- `flags` expone las marcas de la ABI. Los identificadores del reloj son enteros y los identificadores JSON de control se expresan como cadenas. Para compararlos usa `str(frame.project_id)`.

### Ajustar el instante de dibujo

Empieza con `sample()`. Si has medido una demora de pantalla, prueba `sample(lead_ms=demora)`. Un adelanto mayor que los intervalos publicados produce huecos. Si tu motor conoce el instante de presentación con unidades QPC absolutas, pásalo a `sample_at_qpc`. El número de nanosegundos de un reloj de Python no se puede pasar directamente como un valor QPC.

```python
from audatown import Clock

with Clock() as reloj:
    objetivo = reloj.now_qpc() + round(0.005 * reloj.ticks_per_second)
    lectura = reloj.sample_at_qpc(objetivo)
    print(lectura.quality, lectura.seconds)
```

El coste de una llamada, la cadencia del renderizado y el desfase físico entre audio y pantalla son tres mediciones diferentes. Para calibrar una instalación final, mide en el equipo de destino un evento audiovisual identificable y ajusta la presentación en función del resultado.

## Scene y ScenePlayer

[escena.json](ejemplos/escena.json) incluye tres objetos con el formato de demostración de AudioControl. Cada clave es `[segundos, x, y, z]`. X e Y van de -1 a 1 y Z va de 0 a 1. Usa tiempos estrictamente crecientes, desde cero hasta `durationSeconds`. Cada objeto necesita al menos dos claves y un color hexadecimal `#RRGGBB`.

```python
from audatown import Scene, ScenePlayer

escena = Scene.from_dict(
    {
        "title": "Desplazamiento",
        "durationSeconds": 4,
        "objects": [
            {
                "label": "Voz",
                "color": "#58E7C3",
                "keys": [[0, -1, 0, 0.3], [2, 0, 1, 0.8], [4, 1, 0, 0.3]],
            }
        ],
    }
)
print(escena.at(2))
visor = ScenePlayer(escena, start=12.5, repeat=False, hold_ms=100)
```

`Scene.load(ruta)` y `Scene.from_dict(datos)` validan las claves al cargar. `at(segundos)` y `at_ns(entero)` devuelven una tupla XYZ por objeto con interpolación lineal. Con `repeat=False`, estas consultas manuales fijan el primer o último punto si se supera el intervalo. Con `repeat=True`, se repite la trayectoria.

`ScenePlayer.update(lectura)` descuenta el inicio de la escena, devuelve `None` antes del inicio o fuera de una escena sin repetición y respeta los saltos de la línea de tiempo. En el ejemplo, la trayectoria empieza en 12,5 s de proyecto y termina en 16,5 s. Puedes usar `start=from_ns(clip["startNs"])` cuando el origen de las claves coincida con el inicio visible del clip. Adapta por separado los recortes, cambios de velocidad y convenciones de coordenadas de tus metadatos.

| Campo de `Pose` | Uso |
|---|---|
| `pose.frame` | Última lectura válida utilizada. |
| `pose.points` | Secuencia de XYZ en el orden de `escena.objects`. |
| `pose.held` | Se conserva la última pose durante un hueco breve. |
| `pose.reset_trails` | Reinicia rastros y suavizado antes de dibujar. |

Después de `hold_ms` sin un intervalo válido, el objeto deja de mostrarse. Ante desconexión, grabación o ausencia de proyecto, se oculta inmediatamente. Usa `visor.reset()` al sustituir las trayectorias.

## Audatown

`Audatown(path=None, timeout=6)` conecta con la sesión local descrita por `%LOCALAPPDATA%\AudatownAudioControl\sesion.ac`. Cada orden utiliza una conexión breve. El cliente queda asociado a la sesión original y al primer proyecto consultado. Tras reiniciar el editor crea otro cliente. Las consultas y las órdenes son síncronas. En un programa con bucle gráfico, ejecútalas fuera del hilo de dibujo.

### Consultas

| Método | Resultado |
|---|---|
| `session()` | Sesión, proyecto, duración, revisión, permisos y transporte. |
| `bridge_info()` | ABI, compilación del puente, frecuencia del proyecto, intervalos y pérdidas. |
| `transport()` | Estado, cursor, calidad y selección temporal. |
| `loop()` | `active`, `startNs`, `endNs`, revisión y tramo actual. |
| `tracks()` | Pistas con `trackId`, `name`, `kind` y `selected`. |
| `clips(track_id)` | Clips con `clipId`, `title`, `startNs` y `endNs`. |
| `effects()` | Catálogo de efectos, con estado de activación y disponibilidad. |
| `commands()` | Descriptores registrados. Algunos identificadores de efectos pueden incluir rutas del equipo. |
| `describe_command(command)`, `command_state(command)` | Firma y estado de un comando. El puente impide despachar comandos arbitrarios. |
| `events(after=0)` | Lote `items`, cursor `next` e indicador `gap`. |
| `watch(after=0, interval=0.25, duration=None)` | Iterador de lotes de eventos, por consulta periódica. |
| `operation(id)` | Último estado de una operación aceptada, incluso si falló. |
| `wait(id, timeout=6)` | Espera sin reenviar la operación. El plazo por defecto es el configurado en el cliente. |

Las listas de pistas, clips, efectos y comandos reúnen todas las páginas de la respuesta remota. `page_size` ajusta el tamaño de cada página de 1 a 100. Si cambia la revisión entre páginas, solicita de nuevo la lista. El puente conserva hasta 256 eventos. Si `gap` es verdadero, vuelve a leer el estado del proyecto antes de continuar desde `next`.

Las respuestas mantienen las claves JSON del SDK. `from_ns("2500000000")` devuelve `2.5`. `to_ns("2.500000001")` devuelve el entero `2500000001`. Para preservar todos los decimales de entrada puedes usar texto con punto decimal o `Decimal`.

### Órdenes

| Método | Permiso | Efecto |
|---|---|---|
| `seek(12.5)` | `transport` | Sitúa el cursor en reposo a 12,5 s. |
| `play()` | `transport` | Reproduce desde el cursor o reanuda si está en pausa. |
| `play(2.5)` o `seek(2.5, play=True)` | `transport` | Inicia o reposiciona la reproducción. |
| `pause()`, `resume()`, `stop()` | `transport` | Pausa, reanuda o detiene. |
| `set_loop(2, 4)`, `clear_loop()` | `transport` | Crea o quita el bucle en reposo. El mínimo admitido es 1 ms. |
| `select(1, 3)` | `selection` | Selecciona de 1 a 3 s. |
| `select_track(track_id)` | `selection` | Selecciona una pista existente por su identificador. |
| `rename_clip(track_id, clip_id, title)` | `rename` | Solicita un cambio de nombre en reposo. El editor pide confirmación si se cambia el título. Queda en el historial sin guardar el proyecto. |

Cada petición de cambio nueva tiene una clave única. El cliente envía la revisión esperada y, para el transporte y los bucles, el tramo esperado. El servidor comprueba estos datos. No hay reintentos automáticos de las modificaciones.

`wait=True` espera un resultado `observed` y lanza `AudatownError` si se recibe `failed`. Con `wait=False` el resultado puede estar en `queued`, `dispatched`, `observed` o `failed`. `rename_clip` usa `wait=False` por defecto para que puedas atender el diálogo. Los demás métodos de cambio usan `wait=True`. La evidencia `transport` indica que el editor observó el cambio. Puede haber un ajuste adicional del cursor justo al entrar en pausa. Usa `Clock.wait_for_cursor` si necesitas el valor estable para un cálculo.

```python
from audatown import Audatown, AudatownError

try:
    editor = Audatown()
    orden = editor.seek("2.500", wait=False)
    final = editor.wait(orden["operationId"])
    print(final["status"])
except AudatownError as error:
    print(error.code, error.message, error.operation_id)
```

El plazo del cliente se expresa en segundos. Se aplica a cada intercambio de control y a la fase de espera de una modificación aceptada. El tiempo total puede incluir consultas de contexto previas.

### Recuperación de errores

| Código | Qué hacer |
|---|---|
| `DISCONNECTED`, `STALE_SESSION`, `STALE_PROJECT` | Comprueba la ventana y el proyecto activos. Vuelve a crear `Audatown()` cuando quieras operar en la nueva sesión. |
| `NO_PROJECT` | Abre un proyecto en la primera ventana. |
| `FORBIDDEN` | Consulta `session()["grants"]`. El script respeta el perfil de acceso del editor. |
| `BUSY`, `STALE_CURSOR`, `STALE_REVISION`, `STALE_EPOCH` | Vuelve a consultar el estado antes de decidir si aún procede la orden. También puede haber actuado la IA. |
| `STATE_MISMATCH`, `DISABLED` | Comprueba el transporte, las ventanas modales y las condiciones de la acción. |
| `PENDING` | Usa `operation(error.operation_id)` o `wait(error.operation_id)`. |
| `RESULT_UNKNOWN` | Se interrumpió el intercambio de una modificación. Revisa el estado y los eventos antes de decidir qué hacer. |

Valores de tiempo o argumentos no válidos pueden producir `ValueError`. El puente puede rechazar solicitudes que excedan la duración del proyecto. `AudatownError` expone `code`, `message`, `operation_id` y `retryable`.

## Consola y ejemplos

```powershell
python -m audatown --help
python -m audatown clock --seconds 5 --fps 30 --json
python -m audatown session
python -m audatown tracks
python -m audatown transport
python -m audatown events --after 0
python -m ejemplos.proyecto
python -m ejemplos.eventos
python -m ejemplos.escena
```

Con un proyecto abierto y permiso de transporte, las órdenes siguientes cambian la reproducción. Ejecútalas una a una. El bucle requiere un proyecto de más de cuatro segundos.

```powershell
python -m audatown stop
python -m audatown set-loop 2 4
python -m audatown play 2
python -m audatown pause
python -m audatown resume
python -m audatown stop
python -m audatown clear-loop
```

El lector de consola emite una lectura JSON por línea con `--json`. Los ejemplos se ejecutan desde la carpeta descomprimida. Para consultar otro descriptor, usa `python -m audatown --session "ruta\sesion.ac" session` o `python -m audatown clock --path "ruta\sesion.ac.clock"`.

## Límites de esta versión

El cliente requiere el puente de AudioControl 0.2.0 para Windows x64, ABI 0.1. La sesión corresponde al proyecto de la primera ventana. Esta biblioteca no añade métodos al editor. El catálogo no habilita la aplicación arbitraria de efectos, la edición de todos sus parámetros, la extracción de objetos ADM, la sincronización entre equipos ni todas las operaciones internas del editor. El transporte y el reloj son canales distintos. Las órdenes atraviesan la aplicación y su cola de eventos, sin garantía de ejecución en una muestra concreta.

## Servicios opcionales

La versión 0.3.0 añade `Audatown().controls()` para la [API ampliada del editor](../CONTROL.md). El proyecto solo se guarda cuando se solicita de forma explícita con `save(estado, destino)`.

## Edición y visores en 0.4.0

Usa `sessions()` y comprueba el identificador de proyecto. `Audatown.for_instance("estudio")` y `Clock.for_instance("estudio")` permiten elegir otra sesión que ya esté abierta. `client.capabilities()["services"]` indica qué extensiones ofrece el editor. `client.timeline_events()` devuelve un primer cursor. Lee el estado y pide los cambios posteriores con `client.timeline_events(cursor)`. Si aparece `reset`, vuelve a leerlo.

### Cambiar una voz conservando el tiempo

El ejemplo [dialogue.py](examples/dialogue.py) recibe dos pistas, los límites del destino y el inicio de la voz donante. Los índices son muestras absolutas a la frecuencia de cada pista. El final queda excluido. Ambas pistas necesitan la misma frecuencia y número de canales. Para una sustitución de dos segundos a 48 kHz, del segundo 1 al 3, con el audio del segundo 5 de la pista donante, usa este ejemplo con los identificadores reales de tu sesión.

```powershell
python .\examples\dialogue.py t_1 t_2 48000 144000 240000 --crossfade 240
```

Por defecto muestra las medidas y descarta el plan. Añade `--interactive` para poder aceptarlo y deshacerlo. Solo guarda cuando lo solicites desde el editor o con una llamada aparte. Si el tramo contiene música o ambiente, la sustitución afecta a todo el audio del tramo. La detección de voz identifica candidatos. El emparejamiento entre idiomas requiere una revisión o información externa.

```python
from audatown import Audatown

client = Audatown()
audio = client.audio()
state = audio.snapshot()
for row in state["tracks"]:
    print(row["id"], row["name"], row["rate"], row["channels"], row["start"], row["end"])
```

- `read_samples` e `iter_samples` leen PCM sin el procesamiento del mezclador. En un bloque puedes usar `analyze`, `silence_regions`, `detect_dialogue`, `compare`, `align` y `match_loudness`.
- `audio.transaction(state)` prepara una operación o un lote. `copy` copia, `cut` copia y silencia, `paste` sobrescribe y `replace_dialogue` conserva la duración con ajuste de sonoridad y fundidos opcionales. También admite `gain`, `normalize`, `fade`, `compressor`, `mix`, `silence`, `move_clip` y `duplicate_track`.
- Revisa `plan = tx.preview()`. Usa `audio.discard(plan)` para descartarlo o `change = audio.apply(plan)` tras aprobarlo. `audio.undo(change)` revierte el último lote si el historial sigue intacto. Los planes y el deshacer dirigido duran cinco minutos. No repitas una escritura ante una desconexión.
- Para visores con clave temporal, [follow_viewer.py](examples/follow_viewer.py) usa `Viewer.connect`. Las posiciones XYZ se reciben en `scene.objects`. [VIEWERS.md](../VIEWERS.md) explica ADM-OSC, Studio, SMPTE y la calibración. El reloj local no requiere WebSocket.
