// SPDX-License-Identifier: GPL-3.0-only
//! Rational picture rates. No floating point arithmetic or I/O on the frame path.
use crate::Position;

/// Picture rate and numbering convention. Drop-frame skips labels only.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct FrameRate {
    numerator: u32,
    denominator: u32,
    drop_frame: bool,
}

impl FrameRate {
    /// Use e.g. (24000, 1001, false) or (30000, 1001, true).
    pub const fn new(numerator: u32, denominator: u32, drop_frame: bool) -> Option<Self> {
        match (numerator, denominator, drop_frame) {
            (24 | 25 | 30 | 48 | 50 | 60, 1, false)
            | (24000, 1001, false)
            | (30000 | 60000, 1001, _) => Some(Self {
                numerator,
                denominator,
                drop_frame,
            }),
            _ => None,
        }
    }

    /// The frame containing this instant. Negative pre-roll has no frame.
    pub fn frame_at_ns(self, ns: i64) -> Option<u64> {
        let t = u128::try_from(ns).ok()?;
        Some((t * self.numerator as u128 / (1_000_000_000 * self.denominator as u128)) as u64)
    }

    /// First whole nanosecond belonging to this video frame.
    pub fn ns_at_frame(self, frame: u64) -> Option<i64> {
        let ns = u128::from(frame) * u128::from(self.denominator) * 1_000_000_000;
        i64::try_from(ns.div_ceil(u128::from(self.numerator))).ok()
    }

    /// Convert a clock sample to a frame, adding a signed constant media offset.
    pub fn project(self, position: Position, offset_ns: i64) -> Option<u64> {
        self.frame_at_ns(position.time_ns.checked_add(offset_ns)?)
    }

    /// Return hour, minute, second and picture fields, with 24-hour wrap.
    pub fn fields(self, frame: u64) -> [u8; 4] {
        let fps = u64::from(self.numerator.div_ceil(self.denominator));
        let drop = if self.drop_frame { fps / 15 } else { 0 };
        let first = fps * 60;
        let short = first - drop;
        let ten = first + 9 * short;
        let index = frame % (144 * ten);
        let rem = index % ten;
        let offset = if rem < first {
            0
        } else {
            1 + (rem - first) / short
        };
        let label = index + (index / ten * 9 + offset) * drop;
        let seconds = label / fps;
        [
            (seconds / 3600) as u8,
            (seconds / 60 % 60) as u8,
            (seconds % 60) as u8,
            (label % fps) as u8,
        ]
    }

    /// Format outside a latency-sensitive loop, or use fields() for stack-only data.
    pub fn timecode(self, frame: u64) -> String {
        let [h, m, s, f] = self.fields(frame);
        let sep = if self.drop_frame { ';' } else { ':' };
        format!("{h:02}:{m:02}:{s:02}{sep}{f:02}")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exact_boundaries_and_pre_roll() {
        for (num, den) in [
            (24000, 1001),
            (30000, 1001),
            (60000, 1001),
            (24, 1),
            (25, 1),
            (30, 1),
            (48, 1),
            (50, 1),
            (60, 1),
        ] {
            let rate = FrameRate::new(num, den, false).unwrap();
            assert_eq!(rate.frame_at_ns(-1), None);
            assert_eq!(rate.ns_at_frame(u64::MAX), None);
            for k in [1, 123, 17982, 6_000_001, 1_000_000_001] {
                let t = rate.ns_at_frame(k).unwrap();
                assert_eq!(rate.frame_at_ns(t), Some(k));
                assert_eq!(rate.frame_at_ns(t - 1), Some(k - 1));
            }
        }
        assert!(FrameRate::new(24000, 1001, true).is_none());
    }

    #[test]
    fn drop_frame_boundaries() {
        let rate = FrameRate::new(30000, 1001, true).unwrap();
        assert_eq!(rate.timecode(1799), "00:00:59;29");
        assert_eq!(rate.timecode(1800), "00:01:00;02");
        assert_eq!(rate.timecode(17982), "00:10:00;00");
        assert_eq!(rate.timecode(2589408), "00:00:00;00");
        let fast = FrameRate::new(60000, 1001, true).unwrap();
        assert_eq!(fast.timecode(3600), "00:01:00;04");
        assert_eq!(fast.timecode(35964), "00:10:00;00");
    }
}
