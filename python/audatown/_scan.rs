// SPDX-License-Identifier: GPL-3.0-only
//! Acelerador de la búsqueda en la ABI AudioControl 0.1. Solo examina una
//! copia inmutable. No abre sesiones, archivos ni conexiones con Audatown.
use std::slice;

const COUNT: usize = 256;
const SLOT: usize = 144;
const HEADER: usize = 64;
const SIZE: usize = HEADER + COUNT * SLOT;

fn word(b: &[u8], i: usize) -> u32 {
    u32::from_le_bytes(b[i..i + 4].try_into().unwrap())
}
fn wide(b: &[u8], i: usize) -> u64 {
    u64::from_le_bytes(b[i..i + 8].try_into().unwrap())
}

/// Returns a slot index, -1 if unavailable or -2 if invalid.
///
/// # Safety
/// Caller must hold a readable, immutable buffer of len bytes for this call.
/// No reference outlives the function.
#[no_mangle]
pub unsafe extern "C" fn audatown_scan_01(
    ptr: *const u8,
    len: usize,
    n: u32,
    next: u32,
    session: u64,
    project: u64,
    frequency: u64,
    target: i64,
) -> i32 {
    if ptr.is_null() || len != SIZE || n as usize > COUNT || next as usize >= COUNT {
        return -2;
    }
    // SAFETY: ctypes keeps a Python bytes object of exactly SIZE bytes alive.
    let bytes = unsafe { slice::from_raw_parts(ptr, SIZE) };
    let (mut cursor, mut chosen, mut latest) = (-1, -1, 0);
    for age in 0..n as usize {
        let index = (next as usize + COUNT - 1 - age) % COUNT;
        let offset = HEADER + index * SLOT;
        let r = &bytes[offset..offset + SLOT];
        let flags = word(r, 4);
        let state = word(r, 136);
        let start = wide(r, 48) as i64;
        if word(r, 0) != SLOT as u32
            || wide(r, 8) != session
            || wide(r, 16) != project
            || wide(r, 64) != frequency
            || wide(r, 32) == 0
            || state > 4
            || start <= 0
            || !f64::from_bits(wide(r, 112)).is_finite()
        {
            return -2;
        }
        if flags & 1 == 0 {
            break;
        }
        if flags & 2 == 0 {
            if cursor == -1 {
                cursor = index as i32;
            }
            if state != 1 && start <= target {
                break;
            }
        } else {
            let device_rate = f64::from_bits(wide(r, 120));
            let end = wide(r, 56) as i64;
            if state == 1
                && word(r, 140) > 0
                && device_rate.is_finite()
                && device_rate > 0.0
                && latest < start
                && start <= target
                && target < end
            {
                chosen = index as i32;
                latest = start;
            }
        }
    }
    if chosen >= 0 {
        chosen
    } else {
        cursor
    }
}
