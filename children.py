"""Programs the controller starts end with it, also when it crashes.

They go into a Windows job that ends everything in it once the controller's
handle on it closes, which Windows does however the controller ends.
"""

import ctypes
import subprocess
import sys
from ctypes import wintypes

KILL_ON_JOB_CLOSE = 0x2000
EXTENDED_LIMITS = 9  # JobObjectExtendedLimitInformation
SET_QUOTA, TERMINATE = 0x0100, 0x0001


class _Basic(ctypes.Structure):
    _fields_ = [
        ("user_time", ctypes.c_int64),
        ("job_user_time", ctypes.c_int64),
        ("flags", wintypes.DWORD),
        ("least_memory", ctypes.c_size_t),
        ("most_memory", ctypes.c_size_t),
        ("processes", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", wintypes.DWORD),
        ("scheduling", wintypes.DWORD),
    ]


class _Limits(ctypes.Structure):
    _fields_ = [
        ("basic", _Basic),
        ("io", ctypes.c_uint64 * 6),
        ("process_memory", ctypes.c_size_t),
        ("job_memory", ctypes.c_size_t),
        ("peak_process", ctypes.c_size_t),
        ("peak_job", ctypes.c_size_t),
    ]


if sys.platform == "win32":
    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel.CreateJobObjectW.argtypes = wintypes.LPVOID, wintypes.LPCWSTR
    _kernel.SetInformationJobObject.argtypes = wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD
    _kernel.OpenProcess.restype = wintypes.HANDLE
    _kernel.OpenProcess.argtypes = wintypes.DWORD, wintypes.BOOL, wintypes.DWORD
    _kernel.AssignProcessToJobObject.argtypes = wintypes.HANDLE, wintypes.HANDLE
    _kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    _job: int | None = None

    def end_with_controller(program: subprocess.Popen[bytes]) -> bool:
        """Whether it worked. What the program starts later goes with it."""
        global _job
        if _job is None:
            job = _kernel.CreateJobObjectW(None, None)
            limits = _Limits()
            limits.basic.flags = KILL_ON_JOB_CLOSE
            if not job or not _kernel.SetInformationJobObject(
                job, EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
            ):
                if job:
                    _kernel.CloseHandle(job)
                return False
            _job = job  # never closed: the controller ending closes it
        process = _kernel.OpenProcess(SET_QUOTA | TERMINATE, False, program.pid)
        if not process:
            return False
        try:
            return bool(_kernel.AssignProcessToJobObject(_job, process))
        finally:
            _kernel.CloseHandle(process)

else:

    def end_with_controller(program: subprocess.Popen[bytes]) -> bool:
        # POSIX processes are closed explicitly on normal shutdown.
        return False
