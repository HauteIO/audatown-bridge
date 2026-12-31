// SPDX-License-Identifier: GPL-3.0-only
//! Read-only consumer of the AudioControl 0.1 clock ABI, as used in Audatown 4.
//! Open once outside the frame loop. Sample once per frame, then use the same
//! project timestamp to evaluate every object in your scene.
#![deny(unsafe_op_in_unsafe_fn)]
#![warn(missing_docs)]

#[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
compile_error!("audatown-clock needs Windows x64 and the AudioControl 0.1 clock ABI");

mod timecode;
pub use timecode::FrameRate;
mod timeline;
mod win;
use std::{
    io,
    path::{Path, PathBuf},
    time::Duration,
};

/// Current transport state with a usable project position.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Transport {
    /// The editor is idle. Use the cursor.
    Stopped,
    /// An actual output interval covers the requested presentation instant.
    Playing,
    /// Playback is paused. Use the cursor.
    Paused,
}

/// Identity of a continuous portion of the timeline.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash)]
pub struct Segment {
    /// Changes when Audatown is restarted.
    pub session: u64,
    /// Current project identity.
    pub project: u64,
    /// Audio stream generation.
    pub stream: u64,
    /// Transport/discontinuity counter, not a time value.
    pub epoch: u64,
}

/// All objects in one rendered frame should share the same position.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Position {
    /// Absolute project time. Resolution of the field does not imply physical accuracy.
    pub time_ns: i64,
    /// Compare to the previous frame before smoothing.
    pub segment: Segment,
    /// Transport state at the returned position.
    pub transport: Transport,
    /// Published sample sequence, not a frame number.
    pub sequence: u64,
    /// AudioControl interval flags, see ac_abi_01.h.
    pub flags: u32,
}
impl Position {
    /// Absolute project time in seconds.
    pub fn seconds(self) -> f64 {
        self.time_ns as f64 / 1e9
    }
    /// Reset filters/trails on transport changes, a new interval flagged as
    /// discontinuous, or a backwards jump. A repeated sample is not a new cut.
    pub fn discontinuous_from(self, previous: Self) -> bool {
        self.segment != previous.segment
            || self.transport != previous.transport
            || self.time_ns < previous.time_ns
            || (self.sequence != previous.sequence && self.flags & (0x08 | 0x10) != 0)
    }
}

/// A missing position must not be interpreted as zero seconds.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Reading {
    /// Time interpolated within an estimated output interval.
    Output(Position),
    /// Cursor while stopped or paused.
    Cursor(Position),
    /// No output interval covers the requested instant. Keep the last pose.
    Gap,
    /// Writer busy. Skip this update instead of blocking the renderer.
    Busy,
    /// The editor is alive but has no controlled project.
    NoProject,
    /// Recording is not a supported playback timeline.
    Recording,
    /// Invalid or expired mapping. Reopen off the rendering thread.
    Offline,
}
impl Reading {
    /// Return playable output or a stationary cursor, if available.
    pub fn position(self) -> Option<Position> {
        match self {
            Self::Output(p) | Self::Cursor(p) => Some(p),
            _ => None,
        }
    }
}

/// A single read-only connection. No MCP, socket, Python or command channel.
pub struct Clock {
    source: win::Mapping,
    bytes: Box<[u8; timeline::MAP_SIZE]>,
    session: u64,
    hz: i64,
    cached: bool,
    contentions: u64,
}
impl Clock {
    /// Connect using the default Windows per-user clock descriptor.
    pub fn open_default() -> io::Result<Self> {
        let home = std::env::var_os("LOCALAPPDATA")
            .filter(|p| !p.is_empty())
            .ok_or_else(|| {
                io::Error::new(io::ErrorKind::NotFound, "LOCALAPPDATA no está definido")
            })?;
        Self::open(
            PathBuf::from(home)
                .join("AudatownAudioControl")
                .join("sesion.ac.clock"),
        )
    }
    /// Connect to a particular .clock descriptor, for example an isolated test session.
    pub fn open(path: impl AsRef<Path>) -> io::Result<Self> {
        let (source, session, hz) = win::Mapping::open(path.as_ref())?;
        Ok(Self {
            source,
            session,
            hz,
            bytes: Box::new([0; timeline::MAP_SIZE]),
            cached: false,
            contentions: 0,
        })
    }
    /// Read at the current Windows performance counter value.
    pub fn sample(&mut self) -> Reading {
        self.read(None, 0)
    }
    /// Sample at an absolute Windows QueryPerformanceCounter deadline.
    pub fn sample_at_qpc(&mut self, ticks: i64) -> Reading {
        self.read(Some(ticks), 0)
    }
    /// Sample for an upcoming presentation deadline. Returns Gap if the
    /// requested output has not been published yet. Never extrapolates.
    pub fn sample_ahead(&mut self, lead: Duration) -> Reading {
        let Some(ticks) = lead
            .as_nanos()
            .checked_mul(self.hz as u128)
            .and_then(|v| v.checked_add(500_000_000))
            .and_then(|v| i64::try_from(v / 1_000_000_000).ok())
        else {
            return Reading::Gap;
        };
        self.read(None, ticks)
    }
    /// Apply a measured signed display lead, bounded to one second in either direction.
    /// No prediction outside an actual published output interval.
    pub fn sample_calibrated(&mut self, lead_ns: i64) -> Reading {
        if lead_ns.unsigned_abs() > 1_000_000_000 {
            return Reading::Gap;
        }
        let scaled = i128::from(lead_ns) * i128::from(self.hz);
        let ticks = (scaled + scaled.signum() * 500_000_000) / 1_000_000_000;
        self.read(None, ticks as i64)
    }
    /// Local QPC ticks per second for renderer integrations.
    pub fn ticks_per_second(&self) -> i64 {
        self.hz
    }
    /// Number of attempts where the writer was busy.
    pub fn contentions(&self) -> u64 {
        self.contentions
    }
    fn read(&mut self, target: Option<i64>, lead: i64) -> Reading {
        match self.source.snapshot(&mut self.bytes) {
            Ok(true) => self.cached = true,
            Ok(false) => {
                self.contentions = self.contentions.saturating_add(1);
                if !self.cached {
                    return Reading::Busy;
                }
            }
            Err(()) => {
                self.cached = false;
                return Reading::Offline;
            }
        }
        let now = win::now();
        let Some(when) = target.or_else(|| now.checked_add(lead)) else {
            return Reading::Gap;
        };
        let result = timeline::decode(&self.bytes, self.session, self.hz, now, when);
        if result == Reading::Offline {
            self.cached = false;
        }
        result
    }
}
