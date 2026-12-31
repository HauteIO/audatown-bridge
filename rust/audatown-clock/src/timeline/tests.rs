// SPDX-License-Identifier: GPL-3.0-only
use super::*;

fn set32(b: &mut [u8], i: usize, x: u32) {
    b[i..i + 4].copy_from_slice(&x.to_le_bytes());
}
fn set64(b: &mut [u8], i: usize, x: i64) {
    b[i..i + 8].copy_from_slice(&x.to_le_bytes());
}
fn one() -> [u8; MAP_SIZE] {
    let mut buf = [0; MAP_SIZE];
    buf[..8].copy_from_slice(b"ACM1\x00\x00\x01\x00");
    for (i, v) in [(8, 64), (12, 144), (16, 256), (20, 1), (24, 1), (28, 1)] {
        set32(&mut buf, i, v);
    }
    for (i, v) in [(32, 3), (40, 7), (48, 1000), (56, 1000)] {
        set64(&mut buf, i, v);
    }
    let r = &mut buf[HEADER..][..SLOT];
    for (i, v) in [(0, 144), (4, 3), (136, 1), (140, 480)] {
        set32(r, i, v);
    }
    for (i, v) in [
        (8, 3),
        (16, 7),
        (24, 2),
        (32, 6),
        (40, 9),
        (48, 990),
        (56, 1010),
        (64, 1000),
        (72, 100_000_000),
        (80, 120_000_000),
        (120, 48000_f64.to_bits() as i64),
    ] {
        set64(r, i, v);
    }
    buf
}
fn read(b: &[u8; MAP_SIZE], target: i64) -> Reading {
    decode(b, 3, 1000, 1000, target)
}

#[test]
fn half_open_and_no_extrapolation() {
    let b = one();
    assert_eq!(read(&b, 989), Reading::Gap);
    assert_eq!(read(&b, 990).position().unwrap().time_ns, 100_000_000);
    assert_eq!(read(&b, 1000).position().unwrap().time_ns, 110_000_000);
    assert_eq!(read(&b, 1010), Reading::Gap);
}
#[test]
fn cursor_cannot_impersonate_playback() {
    let mut b = one();
    set32(&mut b, HEADER + 4, 1);
    assert_eq!(read(&b, 1000), Reading::Gap);
    for state in [0, 2] {
        set32(&mut b, HEADER + 136, state);
        assert!(matches!(read(&b, 1000), Reading::Cursor(_)));
        assert_eq!(read(&b, 1000).position().unwrap().time_ns, 100_000_000);
    }
    set32(&mut b, HEADER + 136, 3);
    assert_eq!(read(&b, 1000), Reading::Recording);
}
#[test]
fn torn_stale_or_wrong_mapping() {
    for (i, v) in [
        (0, 0),
        (4, 0),
        (8, 0),
        (12, 143),
        (16, 257),
        (20, 257),
        (24, 256),
        (28, 0),
        (32, 4),
        (48, 749),
        (48, 1001),
        (56, 44100),
        (HEADER, 143),
        (HEADER + 8, 4),
        (HEADER + 16, 6),
        (HEADER + 32, 0),
        (HEADER + 136, 7),
    ] {
        let mut b = one();
        set32(&mut b, i, v);
        assert_eq!(read(&b, 1000), Reading::Offline, "offset {i}");
    }
    let mut b = one();
    set64(&mut b, 40, 0);
    assert_eq!(read(&b, 1000), Reading::NoProject);
}
#[test]
fn seek_overlap_and_loop_wrap() {
    let mut b = one();
    let prev = read(&b, 1000).position().unwrap();
    // Entry 255 precedes entry 0 when next = 1.
    b.copy_within(HEADER..HEADER + SLOT, HEADER + 255 * SLOT);
    set32(&mut b, 20, 2);
    set64(&mut b, HEADER + 48, 1000);
    set64(&mut b, HEADER + 72, 0);
    set64(&mut b, HEADER + 80, 10_000_000);
    set64(&mut b, HEADER + 32, 7);
    set64(&mut b, HEADER + 40, 10);
    set32(&mut b, HEADER + 4, 3 | 8 | 4);
    assert_eq!(read(&b, 999).position().unwrap().time_ns, 109_000_000);
    let next = read(&b, 1000).position().unwrap();
    assert_eq!(next.time_ns, 0);
    assert!(next.discontinuous_from(prev));
    assert!(!next.discontinuous_from(next));
}
#[test]
fn no_interpolation_over_a_gap_or_corrupt_rate() {
    let mut b = one();
    set64(&mut b, HEADER + 120, f64::NAN.to_bits() as i64);
    assert_eq!(read(&b, 1000), Reading::Gap);
    set64(&mut b, HEADER + 120, 48000_f64.to_bits() as i64);
    set32(&mut b, HEADER + 4, 0);
    assert_eq!(read(&b, 1000), Reading::Gap);
}
#[test]
fn signed_rounding_and_long_projects() {
    assert_eq!(interpolate(-2, -1, 1, 2), -2);
    assert_eq!(interpolate(1, 2, 1, 2), 2);
    assert_eq!(interpolate(i64::MAX, i64::MIN, 0, i64::MAX), i64::MAX);
    assert_eq!(interpolate(i64::MAX, i64::MIN, 1, 2), -1);
    assert_eq!(interpolate(i64::MIN, i64::MIN, 9, 10), i64::MIN);
}
