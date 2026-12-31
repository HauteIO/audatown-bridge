> Registro histórico de la versión 0.2.0. Las pruebas actuales están en [tests](tests/) y [tests del puente](../tests/).

# Mediciones y verificación

[Inicio rápido](README.md) · [Referencia](REFERENCIA.md)

Se usó Audatown v4.0.0-dev.1 con AudioControl 0.2.0, Windows x64 y Python 3.11.4. Las órdenes de prueba se dirigieron a sesiones aisladas con un WAV silencioso de 45 segundos, perfiles temporales e identificadores de proceso comprobados. El dispositivo de salida informó de 48 kHz en los tres proyectos.

## Coste de lectura con reproducción continua

Se instaló el wheel sin Internet en un entorno limpio de Python y se midió `Clock.sample()` con `perf_counter_ns()`. Cada fila resume 100 000 lecturas consecutivas con aceleración y 2 000 en Python puro. Los tiempos se expresan en microsegundos por consulta. El percentil 99 es el tiempo que no superó el 99 % de las consultas.

| Proyecto | Mediana acelerada | P99 acelerado | Mediana Python puro | Lecturas aceleradas con posición |
|---|---:|---:|---:|---:|
| 44,1 kHz | 7,9 µs | 22,6 µs | 155,2 µs | 100 000 de 100 000 |
| 48 kHz | 7,9 µs | 13,0 µs | 129,4 µs | 100 000 de 100 000 |
| 96 kHz | 7,7 µs | 13,2 µs | 124,1 µs | 100 000 de 100 000 |

Las versiones de Python y Rust devolvieron resultados idénticos al evaluar los mismos 1 800 pares de instantánea e instante objetivo. Hubo 43 a 47 intentos por cada 100 000 lecturas aceleradas en los que el escritor ocupaba el mapa. El lector utilizó una copia que aún cubría el instante de salida.

## Ejemplo práctico a 240 consultas por segundo

En otra prueba a 48 kHz se dejaron pausas entre las consultas para reproducir la cadencia de un visor. Se midió cada llamada sin incluir el tiempo de espera del bucle. Cargar la CPU, el planificador y el intervalo entre llamadas afectan al coste. Estas cifras son mediciones locales, sin garantía de tiempo real.

| Lector | Adelanto solicitado | Posiciones disponibles en 2 s | Mediana por lectura |
|---|---:|---:|---:|
| Acelerado | 0 ms | 480 de 480 | 28,6 µs |
| Acelerado | 5 ms | 480 de 480 | 30,7 µs |
| Acelerado | 12 ms | 480 de 480 | 29,9 µs |
| Acelerado | 25 ms | 279 de 480 | 29,2 µs |
| Python puro | 0 ms | 480 de 480 | 194,2 µs |

Empieza con el ajuste a 0 ms. El adelanto de 25 ms excedió los datos publicados en 201 de las 480 consultas. **El coste de lectura no indica el desfase físico entre audio y pantalla**. La sincronía final depende del dispositivo, la cola de presentación y el monitor.

Para medir tu instalación, abre un proyecto, inicia una reproducción suficientemente larga y ejecuta estos comandos desde la carpeta descomprimida. Solo leen el reloj.

```powershell
python -m ejemplos.medir --fps 240 --seconds 5
python -m ejemplos.medir --fps 240 --seconds 5 --lead-ms 5
python -m ejemplos.medir --fps 240 --seconds 5 --backend python
```

### Escena XYZ

Se repitieron las tres trayectorias sintéticas del ejemplo hasta construir 128 objetos. En 480 actualizaciones a 240 Hz, `ScenePlayer.update()` tardó una mediana de 72,45 µs por fotograma y un P99 de 141,3 µs. Esta medición cubre el cálculo de las coordenadas de los 128 objetos. Excluye la lectura de reloj, la carga de metadatos, la GPU y la pantalla. Las trayectorias son de prueba y no proceden de una obra Atmos.

## Saltos y bucles

Se probaron 720 consultas con cadencia objetivo de 240 Hz en cada caso. Durante el salto se pidió reproducir desde 25 s cuando la posición anterior aún era menor de 10 s. En los huecos se conservó la última pose. No se generaron poses ficticias entre 12 y 24 s.

| Proyecto | Lecturas con posición en el salto | Poses retenidas | Posiciones dentro del bucle | Vueltas detectadas |
|---|---:|---:|---:|---:|
| 44,1 kHz | 707 de 720 | 13 | 720 de 720 | 4 |
| 48 kHz | 709 de 720 | 11 | 720 de 720 | 4 |
| 96 kHz | 707 de 720 | 13 | 720 de 720 | 4 |

Tras pausar, el valor final del cursor avanzó entre 30 y 40 ms de tiempo de proyecto respecto al primer valor leído en pausa en estas pruebas. La posición publicada por el SDK mostró el mismo comportamiento en una comprobación independiente. `wait_for_cursor(state="paused")` espera que el valor se estabilice. Para el dibujo en directo, usa `sample()`.

## Integración y permisos

- Se comprobaron los perfiles de lectura, transporte y edición. En lectura, cuatro intentos de cambio devolvieron `FORBIDDEN`. En edición se probó la operación de título con el mismo título para evitar modificar contenido. Un cambio efectivo sigue requiriendo confirmación dentro del editor.
- El SDK de MCP ejercitó las 16 herramientas de AudioControl en una sesión de prueba de 48 kHz mientras el lector Python tomaba datos. Se observó reproducción simultánea.
- Se comprobó el listado paginado de 81 efectos y 504 descriptores de órdenes en la instalación de prueba. El número local puede variar. El catálogo no otorga permisos de ejecución.
- Se verificaron la conexión del lector al abrir el editor, la pérdida de conexión al cerrarlo, el uso de una copia independiente del descriptor `.clock` sin archivo de control adyacente, 40 consultas concurrentes y la salida de consola en JSON.
- El ejemplo visual se probó con Tkinter, en modo simulado, con cursor detenido y durante reproducción y pausa. Se comprobaron los cambios de estado y los límites del lienzo. No se midió la frecuencia física de refresco.

## Repetir las pruebas unitarias

Las 33 pruebas de la carpeta `tests` emplean datos sintéticos, rutas temporales y un cliente simulado. No envían acciones a tu proyecto.

```powershell
python -m unittest discover -s tests -v
```

## Reconstruir el acelerador opcional

Para desarrollar el acelerador en Windows x64 se usó Rust con el destino MSVC. El archivo `audatown/_scan.rs` compila sin dependencias externas de Cargo. El siguiente comando genera una copia separada para desarrollo.

```powershell
New-Item -ItemType Directory -Force .\compilacion
rustc .\audatown\_scan.rs --crate-name audatown_scan --edition 2021 --target x86_64-pc-windows-msvc --crate-type cdylib -C opt-level=3 -C panic=abort -C strip=symbols --out-dir .\compilacion
```

La DLL generada se llama `audatown_scan.dll`. Para probar una nueva compilación, coloca una copia con el nombre `_scan.dll` junto a `audatown/clock.py` en tu copia de desarrollo y ejecuta las pruebas. Con `Clock(backend="python")` puedes prescindir de la DLL. Para generar otro wheel con la configuración del proyecto utiliza `python -m pip wheel --no-deps .` en un entorno de desarrollo con setuptools 77 o posterior.
