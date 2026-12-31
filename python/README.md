# Audatown 4 para Python

**Versión 0.4.0** · Windows x64 · Python 3.10 o posterior de 64 bits

Esta biblioteca sincroniza un visor con el reloj de reproducción de Audatown 4 y permite controlar el editor desde scripts. Incluye un lector opcional acelerado con Rust, un ejemplo de escena XYZ y una consola. Las funciones básicas utilizan la biblioteca estándar de Python. El lector funciona con la aplicación AudioControl y el servidor MCP cerrados.

## Novedades de 0.4.0

- `Audatown().capabilities()` indica los servicios disponibles. `sessions()` enumera las sesiones activas. `Audatown.for_instance("estudio")` selecciona una de ellas.
- `Clock` sigue leyendo el reloj local. `FrameRate` y `SyncProfile` calculan el fotograma y el código de tiempo. `Viewer.connect(url, clave)` recibe el reloj y los objetos por WebSocket, con permisos independientes.
- `Audatown().audio()` abre la edición por muestras con permiso **Edición y PCM**. Detén la reproducción y revisa cada plan antes de aplicarlo. La duración de cada sustitución se conserva.

Desde la raíz del repositorio, instala solo los extras que necesites. `python -m pip install ".\python[audio,viewer]"` incluye ambos. Consulta [las funciones y los ejemplos en español](REFERENCIA.md#edición-y-visores-en-040), [el protocolo de visores](../VIEWERS.md) y [los límites de edición](../AUDIO.md).

## Empieza en un minuto

1. Abre la carpeta `python` de este repositorio.
2. Abre la versión de **Audatown 4 con el puente AudioControl** y carga audio en la primera ventana. Si desactivaste el acceso local, elige el perfil de lectura o transporte en Preferencias → General. Se aplica al arrancar de nuevo el editor.
3. Haz doble clic en **`probar_escena.py`**. Pulsa reproducir en Audatown, mueve el cursor con la reproducción detenida y prueba una pausa. La escena muestra tres trayectorias de ejemplo. El botón *Probar sin audio* activa una simulación local. *Volver a Audatown* recupera el reloj real.
4. Si prefieres texto, abre **`probar_reloj.py`**. Muestra la posición durante 30 segundos. Ambos ejemplos son de solo lectura.

Puedes usar los archivos directamente con Python en PowerShell, desde la carpeta `python`.

```powershell
python probar_escena.py
python -m audatown clock --seconds 10
python -m audatown session
python -m ejemplos.proyecto
```

El ejemplo gráfico utiliza Tkinter. Si tu instalación de Python carece de Tkinter, el resto de la biblioteca y los ejemplos de consola funcionan igualmente.

## Instalar en tu propio proyecto

Con tu entorno de Python activo, instala desde la carpeta `python`. Para incluir el lector nativo opcional, ejecuta antes `..\tools\Build-PythonNative.ps1` con Rust para Windows x64.

```powershell
python -m pip install --no-deps .
python -m audatown --version
```

El nombre para `pip` es `audatown-control`. En tus scripts se importa como `audatown`. La versión distribuida se ha probado con Python 3.11 de 64 bits. Para el acceso en vivo necesitas el editor y el lector en la misma sesión de Windows, en el mismo ordenador.

## Seguir el reloj

```python
from audatown import Clock

with Clock() as reloj:
    print("Lector", reloj.backend)
    for f in reloj.frames(10, duration=5):
        if f.seconds is not None:
            print(f.state, f"{f.seconds:.6f} s")
        else:
            print(f.quality)
```

El iterador controla la cadencia y se reconecta si se reinicia Audatown. En un motor gráfico con su propio bucle, abre `Clock()` una sola vez. Usa **una lectura por fotograma** para todos los objetos y conserva el tiempo de proyecto como referencia absoluta. Consulta `f.time_ns` para trabajar en nanosegundos enteros. Una posición de `0` es válida.

## Controlar Audatown desde Python

```python
from audatown import Audatown, from_ns

proyecto = Audatown()
print(proyecto.session()["grants"])
for pista in proyecto.tracks():
    for clip in proyecto.clips(pista["trackId"]):
        print(pista["name"], clip["title"], from_ns(clip["startNs"]))
```

Este segundo ejemplo **cambia el transporte**. Pruébalo con un proyecto de más de tres segundos y permiso de transporte.

```python
import time
from audatown import Audatown, Clock

proyecto = Audatown()
with Clock() as reloj:
    proyecto.play(2.5)
    time.sleep(0.5)
    proyecto.pause()
    pausa = reloj.wait_for_cursor(state="paused")
    print("Posición en pausa", pausa.seconds)
```

Cada orden recibe una clave única y comprueba los permisos, la sesión y la revisión del proyecto. Las órdenes de transporte también comprueban el tramo del reloj. Por defecto esperan la confirmación del editor. El cambio de título puede abrir un diálogo local y devuelve una operación que puedes consultar con `proyecto.wait(id, timeout=60)`.

## Conectar una escena 3D

```python
from audatown import Clock, Scene, ScenePlayer

escena = Scene.load("ejemplos/escena.json")
visor = ScenePlayer(escena, repeat=True)
with Clock() as reloj:
    for lectura in reloj.frames(5, duration=4):
        pose = visor.update(lectura)
        if pose is not None:
            print(pose.points)
```

Cada elemento de `pose.points` contiene las coordenadas `(x, y, z)` del objeto correspondiente. Al saltar o volver al inicio del bucle, `pose.reset_trails` indica que debes reiniciar tus filtros visuales. Si hay un hueco breve en el reloj, `pose.held` identifica una pose conservada. Las trayectorias de muestra se repiten cada 16 segundos. Puedes sustituirlas por las de tu visor.

**El reloj aporta la posición temporal.** Para representar objetos Atmos reales, tu visor debe proporcionar las trayectorias o leer metadatos ADM de otra fuente. Esta versión del puente todavía no expone esas trayectorias.

## Elegir el lector

- `Clock()` carga el acelerador local `_scan.dll` si está disponible. Si no puede cargarlo, utiliza Python puro.
- `Clock(backend="python")` funciona sin el acelerador y sin instalar Rust.
- `Clock(backend="rust")` exige el acelerador. La DLL se carga en Python y solo examina una copia de los intervalos publicados. Se incluye el código fuente `audatown/_scan.rs`. El binario local no lleva firma digital.

## Controles avanzados

La [rama propuesta para Audatown](https://github.com/HauteIO/audatown/tree/feature/control-bridge) incluye `Audatown().controls()` y el servicio opcional de audio de la versión 0.4.0. El editor básico anterior (`6d761f3`) responde `UNSUPPORTED` a las llamadas de control de pistas. Puedes leer la mezcla y la vista temporal sin el servidor MCP.

```python
from audatown import Audatown

api = Audatown().controls()
estado = api.snapshot()
print(sorted(api.allowed))
for pista in estado["tracks"]:
    print(pista["id"], pista["name"], pista["mute"], pista["solo"])
```

Consulta la [guía del protocolo](../CONTROL.md) para vincular pistas, preparar cortes, deshacerlos y transferir CAF. Descarta los identificadores temporales al cambiar de proyecto. Conserva las claves persistentes en el documento de tu propia aplicación.

## Si no conecta

- **`offline`**. Abre la compilación con el puente AudioControl. Comprueba el perfil en Preferencias → General y vuelve a abrir el editor si lo cambiaste.
- **`no_project`**. Carga audio en la primera ventana autorizada.
- **`FORBIDDEN`**. Mira los permisos con `python -m audatown session`. El perfil de lectura permite seguir el reloj. El de transporte habilita los controles de reproducción y selección.
- **`STATE_MISMATCH`**. Para mover el cursor en reposo o editar el bucle, detén la reproducción primero. Para saltar mientras suena el audio, usa `play(segundos)`.
- **`PENDING`**. El cambio sigue sin confirmación. Consulta el identificador de operación antes de volver a actuar.

## Más información

En la carpeta completa encontrarás la [referencia de funciones](REFERENCIA.md), las [mediciones de la versión anterior](PRUEBAS.md), los ejemplos y el [código fuente](audatown/). El servidor MCP del editor puede trabajar a la vez que Python. Las modificaciones simultáneas pueden requerir volver a consultar el estado.

Código GPL-3.0-only. El transporte local se ha adaptado del cliente `clients/acwire.py` del SDK AudioControl 0.2.0 para Audatown v4.0.0-dev.1, ABI 0.1. Consulta `LICENSE` y los avisos de Rust en `native/`.
