"""Langflow 启动封装：从第一性原理修复 Windows 下 TelemetryWriter _pid_alive 的 WinError 87 问题。"""

import ctypes
import platform


def _pid_alive_windows(pid: int) -> bool:
    """使用 Win32 OpenProcess + GetExitCodeProcess 精确探测进程是否存活。

    Langflow 上游在 telemetry_writer/service.py 中直接使用 os.kill(pid, 0)，
    在 Windows 上当目标 PID 已退出时，Python 会抛出 OSError: [WinError 87] 参数错误
    （而非 POSIX 下的 ProcessLookupError），导致孤儿 outbox 恢复阶段报错并回退。
    """
    if pid <= 0:
        return False

    process_query_limited_info = 0x1000
    still_active = 259
    error_access_denied = 5

    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.OpenProcess(process_query_limited_info, False, pid)
    if not handle:
        err = ctypes.get_last_error()
        return err == error_access_denied

    try:
        exit_code = wintypes.DWORD()
        if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return exit_code.value == still_active
        return False
    finally:
        kernel32.CloseHandle(handle)


def apply_windows_patches() -> None:
    """在启动 Langflow 服务前注入 Windows 兼容性修复。"""
    if platform.system() != "Windows":
        return

    import langflow.services.telemetry_writer.service as tw_service

    tw_service._pid_alive = _pid_alive_windows


def main() -> None:
    apply_windows_patches()
    from langflow.langflow_launcher import main as launcher_main

    launcher_main()


if __name__ == "__main__":
    main()
