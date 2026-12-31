// SPDX-License-Identifier: GPL-3.0-only
//! Windows interface. No access to the command pipe or the control token.
use crate::timeline::MAP_SIZE;
use std::{
    fs::File,
    io::{self, Read},
    path::Path,
    ptr,
};
use windows_sys::Win32::{
    Foundation::{CloseHandle, LocalFree, HANDLE, WAIT_ABANDONED, WAIT_OBJECT_0, WAIT_TIMEOUT},
    Security::Cryptography::{CryptUnprotectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB},
    System::{
        Memory::{
            MapViewOfFile, OpenFileMappingW, UnmapViewOfFile, FILE_MAP_READ,
            MEMORY_MAPPED_VIEW_ADDRESS,
        },
        Performance::{QueryPerformanceCounter, QueryPerformanceFrequency},
        Threading::{
            OpenMutexW, ReleaseMutex, WaitForSingleObject, MUTEX_MODIFY_STATE,
            SYNCHRONIZATION_SYNCHRONIZE,
        },
    },
};

fn bad_descriptor() -> io::Error {
    io::Error::new(
        io::ErrorKind::InvalidData,
        "Descriptor de reloj ACR1 no válido",
    )
}

// Exactly one DPAPI payload. The clock descriptor has no command credential.
fn descriptor(path: &Path) -> io::Result<(u64, String)> {
    let mut bytes = Vec::new();
    File::open(path)?.take(4097).read_to_end(&mut bytes)?;
    if !(5..=4096).contains(&bytes.len()) || !bytes.starts_with(b"ACR1") {
        return Err(bad_descriptor());
    }
    let input = CRYPT_INTEGER_BLOB {
        cbData: (bytes.len() - 4) as u32,
        pbData: bytes[4..].as_mut_ptr(),
    };
    let mut out = CRYPT_INTEGER_BLOB {
        cbData: 0,
        pbData: ptr::null_mut(),
    };
    // SAFETY: bytes remains alive during the call. No entropy, UI or description.
    if unsafe {
        CryptUnprotectData(
            &input,
            ptr::null_mut(),
            ptr::null(),
            ptr::null(),
            ptr::null(),
            CRYPTPROTECT_UI_FORBIDDEN,
            &mut out,
        )
    } == 0
    {
        return Err(io::Error::last_os_error());
    }
    let mut plain = [0u8; 44];
    let valid = out.cbData as usize == plain.len() && !out.pbData.is_null();
    // SAFETY: on success DPAPI owns a LocalAlloc result of cbData bytes. Copy
    // only the documented 44-byte layout, then release the allocation once.
    unsafe {
        if valid {
            ptr::copy_nonoverlapping(out.pbData, plain.as_mut_ptr(), plain.len());
        }
        if !out.pbData.is_null() {
            LocalFree(out.pbData.cast());
        }
    }
    let sid = u64::from_le_bytes(plain[..8].try_into().unwrap());
    if !valid
        || sid == 0
        || plain[8..12] == [0u8; 4]
        || !plain[12..]
            .iter()
            .all(|b| matches!(b,b'0'..=b'9'|b'a'..=b'f'))
    {
        return Err(bad_descriptor());
    }
    Ok((
        sid,
        String::from_utf8(plain[12..].to_vec()).map_err(|_| bad_descriptor())?,
    ))
}

struct Owned(HANDLE);
impl Owned {
    fn new(h: HANDLE) -> io::Result<Self> {
        if h.is_null() {
            Err(io::Error::last_os_error())
        } else {
            Ok(Self(h))
        }
    }
}
impl Drop for Owned {
    fn drop(&mut self) {
        // SAFETY: Owned is non-cloneable and constructed from a successful open.
        unsafe {
            CloseHandle(self.0);
        }
    }
}

pub(super) struct Mapping {
    _handle: Owned,
    mutex: Owned,
    view: MEMORY_MAPPED_VIEW_ADDRESS,
}
// SAFETY: these handles and the view are process-scoped. The mutex is only
// acquired and released within one &mut call, on the same thread. No method
// exposes the pointer or a borrow into the mapped memory.
unsafe impl Send for Mapping {}
unsafe impl Sync for Mapping {}

impl Drop for Mapping {
    fn drop(&mut self) {
        // SAFETY: this structure owns one live view. Handles drop afterwards.
        unsafe {
            UnmapViewOfFile(self.view);
        }
    }
}

impl Mapping {
    pub(super) fn open(path: &Path) -> io::Result<(Self, u64, i64)> {
        let (sid, channel) = descriptor(path)?;
        let name = |suffix: &str| {
            format!(r"Local\AudioControl.{channel}.{suffix}")
                .encode_utf16()
                .chain(std::iter::once(0))
                .collect::<Vec<_>>()
        };
        let map_name = name("clock");
        let lock_name = name("lock");
        let mut hz = 0;
        // SAFETY: valid output pointer and live NUL-terminated UTF-16 names.
        // Open existing objects only. The view requests exactly MAP_SIZE bytes.
        unsafe {
            if QueryPerformanceFrequency(&mut hz) == 0 || hz <= 0 {
                return Err(io::Error::last_os_error());
            }
            let handle = Owned::new(OpenFileMappingW(FILE_MAP_READ, 0, map_name.as_ptr()))?;
            let mutex = Owned::new(OpenMutexW(
                SYNCHRONIZATION_SYNCHRONIZE | MUTEX_MODIFY_STATE,
                0,
                lock_name.as_ptr(),
            ))?;
            let view = MapViewOfFile(handle.0, FILE_MAP_READ, 0, 0, MAP_SIZE);
            if view.Value.is_null() {
                return Err(io::Error::last_os_error());
            }
            Ok((
                Self {
                    _handle: handle,
                    mutex,
                    view,
                },
                sid,
                hz,
            ))
        }
    }

    /// Ok(false) means the writer owns the mutex. Never wait for a frame.
    pub(super) fn snapshot(&mut self, dst: &mut [u8; MAP_SIZE]) -> Result<bool, ()> {
        // SAFETY: only copy under the named mutex, into disjoint owned memory.
        // The size was checked by MapViewOfFile. No panic or callback while locked.
        unsafe {
            match WaitForSingleObject(self.mutex.0, 0) {
                WAIT_OBJECT_0 => {
                    ptr::copy_nonoverlapping(
                        self.view.Value.cast::<u8>(),
                        dst.as_mut_ptr(),
                        MAP_SIZE,
                    );
                    if ReleaseMutex(self.mutex.0) == 0 {
                        Err(())
                    } else {
                        Ok(true)
                    }
                }
                WAIT_TIMEOUT => Ok(false),
                WAIT_ABANDONED => {
                    ReleaseMutex(self.mutex.0);
                    Err(())
                }
                _ => Err(()),
            }
        }
    }
}
pub(super) fn now() -> i64 {
    let mut ticks = 0;
    // SAFETY: ticks is a valid, aligned output parameter.
    if unsafe { QueryPerformanceCounter(&mut ticks) } == 0 {
        0
    } else {
        ticks
    }
}
