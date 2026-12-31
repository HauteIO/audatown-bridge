// SPDX-License-Identifier: GPL-3.0-only
// Windows x64, AudioControl ABI 0.1. Byte offsets follow ac_abi_01.h.
// All reads are from an owned, fixed-size snapshot; no packed-struct references.
use super::{Position, Reading, Segment, Transport};
const HEADER: usize = 64;
const SLOT: usize = 144;
const CAP: usize = 256;
pub(super) const MAP_SIZE: usize = HEADER + CAP * SLOT;
fn u32le(b: &[u8], i: usize) -> u32 {
    u32::from_le_bytes(b[i..i + 4].try_into().unwrap())
}
fn u64le(b: &[u8], i: usize) -> u64 {
    u64::from_le_bytes(b[i..i + 8].try_into().unwrap())
}
fn i64le(b: &[u8], i: usize) -> i64 {
    i64::from_le_bytes(b[i..i + 8].try_into().unwrap())
}

fn point(r: &[u8], time_ns: i64, transport: Transport) -> Position {
    Position {
        time_ns,
        transport,
        sequence: u64le(r, 32),
        flags: u32le(r, 4),
        segment: Segment {
            session: u64le(r, 8),
            project: u64le(r, 16),
            stream: u64le(r, 24),
            epoch: u64le(r, 40),
        },
    }
}

// Weighted mean rounded to the closest ns. Both weights are nonnegative,
// their sum fits i64 and the weighted sum fits i128 even for signed endpoints.
fn interpolate(a: i64, b: i64, elapsed: i64, span: i64) -> i64 {
    let top = (a as i128) * ((span - elapsed) as i128) + (b as i128) * (elapsed as i128);
    let span = span as i128;
    ((top + top.signum() * (span / 2)) / span) as i64
}

pub(super) fn decode(buf: &[u8; MAP_SIZE], sid: u64, hz: i64, now: i64, target: i64) -> Reading {
    let n = u32le(buf, 20) as usize;
    let next = u32le(buf, 24) as usize;
    let project = u64le(buf, 40);
    let beat = i64le(buf, 48);
    if &buf[..8] != b"ACM1\x00\x00\x01\x00"
        || u32le(buf, 8) != HEADER as u32
        || u32le(buf, 12) != SLOT as u32
        || u32le(buf, 16) != CAP as u32
        || n > CAP
        || next >= CAP
        || u32le(buf, 28) & 1 == 0
        || u64le(buf, 32) != sid
        || sid == 0
        || i64le(buf, 56) != hz
        || hz <= 0
        || beat <= 0
        || now < beat
        || now - beat > hz / 4
    {
        return Reading::Offline;
    }
    if project == 0 || n == 0 {
        return Reading::NoProject;
    }
    if target <= 0 {
        return Reading::Gap;
    }
    let mut cursor = None;
    let mut chosen = None;
    let mut newest_start = 0;
    for age in 0..n {
        let at = HEADER + ((next + CAP - 1 - age) % CAP) * SLOT;
        let r = &buf[at..at + SLOT];
        let flags = u32le(r, 4);
        let state = u32le(r, 136);
        let start = i64le(r, 48);
        if u32le(r, 0) != SLOT as u32
            || u64le(r, 8) != sid
            || u64le(r, 16) != project
            || i64le(r, 64) != hz
            || u64le(r, 32) == 0
            || state > 4
            || start <= 0
        {
            return Reading::Offline;
        }
        if flags & 1 == 0 {
            break;
        }
        if flags & 2 == 0 {
            cursor.get_or_insert(r);
            if state != 1 && start <= target {
                break;
            }
            continue;
        }
        let end = i64le(r, 56);
        let rate = f64::from_bits(u64le(r, 120));
        if state == 1
            && u32le(r, 140) > 0
            && rate.is_finite()
            && rate > 0.0
            && start <= target
            && target < end
            && start > newest_start
        {
            chosen = Some(r);
            newest_start = start;
        }
    }
    if let Some(r) = chosen {
        let time = interpolate(
            i64le(r, 72),
            i64le(r, 80),
            target - newest_start,
            i64le(r, 56) - newest_start,
        );
        return Reading::Output(point(r, time, Transport::Playing));
    }
    let Some(r) = cursor else {
        return Reading::Gap;
    };
    let mark = i64le(r, 48);
    if mark > now || now - mark > hz / 4 {
        return Reading::Gap;
    }
    let state = match u32le(r, 136) {
        0 => Transport::Stopped,
        2 => Transport::Paused,
        3 => return Reading::Recording,
        _ => return Reading::Gap,
    };
    Reading::Cursor(point(r, i64le(r, 72), state))
}

#[cfg(test)]
mod tests;
