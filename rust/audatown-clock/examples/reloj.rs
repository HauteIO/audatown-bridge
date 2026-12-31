// SPDX-License-Identifier: GPL-3.0-only
//! Console observer. Throttling and printing belong here, not in the reader.
use audatown_clock::{Clock, Position, Reading};
use std::io::{self, Write};
use std::time::{Duration, Instant};

fn main() -> io::Result<()> {
    let mut args = std::env::args_os().skip(1);
    let path = args.next();
    let seconds = args
        .next()
        .and_then(|v| v.to_str()?.parse::<u64>().ok())
        .unwrap_or(30)
        .clamp(1, 3600);
    let end = Instant::now() + Duration::from_secs(seconds);
    let mut clock: Option<Clock> = None;
    let mut previous: Option<Position> = None;
    let mut next_retry = Instant::now();
    let mut message = "Esperando a Audatown 4...".to_owned();
    println!("Reloj de Audatown 4 · solo lectura · Ctrl+C para terminar");
    while Instant::now() < end {
        if clock.is_none() && Instant::now() >= next_retry {
            // Console only. A 3D application should reconnect on a worker.
            let result = match &path {
                Some(p) => Clock::open(p),
                None => Clock::open_default(),
            };
            match result {
                Ok(reader) => clock = Some(reader),
                Err(e) => message = format!("Sin conexión. Abre Audatown y activa el reloj. {e}"),
            }
            next_retry = Instant::now() + Duration::from_secs(1);
        }
        if let Some(reader) = clock.as_mut() {
            let frame = reader.sample();
            match frame {
                Reading::Output(p) | Reading::Cursor(p) => {
                    let cut = previous.is_some_and(|last| p.discontinuous_from(last));
                    let state = match p.transport {
                        audatown_clock::Transport::Stopped => "Detenido",
                        audatown_clock::Transport::Paused => "En pausa",
                        audatown_clock::Transport::Playing => "Salida estimada",
                    };
                    message = format!(
                        "{state:16}  {:12.6} s   tramo {}   {}",
                        p.seconds(),
                        p.segment.epoch,
                        if cut { "salto" } else { "" }
                    );
                    previous = Some(p);
                }
                Reading::NoProject => {
                    previous = None;
                    message = "Abre audio en la primera ventana de Audatown.".into();
                }
                Reading::Recording => {
                    previous = None;
                    message = "Grabación. Sin reloj de reproducción.".into();
                }
                Reading::Busy | Reading::Gap => {
                    message = "Sin intervalo. Mantener el último fotograma.".into()
                }
                Reading::Offline => {
                    previous = None;
                    clock = None;
                    message = "Desconectado. Intentando reconectar...".into();
                }
            }
        }
        print!("\r{message:<90}");
        io::stdout().flush()?;
        std::thread::sleep(Duration::from_millis(100));
    }
    println!();
    Ok(())
}
