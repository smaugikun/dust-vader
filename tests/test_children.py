import ctypes
import subprocess
import sys
import unittest
from ctypes import wintypes
from pathlib import Path

if sys.platform != "win32":
    raise unittest.SkipTest("Windows job objects")

SYNCHRONIZE, TERMINATE = 0x00100000, 0x0001
CONTROLLER = """
import subprocess, sys, time
from controller.children import end_with_controller
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print(child.pid if end_with_controller(child) else -1, flush=True)
time.sleep(30)
"""

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.OpenProcess.restype = wintypes.HANDLE
kernel.OpenProcess.argtypes = wintypes.DWORD, wintypes.BOOL, wintypes.DWORD
kernel.WaitForSingleObject.argtypes = wintypes.HANDLE, wintypes.DWORD
kernel.TerminateProcess.argtypes = wintypes.HANDLE, wintypes.UINT
kernel.CloseHandle.argtypes = (wintypes.HANDLE,)


class ChildrenTests(unittest.TestCase):
    def test_child_ends_when_the_controller_crashes(self):
        controller = subprocess.Popen(
            [sys.executable, "-c", CONTROLLER], stdout=subprocess.PIPE, text=True, cwd=Path(__file__).resolve().parents[1]
        )
        child = None
        try:
            pid = int(controller.stdout.readline())
            self.assertGreater(pid, 0, "the child wasn't tied to the controller")
            child = kernel.OpenProcess(SYNCHRONIZE | TERMINATE, False, pid)  # before the pid can be reused
            self.assertTrue(child)
            controller.kill()  # like a crash: none of Python's own clean-up runs
            self.assertEqual(kernel.WaitForSingleObject(child, 5000), 0, "the child outlived the controller")
        finally:
            controller.kill()
            controller.wait()
            controller.stdout.close()
            if child:
                kernel.TerminateProcess(child, 1)  # in case it did outlive the controller
                kernel.CloseHandle(child)


if __name__ == "__main__":
    unittest.main()
