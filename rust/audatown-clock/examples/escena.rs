// SPDX-License-Identifier: GPL-3.0-only
//! Engine-independent frame update. Replace the three example trajectories
//! with metadata evaluated at absolute project time in your own renderer.
use audatown_clock::{Clock, Position, Reading};
use std::time::{Duration, Instant};

#[derive(Default)]
struct Scene {
    previous: Option<Position>,
    xyz: [[f32; 3]; 3],
    visible: bool,
    reset_trails: bool,
}

impl Scene {
    fn update(&mut self, frame: Reading) {
        self.reset_trails = false;
        match frame {
            Reading::Cursor(p) | Reading::Output(p) => {
                self.reset_trails = self.previous.is_none_or(|last| p.discontinuous_from(last));
                let t = p.seconds();
                for (i, xyz) in self.xyz.iter_mut().enumerate() {
                    let phase = std::f64::consts::TAU * (t / (7.0 + i as f64) + i as f64 / 3.0);
                    *xyz = [
                        phase.cos() as f32,
                        phase.sin() as f32,
                        (0.5 + 0.4 * (t * 0.9 + i as f64).sin()) as f32,
                    ];
                }
                self.visible = true;
                self.previous = Some(p);
            }
            Reading::Gap | Reading::Busy => {} // Hold the most recent reliable pose.
            Reading::NoProject | Reading::Offline | Reading::Recording => {
                self.visible = false;
                self.previous = None;
            }
        }
    }
}

fn main() -> std::io::Result<()> {
    let mut clock = Clock::open_default()?;
    let mut scene = Scene::default();
    let end = Instant::now() + Duration::from_secs(5);
    while Instant::now() < end {
        // In the viewer, call update() once from the engine's frame callback.
        // Leave out the sleep and the console output.
        scene.update(clock.sample());
        if scene.visible {
            println!(
                "XYZ {:?}   reiniciar rastros = {}",
                scene.xyz, scene.reset_trails
            );
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use audatown_clock::{Segment, Transport};

    fn at(seconds: i64, epoch: u64) -> Reading {
        Reading::Output(Position {
            time_ns: seconds * 1_000_000_000,
            segment: Segment {
                session: 11,
                project: 12,
                stream: 13,
                epoch,
            },
            transport: Transport::Playing,
            sequence: 20 + epoch,
            flags: 3,
        })
    }

    #[test]
    fn same_time_reconstructs_every_object_after_a_loop() {
        let mut scene = Scene::default();
        scene.update(at(2, 1));
        let start = scene.xyz;
        scene.update(at(5, 1));
        assert_ne!(scene.xyz, start);
        assert!(!scene.reset_trails);
        scene.update(at(2, 2));
        assert_eq!(scene.xyz, start);
        assert!(scene.reset_trails);
    }

    #[test]
    fn hold_on_a_short_gap_hide_on_disconnect() {
        let mut scene = Scene::default();
        scene.update(at(3, 1));
        let last = scene.xyz;
        for reading in [Reading::Gap, Reading::Busy] {
            scene.update(reading);
            assert!(scene.visible);
            assert_eq!(scene.xyz, last);
        }
        scene.update(Reading::Offline);
        assert!(!scene.visible);
        scene.update(at(3, 1));
        assert!(scene.visible && scene.reset_trails);
    }
}
