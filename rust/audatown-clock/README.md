# Sincronizar un visor Rust con Audatown 4

`audatown-clock` 0.1.0 lee la línea de tiempo local de **Audatown v4.0.0-dev.1 con AudioControl** en Windows x64. Usa el reloj de memoria compartida de la ABI 0.1. El visor y el editor se ejecutan en el mismo PC y sesión de Windows. La compilación de Audatown debe incluir el puente de AudioControl.

## Probar el reloj

1. Abre esa versión de Audatown y carga audio en la primera ventana. Si desactivaste el acceso local, selecciona un perfil con reloj en Preferencias → General y reinicia el editor cuando hayas guardado tus cambios.
2. En esta carpeta, ejecuta `cargo run --locked --release --example reloj`. La consola se cierra a los 30 segundos. Puedes salir antes con Ctrl+C.
3. Pulsa reproducir en Audatown, pausa, mueve el cursor o repite una selección. La consola indica los segundos y el estado. Actualiza el texto diez veces por segundo para que se pueda leer. En tu visor puedes consultar una vez por fotograma.

El lector abre `%LOCALAPPDATA%\AudatownAudioControl\sesion.ac.clock`. Usa el descriptor de reloj de la sesión activa. Evita copiar ese archivo al proyecto o distribuirlo. El observador admite también `reloj.exe "ruta\sesion.ac.clock" 60` para escoger otra sesión y observarla 60 segundos.

## Añadirlo al visor

Coloca las carpetas `audatown-clock` y `mi-visor` al mismo nivel. Añade esta dependencia a la sección `[dependencies]` de `mi-visor/Cargo.toml`.

```toml
audatown-clock = { path = "../audatown-clock" }
```

Abre `Clock::open_default()?` una sola vez al conectar y conserva el lector en el estado del visor. Este ejemplo recibe una función de tu motor que coloca **todos** los objetos en el instante indicado, en segundos desde el principio del proyecto.

```rust
use audatown_clock::Clock;

fn actualizar(reloj: &mut Clock, colocar_objetos: impl FnOnce(f64)) {
    if let Some(posicion) = reloj.sample().position() {
        colocar_objetos(posicion.seconds());
    }
}
```

Llama a `actualizar` antes de preparar el fotograma. Por ejemplo, si el audio salta de 3 a 25 segundos, evalúa las trayectorias directamente en 25. Acumular el tiempo entre fotogramas introduce deriva y dificulta los saltos. Si tus metadatos están referidos al comienzo de un clip, resta su origen temporal y aplica los recortes que correspondan.

[El ejemplo de escena](examples/escena.rs) calcula tres trayectorias XYZ sintéticas e imprime sus coordenadas durante cinco segundos. Sustituye el cálculo de las órbitas por la consulta de tus curvas o metadatos ADM. Tu visor aporta esos datos y el dibujo 3D. El reloj aporta el tiempo.

## Comportamiento recomendado

| Resultado de `sample()` | Qué hacer en el visor |
|---|---|
| `Output(p)` | Evaluar la escena en `p.seconds()` o `p.time_ns`. La estimación de salida ya incluye la latencia comunicada por el dispositivo. |
| `Cursor(p)` | Mostrar el cursor del proyecto en pausa o detenido. |
| `Gap` o `Busy` | Conservar la última pose durante un hueco breve. Si persiste, indicar que falta el reloj. |
| `NoProject` o `Recording` | Ocultar la escena sincronizada. Esta versión se centra en la reproducción. |
| `Offline` | Descartar el lector y volver a abrirlo fuera del hilo de renderizado. [La consola](examples/reloj.rs) reintenta cada segundo. |

Al recibir una posición, usa `p.discontinuous_from(anterior)` para reiniciar rastros y suavizado tras un salto, una vuelta de bucle o un cambio de proyecto. Si necesitas compensar la demora de pantalla, mide primero cuánto tarda el fotograma en presentarse. Puedes consultar `sample_ahead(duracion)` con esa demora o `sample_at_qpc(ticks)` con el instante previsto en unidades absolutas de QueryPerformanceCounter. Si el reloj aún no cubre ese instante, devuelve `Gap` durante la reproducción. Empieza por `sample()`.

La lectura no solicita órdenes a Audatown. La IA puede usar el servidor MCP por separado. El visor puede funcionar con el servidor MCP y la aplicación 3D de demostración cerrados.

## Compilar y comprobar

En Windows x64, desde la carpeta que contiene este `Cargo.toml`, con Rust y las herramientas de compilación de MSVC disponibles, ejecuta los comandos que necesites. Cargo puede descargar `windows-sys` y `windows-link` la primera vez.

```powershell
cargo test --locked --all-targets
cargo run --locked --release --example reloj
cargo run --locked --release --example escena
```

### Mediciones locales

En una sesión aislada de Audatown con audio de prueba se midieron 100 000 lecturas consecutivas por frecuencia configurada, en modo `release`. El coste incluye consultar el reloj local. Quedan fuera el dibujo, la pantalla y la emisión física de sonido.

| Frecuencia | Mediana | Percentil 99 | Lecturas con posición en reproducción continua |
|---|---:|---:|---:|
| 44,1 kHz | 1,6 µs | 1,7 µs | 100 000 de 100 000 |
| 48 kHz | 1,7 µs | 2,1 µs | 100 000 de 100 000 |
| 96 kHz | 1,5 µs | 2,0 µs | 100 000 de 100 000 |

En pruebas independientes con 720 consultas a una cadencia objetivo de 240 Hz por caso y frecuencia, se detectaron cuatro vueltas de bucle y 720 posiciones de salida. Al saltar durante la reproducción se obtuvieron 708 posiciones de salida de 720. Las restantes 12 consultas ilustran por qué conviene retener la pose durante transiciones breves. También se comprobó la pausa, la reanudación, el cursor en 12,5 s y la desconexión. La sincronía física entre audio y pantalla sigue pendiente de calibración con el visor y el equipo de destino.

El código de este paquete utiliza GPL-3.0-only, igual que el SDK de referencia. Consulta [LICENSE](LICENSE) y la carpeta `licencias` para los avisos de terceros.
