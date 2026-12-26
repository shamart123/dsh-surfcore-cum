"""Windows 托盘与全局热键（纯标准库 ctypes，非 Windows 自动降级）。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
import threading
import webbrowser
from typing import Any, Callable

WM_HOTKEY = 0x0312
WM_COMMAND = 0x0111
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_APP = 0x8000
WM_TRAYICON = WM_APP + 1
WM_RBUTTONUP = 0x0205
WM_LBUTTONDBLCLK = 0x0203
WM_NULL = 0x0000

NIM_ADD = 0x00000000
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
MF_STRING = 0x00000000
TPM_RIGHTBUTTON = 0x0002
TPM_BOTTOMALIGN = 0x0020

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

IDI_APPLICATION = 32512

CMD_OPEN = 1000
CMD_STOP = 1001
CMD_QUIT = 1002


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HANDLE),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
    ]


WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG)]


def parse_hotkey(text: str) -> tuple[int, int]:
    """把 Ctrl+Alt+S 解析为 (modifiers, virtual-key)。仅支持字母/数字/功能键。"""
    parts = [p.strip().lower() for p in text.split("+") if p.strip()]
    if not parts:
        raise ValueError("热键为空")
    mods = 0
    vk = 0
    for part in parts:
        if part in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif part == "alt":
            mods |= MOD_ALT
        elif part == "shift":
            mods |= MOD_SHIFT
        elif part in ("win", "super"):
            mods |= MOD_WIN
        else:
            if len(part) == 1 and part.isalnum():
                vk = ord(part.upper())
            elif part.startswith("f") and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
                vk = 0x70 + int(part[1:]) - 1
            else:
                raise ValueError(f"不支持的热键键名: {part}")
    if not vk:
        raise ValueError("热键缺少主键")
    return mods | MOD_NOREPEAT, vk


class DesktopShell:
    """隐藏消息窗 + 托盘图标 + 全局热键；线程持有窗口句柄与消息循环。"""

    def __init__(
        self,
        app: Any,
        url: str,
        *,
        hotkey: str = "Ctrl+Alt+S",
        enable_tray: bool = True,
        enable_hotkey: bool = True,
        on_quit: Callable[[], None] | None = None,
    ) -> None:
        self.app = app
        self.url = url
        self.hotkey_text = hotkey
        self.enable_tray = enable_tray
        self.enable_hotkey = enable_hotkey
        self.on_quit = on_quit
        self.status = "未启用"
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._hwnd: int | None = None
        self._wndproc_ref: Any = None
        self._nid: NOTIFYICONDATAW | None = None
        self._user32: Any = None
        self._kernel32: Any = None
        self._shell32: Any = None
        self._ok_hotkey = False
        self._ok_tray = False
        self._hotkey_id = 0xB001

    def start(self) -> bool:
        if sys.platform != "win32":
            self.status = "非 Windows 系统：托盘与热键不可用"
            return False
        self._thread = threading.Thread(target=self._run, name="chunfeng-desktop", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)
        return self._hwnd is not None

    def stop(self) -> None:
        hwnd = self._hwnd
        if hwnd and self._user32:
            try:
                self._user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread:
            self._thread.join(timeout=2.0)

    def _run(self) -> None:
        try:
            from ctypes import wintypes  # noqa: F401
            self._user32 = ctypes.WinDLL("user32", use_last_error=True)
            self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._shell32 = ctypes.WinDLL("shell32", use_last_error=True)
            self._configure_api()
        except Exception as exc:  # noqa: BLE001
            self.status = f"加载 Windows API 失败: {exc}"
            self._ready.set()
            return

        user32 = self._user32
        kernel32 = self._kernel32

        WNDPROC_REF = WNDPROC

        def wndproc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == WM_HOTKEY and wparam == self._hotkey_id:
                return 0
            if msg == WM_TRAYICON:
                if lparam == WM_RBUTTONUP:
                    self._show_menu(hwnd)
                elif lparam == WM_LBUTTONDBLCLK:
                    self._open_url()
                return 0
            if msg == WM_COMMAND:
                cmd = wparam & 0xFFFF
                if cmd == CMD_OPEN:
                    self._open_url()
                elif cmd == CMD_QUIT:
                    if self.on_quit:
                        self.on_quit()
                    user32.PostQuitMessage(0)
                return 0
            if msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                if self._nid is not None:
                    try:
                        self._shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                    except Exception:
                        pass
                    self._nid = None
                if self._ok_hotkey:
                    try:
                        user32.UnregisterHotKey(hwnd, self._hotkey_id)
                    except Exception:
                        pass
                    self._ok_hotkey = False
                user32.PostQuitMessage(0)
                return 0
            return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

        self._wndproc_ref = WNDPROC_REF(wndproc)
        hinst = kernel32.GetModuleHandleW(None)
        class_name = f"ChunfengTrayWindow_{id(self):x}"
        wc = WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = self._wndproc_ref
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = hinst
        wc.hIcon = user32.LoadIconW(None, IDI_APPLICATION)
        wc.hCursor = user32.LoadCursorW(None, 32512)
        wc.hbrBackground = None
        wc.lpszMenuName = None
        wc.lpszClassName = class_name
        atom = user32.RegisterClassW(ctypes.byref(wc))
        if not atom:
            self.status = "注册托盘窗口类失败"
            self._ready.set()
            return
        hwnd = user32.CreateWindowExW(0, class_name, "春风·伴侣", 0, 0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            self.status = "创建托盘窗口失败"
            self._ready.set()
            return
        self._hwnd = int(hwnd)

        statuses: list[str] = []
        if self.enable_hotkey:
            try:
                mods, vk = parse_hotkey(self.hotkey_text)
                if user32.RegisterHotKey(hwnd, self._hotkey_id, mods, vk):
                    self._ok_hotkey = True
                    statuses.append(f"热键 {self.hotkey_text} 已注册")
                else:
                    statuses.append(f"热键 {self.hotkey_text} 注册失败（可能被占用）")
            except Exception as exc:  # noqa: BLE001
                statuses.append(f"热键不可用: {exc}")
        if self.enable_tray:
            try:
                nid = NOTIFYICONDATAW()
                nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                nid.hWnd = hwnd
                nid.uID = 1
                nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
                nid.uCallbackMessage = WM_TRAYICON
                nid.hIcon = user32.LoadIconW(None, IDI_APPLICATION)
                nid.szTip = "春风·伴侣"
                if self._shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
                    self._nid = nid
                    self._ok_tray = True
                    statuses.append("托盘图标已显示")
                else:
                    statuses.append("托盘图标添加失败")
            except Exception as exc:  # noqa: BLE001
                statuses.append(f"托盘不可用: {exc}")
        self.status = " · ".join(statuses) if statuses else "已启动"
        self.app.hotkey_status = self.status
        self._ready.set()

        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        self._hwnd = None

    def _configure_api(self) -> None:
        """64 位下句柄必须声明返回类型，否则默认 c_int 会截断 HWND/HICON。"""
        from ctypes import wintypes as w

        u = self._user32
        k = self._kernel32
        s = self._shell32
        u.CreateWindowExW.restype = w.HWND
        u.CreateWindowExW.argtypes = [
            w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            w.HWND, ctypes.c_void_p, w.HINSTANCE, ctypes.c_void_p,
        ]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        u.LoadIconW.restype = w.HICON
        u.LoadIconW.argtypes = [w.HINSTANCE, ctypes.c_void_p]
        u.LoadCursorW.restype = ctypes.c_void_p
        u.LoadCursorW.argtypes = [w.HINSTANCE, ctypes.c_void_p]
        u.RegisterClassW.restype = w.WORD
        u.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
        u.RegisterHotKey.restype = w.BOOL
        u.RegisterHotKey.argtypes = [w.HWND, ctypes.c_int, w.UINT, w.UINT]
        u.UnregisterHotKey.restype = w.BOOL
        u.UnregisterHotKey.argtypes = [w.HWND, ctypes.c_int]
        u.DestroyWindow.restype = w.BOOL
        u.DestroyWindow.argtypes = [w.HWND]
        u.PostMessageW.restype = w.BOOL
        u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        u.PostQuitMessage.argtypes = [ctypes.c_int]
        u.GetMessageW.restype = w.BOOL
        u.GetMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
        u.TranslateMessage.restype = w.BOOL
        u.TranslateMessage.argtypes = [ctypes.POINTER(w.MSG)]
        u.DispatchMessageW.restype = ctypes.c_ssize_t
        u.DispatchMessageW.argtypes = [ctypes.POINTER(w.MSG)]
        u.CreatePopupMenu.restype = ctypes.c_void_p
        u.AppendMenuW.restype = w.BOOL
        u.AppendMenuW.argtypes = [ctypes.c_void_p, w.UINT, ctypes.c_size_t, w.LPCWSTR]
        u.TrackPopupMenu.restype = w.BOOL
        u.TrackPopupMenu.argtypes = [ctypes.c_void_p, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, ctypes.c_void_p]
        u.GetCursorPos.restype = w.BOOL
        u.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
        u.SetForegroundWindow.restype = w.BOOL
        u.SetForegroundWindow.argtypes = [w.HWND]
        u.DestroyMenu.restype = w.BOOL
        u.DestroyMenu.argtypes = [ctypes.c_void_p]
        k.GetModuleHandleW.restype = w.HMODULE
        k.GetModuleHandleW.argtypes = [w.LPCWSTR]
        s.Shell_NotifyIconW.restype = w.BOOL
        s.Shell_NotifyIconW.argtypes = [w.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]

    def _open_url(self) -> None:
        try:
            webbrowser.open(self.url)
        except Exception:
            pass

    def _show_menu(self, hwnd: int) -> None:
        user32 = self._user32
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        user32.AppendMenuW(menu, MF_STRING, CMD_OPEN, "打开界面")
        user32.AppendMenuW(menu, MF_STRING, CMD_QUIT, "退出")
        point = POINT()
        user32.GetCursorPos(ctypes.byref(point))
        user32.SetForegroundWindow(hwnd)
        user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_BOTTOMALIGN, point.x, point.y, 0, hwnd, None)
        user32.PostMessageW(hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(menu)
