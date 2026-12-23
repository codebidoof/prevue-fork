import glob
import os
import signal
import socket
import subprocess
import sys
import time

WINDOWS = os.name == "nt"
SEPARATORS = "/\\" if WINDOWS else "/"
REPLACE_WAIT = 2


def slashed(path):
    return path.replace("\\", "/") if WINDOWS else path


def with_drive(path):
    return path[0].upper() + path[1:] if WINDOWS and path[1:2] == ":" else path


def key_of_path(path):
    return slashed(str(path)).lstrip("/").replace("/", "_").replace(":", "_" if WINDOWS else ":")


def java_of(home):
    return os.path.join(home, "bin", "java.exe" if WINDOWS else "java")


def gradlew_of(folder):
    return os.path.join(str(folder), "gradlew.bat") if WINDOWS else "./gradlew"


def default_sdk():
    if WINDOWS:
        return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local"), "Android", "Sdk")
    return os.path.join(os.path.expanduser("~"), "Library/Android/sdk")


def windows_jdks(env):
    home = env.get("USERPROFILE") or os.path.expanduser("~")
    local = env.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
    programs = [env[name] for name in ("ProgramFiles", "PROGRAMFILES", "ProgramW6432") if env.get(name)] or ["C:\\Program Files"]
    prefer = [os.path.join(folder, "Android", "Android Studio", "jbr") for folder in dict.fromkeys(programs)]
    prefer.append(os.path.join(local, "Programs", "Android Studio", "jbr"))
    vendors = ("Java", "Eclipse Adoptium", "Microsoft", "Zulu", "Amazon Corretto", "BellSoft")
    found = [env["JAVA_HOME"]] if env.get("JAVA_HOME") else []
    found += [os.path.join(glob.escape(folder), vendor, "*") for folder in dict.fromkeys(programs) for vendor in vendors]
    found += [os.path.join(glob.escape(home), ".jdks", "*"),
              os.path.join(glob.escape(home), "scoop", "apps", "*jdk*", "current"),
              os.path.join(glob.escape(env.get("SDKMAN_DIR") or os.path.join(home, ".sdkman")), "candidates", "java", "*")]
    return prefer, found


def utf8_stdio():
    if WINDOWS:
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", newline="\n")


def own_group():
    if WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


def end_group(pid, hard=False):
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        os.killpg(pid, signal.SIGKILL if hard else signal.SIGTERM)


def end_process(pid, hard=False):
    if WINDOWS:
        if signal0(pid) == "esrch":
            raise ProcessLookupError(pid)
        os.kill(pid, signal.SIGTERM)
    else:
        os.kill(pid, signal.SIGKILL if hard else signal.SIGTERM)


def patiently(action):
    # 외부: 윈도우는 다른 프로세스가 열어 둔 파일을 바꾸거나 읽는 순간 PermissionError 를 낸다
    deadline = time.monotonic() + REPLACE_WAIT
    while True:
        try:
            return action()
        except PermissionError:
            if not WINDOWS or time.monotonic() > deadline:
                raise
            time.sleep(0.02)


def nobody_listens(port):
    # 외부: 윈도우는 닫힌 포트로 가는 연결을 바로 거절하지 않고 약 2초를 다시 시도한다
    if not WINDOWS:
        return False
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind(("127.0.0.1", int(port)))
            return True
        except OSError:
            return False


def open_url(url):
    try:
        os.startfile(url)
        return True
    except OSError:
        return False


if WINDOWS:
    import ctypes
    from ctypes import wintypes

    QUERY_LIMITED = 0x1000
    SYNCHRONIZE = 0x100000
    WAIT_TIMEOUT = 0x102
    ACCESS_DENIED = 5
    COMMAND_LINE = 60
    LONGEST = 0x20000

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetTickCount64.restype = ctypes.c_ulonglong
    kernel32.K32EnumProcesses.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    ntdll.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG,
                                                ctypes.POINTER(wintypes.ULONG)]
    ntdll.NtQueryInformationProcess.restype = ctypes.c_long

    class UnicodeString(ctypes.Structure):
        _fields_ = [("length", wintypes.USHORT), ("maximum", wintypes.USHORT), ("buffer", ctypes.c_void_p)]

    def signal0(pid):
        if not 0 < pid <= 0xFFFFFFFF:
            return "esrch"
        handle = kernel32.OpenProcess(QUERY_LIMITED | SYNCHRONIZE, False, pid)
        if not handle:
            return "eperm" if ctypes.get_last_error() == ACCESS_DENIED else "esrch"
        try:
            return "ok" if kernel32.WaitForSingleObject(handle, 0) == WAIT_TIMEOUT else "esrch"
        finally:
            kernel32.CloseHandle(handle)

    def command_of(pid):
        handle = kernel32.OpenProcess(QUERY_LIMITED, False, pid)
        if not handle:
            return None
        try:
            block = ctypes.create_string_buffer(LONGEST)
            if ntdll.NtQueryInformationProcess(handle, COMMAND_LINE, block, LONGEST, None):
                return None
            text = UnicodeString.from_buffer(block)
            return ctypes.wstring_at(text.buffer, text.length // 2) if text.buffer else None
        finally:
            kernel32.CloseHandle(handle)

    def running_cmdlines():
        pids, used = (wintypes.DWORD * 16384)(), wintypes.DWORD()
        if not kernel32.K32EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(used)):
            return None
        return [line for pid in pids[:used.value // ctypes.sizeof(wintypes.DWORD)] if pid and (line := command_of(pid))]

    def boot_time():
        return time.time() - kernel32.GetTickCount64() / 1000
