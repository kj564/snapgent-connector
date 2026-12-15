#!/usr/bin/env python3
"""Snapgent OS-control MCP server (stdio, newline JSON-RPC, stdlib only).

Kontrol komputer lokal user (Windows) lewat tab muse.ai + extension +
bridge lokal 127.0.0.1. Tanpa network, tanpa relay/daemon, tanpa shell
wrapper: os_shell hanya menerima argv.

Pembagian tugas keamanan:
  - bridge.py menegakkan approval/audit/pause memakai os_policy.classify().
  - Modul ini menegakkan ulang batas kerasnya sendiri (defense in depth):
    osControl.enabled, roots + path sensitif untuk tool file, opt-in
    screenshot/input, dan shell_denied. Approval BUKAN di sini: perintah
    non-allowlist yang sudah di-approve bridge boleh jalan selama tidak
    masuk daftar deny.

Config dibaca ulang dari config.json di folder yang sama pada tiap
panggilan, jadi perubahan config berlaku tanpa restart.
"""

import base64
import csv
import io
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import os_policy  # noqa: E402

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "snapgent-os", "version": "4.4.0"}
IS_WINDOWS = sys.platform == "win32"

MAX_PROCESSES = 200
MAX_DIR_ENTRIES = 500
MAX_READ_CHARS = 200_000
MAX_WRITE_CHARS = 1_000_000
MAX_SHELL_OUTPUT = 30_000
MAX_TYPE_CHARS = 2_000
MAX_CLIPBOARD_CHARS = 200_000
MAX_SCREENSHOT_WIDTH = 1600


# --------------------------------------------------------------------------
# Config + enforcement
# --------------------------------------------------------------------------

def _config():
    return os_policy.load_os_config(ROOT)


def _enforce_not_denied(tool, args, cfg):
    """Tolak bila os_policy mengklasifikasikan panggilan ini sebagai deny.

    Approval tidak dicek di sini (itu tugas bridge), tetapi semua deny
    keras (di luar roots, sensitif, opt-in mati, shell destruktif,
    enabled=false) ditegakkan ulang.
    """
    verdict = os_policy.classify(tool, args, cfg)
    if verdict["action"] == "deny":
        raise ValueError(verdict["reason"])
    return verdict


def _resolve(path, cfg):
    return os_policy.resolve_candidate(path, cfg["roots"])


def _require_windows(tool_label):
    if not IS_WINDOWS:
        raise ValueError(f"{tool_label} hanya Windows; sistem ini {platform.system()}")


def _int_arg(args, name):
    try:
        return int(args.get(name))
    except (TypeError, ValueError):
        raise ValueError(f"argumen {name} wajib bilangan bulat")


def _truncate(text, limit):
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[terpotong: total {len(text)} karakter, batas {limit}]"


# --------------------------------------------------------------------------
# Info sistem / proses / jendela
# --------------------------------------------------------------------------

def _ram_info():
    if IS_WINDOWS:
        try:
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(MemoryStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                gib = 1024 ** 3
                return (f"RAM: {status.ullAvailPhys / gib:.1f} GiB bebas dari "
                        f"{status.ullTotalPhys / gib:.1f} GiB ({status.dwMemoryLoad}% terpakai)")
        except Exception:
            pass
    try:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        avail = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_AVPHYS_PAGES")
        gib = 1024 ** 3
        return f"RAM: {avail / gib:.1f} GiB bebas dari {total / gib:.1f} GiB"
    except (ValueError, OSError, AttributeError):
        return "RAM: tidak diketahui"


def os_system_info(args):
    cfg = _config()
    _enforce_not_denied("os_system_info", args, cfg)
    lines = [
        f"OS: {platform.system()} {platform.release()} ({platform.version()})",
        f"Mesin: {platform.machine()}",
        f"CPU: {platform.processor() or 'tidak diketahui'} ({os.cpu_count()} core logis)",
        _ram_info(),
        f"Python: {platform.python_version()}",
        f"Folder home: {Path.home()}",
        "Roots yang diizinkan: " + ", ".join(cfg["roots"]),
        f"Screenshot opt-in: {cfg['screenshot']}, input opt-in: {cfg['input']}",
    ]
    for root in cfg["roots"]:
        try:
            usage = shutil.disk_usage(root)
            gib = 1024 ** 3
            lines.append(
                f"Disk {root}: {usage.free / gib:.1f} GiB bebas dari {usage.total / gib:.1f} GiB")
            break
        except OSError:
            continue
    return "\n".join(lines)


def os_list_processes(args):
    cfg = _config()
    _enforce_not_denied("os_list_processes", args, cfg)
    filt = str(args.get("filter", "")).strip().lower()
    rows = []
    if IS_WINDOWS:
        try:
            done = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ValueError(f"gagal menjalankan tasklist: {error}")
        for row in csv.reader(io.StringIO(done.stdout)):
            if len(row) >= 2:
                rows.append(f"pid {row[1].strip()}  {row[0].strip()}"
                            + (f"  mem {row[4].strip()}" if len(row) >= 5 else ""))
    else:
        try:
            done = subprocess.run(
                ["ps", "-eo", "pid,comm,%cpu,%mem", "--sort=-%cpu"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=15,
            )
            if done.returncode != 0:
                raise OSError(done.stderr.strip())
            rows = [line.strip() for line in done.stdout.splitlines()[1:] if line.strip()]
        except (OSError, subprocess.TimeoutExpired):
            try:
                done = subprocess.run(
                    ["ps", "aux"], capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=15)
                rows = [line.strip() for line in done.stdout.splitlines()[1:] if line.strip()]
            except (OSError, subprocess.TimeoutExpired) as error:
                raise ValueError(f"gagal menjalankan ps: {error}")
    if filt:
        rows = [r for r in rows if filt in r.lower()]
    total = len(rows)
    rows = rows[:MAX_PROCESSES]
    header = f"{total} proses" + (f" cocok filter '{filt}'" if filt else "")
    if total > MAX_PROCESSES:
        header += f", menampilkan {MAX_PROCESSES} pertama"
    return header + "\n" + "\n".join(rows)


def os_window_list(args):
    cfg = _config()
    _enforce_not_denied("os_window_list", args, cfg)
    _require_windows("daftar jendela")
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    windows = []
    enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        title = buffer.value.strip()
        if title:
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            windows.append(f"pid {pid.value}  {title}")
        return len(windows) < MAX_PROCESSES

    user32.EnumWindows(enum_proc_type(callback), 0)
    if not windows:
        return "Tidak ada jendela terlihat dengan judul."
    return f"{len(windows)} jendela:\n" + "\n".join(windows)


# --------------------------------------------------------------------------
# Buka aplikasi
# --------------------------------------------------------------------------

def _system_dirs():
    dirs = []
    system_root = os.environ.get("SystemRoot") or os.environ.get("windir")
    if system_root:
        dirs.append(Path(system_root) / "System32")
        dirs.append(Path(system_root) / "SysWOW64")
    return dirs


def _resolve_app(app, cfg):
    """Path .exe yang boleh diluncurkan, atau ValueError Bahasa Indonesia."""
    app_text = str(app).strip()
    suffix = Path(app_text).suffix.lower()
    if suffix in os_policy._SCRIPT_EXTS:
        raise ValueError(f"file skrip/shortcut tidak boleh dibuka langsung: {app_text}")
    has_separator = "/" in app_text or "\\" in app_text

    if has_separator:
        candidate = _resolve(app_text, cfg)
        if not candidate.is_file():
            raise ValueError(f"aplikasi tidak ditemukan: {candidate}")
        if candidate.suffix.lower() != ".exe" and IS_WINDOWS:
            raise ValueError(f"hanya file .exe yang boleh dibuka: {candidate}")
        in_roots = os_policy.is_path_allowed(str(candidate), cfg["roots"])
        in_system = any(
            os.path.normcase(str(candidate)).startswith(
                os.path.normcase(str(d)) + os.sep)
            for d in _system_dirs())
        in_allow = any(entry.lower() == app_text.lower()
                       or os.path.normcase(entry) == os.path.normcase(str(candidate))
                       for entry in cfg["appAllow"])
        if not (in_roots or in_system or in_allow):
            raise ValueError(
                f"path aplikasi di luar roots/System32/appAllow: {candidate}; "
                "tambahkan path persisnya ke osControl.appAllow di config.json")
        return candidate

    # Nama telanjang: appAllow boleh berisi path penuh untuk nama ini.
    for entry in cfg["appAllow"]:
        if ("/" in entry or "\\" in entry) and os_policy._program_name(entry) == os_policy._program_name(app_text):
            candidate = Path(os.path.expandvars(entry)).expanduser()
            if candidate.is_file():
                return candidate
    names = [app_text] if suffix else [app_text + ".exe", app_text]
    for folder in _system_dirs():
        for name in names:
            candidate = folder / name
            if candidate.is_file():
                return candidate
    for name in names:
        found = shutil.which(name)
        if found:
            return Path(found)
    raise ValueError(f"aplikasi tidak ditemukan: {app_text}")


def os_open_app(args):
    cfg = _config()
    _enforce_not_denied("os_open_app", args, cfg)
    app = os_policy._arg(args, "app", "name", "path")
    extra = args.get("args") or []
    if (not isinstance(extra, (list, tuple)) or len(extra) > 20
            or not all(isinstance(a, str) for a in extra)):
        raise ValueError("args wajib daftar string, maks 20")
    exe = _resolve_app(app, cfg)
    cwd = next((r for r in cfg["roots"] if Path(r).is_dir()), None)
    kwargs = {"cwd": cwd, "stdin": subprocess.DEVNULL,
              "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
              "close_fds": True}
    if IS_WINDOWS:
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        proc = subprocess.Popen([str(exe)] + list(extra), **kwargs)
    except OSError as error:
        raise ValueError(f"gagal membuka {exe}: {error}")
    return f"Aplikasi dibuka: {exe} (pid {proc.pid})"


# --------------------------------------------------------------------------
# Clipboard (Windows, CF_UNICODETEXT)
# --------------------------------------------------------------------------

def _clipboard_open(user32):
    for _ in range(10):
        if user32.OpenClipboard(None):
            return
        time.sleep(0.05)
    raise ValueError("clipboard sedang dipakai aplikasi lain; coba lagi")


def os_clipboard_read(args):
    cfg = _config()
    _enforce_not_denied("os_clipboard_read", args, cfg)
    _require_windows("clipboard")
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.restype = ctypes.c_void_p
    cf_unicodetext = 13
    _clipboard_open(user32)
    try:
        if not user32.IsClipboardFormatAvailable(cf_unicodetext):
            return "(clipboard tidak berisi teks)"
        handle = user32.GetClipboardData(cf_unicodetext)
        if not handle:
            return "(clipboard kosong)"
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            raise ValueError("gagal mengunci memori clipboard")
        try:
            text = ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()
    return _truncate(text, MAX_CLIPBOARD_CHARS)


def os_clipboard_write(args):
    cfg = _config()
    _enforce_not_denied("os_clipboard_write", args, cfg)
    _require_windows("clipboard")
    text = args.get("text")
    if not isinstance(text, str):
        raise ValueError("argumen text wajib string")
    if len(text) > MAX_CLIPBOARD_CHARS:
        raise ValueError(f"text terlalu panjang (maks {MAX_CLIPBOARD_CHARS} karakter)")
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.restype = ctypes.c_void_p
    cf_unicodetext = 13
    gmem_moveable = 0x0002
    _clipboard_open(user32)
    try:
        if not user32.EmptyClipboard():
            raise ValueError("gagal mengosongkan clipboard")
        size = (len(text) + 1) * 2
        handle = kernel32.GlobalAlloc(gmem_moveable, size)
        if not handle:
            raise ValueError("gagal mengalokasikan memori clipboard")
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            kernel32.GlobalFree(handle)
            raise ValueError("gagal mengunci memori clipboard")
        try:
            ctypes.memmove(pointer, ctypes.create_unicode_buffer(text), size)
        finally:
            kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(cf_unicodetext, handle):
            kernel32.GlobalFree(handle)
            raise ValueError("gagal menulis clipboard")
        # Kepemilikan handle berpindah ke sistem; jangan di-free.
    finally:
        user32.CloseClipboard()
    return f"Clipboard ditulis ({len(text)} karakter)."


# --------------------------------------------------------------------------
# Screenshot (Windows GDI -> PNG encoder stdlib)
# --------------------------------------------------------------------------

def _png_encode(width, height, rgb):
    """PNG RGB 8-bit dari bytes RGB padat (tanpa padding baris)."""
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    stride = width * 3
    raw = b"".join(b"\x00" + rgb[y * stride:(y + 1) * stride] for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def _bgra_to_rgb_downscaled(bgra, width, height, max_width=MAX_SCREENSHOT_WIDTH):
    """BGRA top-down -> (rgb_bytes, new_width, new_height), nearest-neighbour."""
    if width <= max_width:
        out_w, out_h = width, height
    else:
        out_w = max_width
        out_h = max(1, round(height * max_width / width))
    out = bytearray(out_w * out_h * 3)
    for y in range(out_h):
        src_y = y * height // out_h
        row_base = src_y * width * 4
        out_base = y * out_w * 3
        for x in range(out_w):
            src = row_base + (x * width // out_w) * 4
            dst = out_base + x * 3
            out[dst] = bgra[src + 2]      # R
            out[dst + 1] = bgra[src + 1]  # G
            out[dst + 2] = bgra[src]      # B
    return bytes(out), out_w, out_h


def os_screenshot(args):
    cfg = _config()
    _enforce_not_denied("os_screenshot", args, cfg)  # termasuk opt-in mati
    _require_windows("screenshot")
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    for fn in ("GetDC", "CreateCompatibleDC", "CreateCompatibleBitmap", "SelectObject"):
        getattr(gdi32 if fn != "GetDC" else user32, fn).restype = ctypes.c_void_p

    # Virtual screen (semua monitor).
    vx = user32.GetSystemMetrics(76)   # SM_XVIRTUALSCREEN
    vy = user32.GetSystemMetrics(77)   # SM_YVIRTUALSCREEN
    width = user32.GetSystemMetrics(78)   # SM_CXVIRTUALSCREEN
    height = user32.GetSystemMetrics(79)  # SM_CYVIRTUALSCREEN
    if width <= 0 or height <= 0:
        width = user32.GetSystemMetrics(0)
        height = user32.GetSystemMetrics(1)
        vx = vy = 0

    screen_dc = user32.GetDC(None)
    if not screen_dc:
        raise ValueError("gagal mengambil device context layar")
    mem_dc = bitmap = old = None
    try:
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        bitmap = gdi32.CreateCompatibleBitmap(screen_dc, width, height)
        if not mem_dc or not bitmap:
            raise ValueError("gagal membuat bitmap screenshot")
        old = gdi32.SelectObject(mem_dc, bitmap)
        srccopy_captureblt = 0x00CC0020 | 0x40000000
        if not gdi32.BitBlt(mem_dc, 0, 0, width, height,
                            screen_dc, vx, vy, srccopy_captureblt):
            raise ValueError("BitBlt screenshot gagal")

        class BitmapInfoHeader(ctypes.Structure):
            _fields_ = [
                ("biSize", ctypes.c_ulong), ("biWidth", ctypes.c_long),
                ("biHeight", ctypes.c_long), ("biPlanes", ctypes.c_ushort),
                ("biBitCount", ctypes.c_ushort), ("biCompression", ctypes.c_ulong),
                ("biSizeImage", ctypes.c_ulong), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", ctypes.c_ulong),
                ("biClrImportant", ctypes.c_ulong),
            ]

        header = BitmapInfoHeader()
        header.biSize = ctypes.sizeof(BitmapInfoHeader)
        header.biWidth = width
        header.biHeight = -height  # top-down
        header.biPlanes = 1
        header.biBitCount = 32
        header.biCompression = 0  # BI_RGB
        buffer = ctypes.create_string_buffer(width * height * 4)
        lines = gdi32.GetDIBits(mem_dc, bitmap, 0, height, buffer,
                                ctypes.byref(header), 0)  # DIB_RGB_COLORS
        if lines == 0:
            raise ValueError("GetDIBits screenshot gagal")
        bgra = buffer.raw
    finally:
        if mem_dc and old:
            gdi32.SelectObject(mem_dc, old)
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(None, screen_dc)

    rgb, out_w, out_h = _bgra_to_rgb_downscaled(bgra, width, height)
    png = _png_encode(out_w, out_h, rgb)
    return [
        {"type": "image", "data": base64.b64encode(png).decode("ascii"),
         "mimeType": "image/png"},
        {"type": "text",
         "text": f"Screenshot {width}x{height} (dikirim {out_w}x{out_h} PNG)."},
    ]


# --------------------------------------------------------------------------
# File di dalam roots
# --------------------------------------------------------------------------

def os_list_dir(args):
    cfg = _config()
    args = dict(args)
    if not args.get("path"):
        args["path"] = cfg["roots"][0]
    _enforce_not_denied("os_list_dir", args, cfg)
    folder = _resolve(args["path"], cfg)
    if not folder.is_dir():
        raise ValueError(f"bukan folder atau tidak ada: {folder}")
    try:
        entries = list(folder.iterdir())
    except OSError as error:
        raise ValueError(f"gagal membaca folder {folder}: {error}")
    entries.sort(key=lambda p: (not p.is_dir(), p.name.lower()))
    total = len(entries)
    lines = []
    for entry in entries[:MAX_DIR_ENTRIES]:
        try:
            if entry.is_dir():
                lines.append(f"DIR  {entry.name}")
            else:
                lines.append(f"FILE {entry.name} ({entry.stat().st_size} byte)")
        except OSError:
            lines.append(f"???? {entry.name}")
    header = f"{folder}: {total} entri"
    if total > MAX_DIR_ENTRIES:
        header += f", menampilkan {MAX_DIR_ENTRIES} pertama"
    return header + "\n" + "\n".join(lines)


def os_read_file(args):
    cfg = _config()
    _enforce_not_denied("os_read_file", args, cfg)
    path = _resolve(args.get("path"), cfg)
    if not path.is_file():
        raise ValueError(f"file tidak ditemukan: {path}")
    try:
        with open(path, "rb") as handle:
            data = handle.read(MAX_READ_CHARS * 4 + 1)
    except OSError as error:
        raise ValueError(f"gagal membaca {path}: {error}")
    if b"\x00" in data[:8192]:
        raise ValueError(f"file biner tidak bisa dibaca sebagai teks: {path}")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("utf-8", errors="replace")
        if text.count("\ufffd") > max(10, len(text) // 20):
            raise ValueError(f"file bukan teks UTF-8 yang valid: {path}")
    return _truncate(text, MAX_READ_CHARS)


def os_write_file(args):
    cfg = _config()
    _enforce_not_denied("os_write_file", args, cfg)
    content = args.get("content")
    if not isinstance(content, str):
        raise ValueError("argumen content wajib string")
    if len(content) > MAX_WRITE_CHARS:
        raise ValueError(f"content terlalu panjang (maks {MAX_WRITE_CHARS} karakter)")
    path = _resolve(args.get("path"), cfg)
    if path.is_dir():
        raise ValueError(f"path adalah folder, bukan file: {path}")
    existed = os.path.lexists(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Tulis atomik: file sementara di folder yang sama lalu replace.
        fd, temp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".snapgent-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, path)
        except BaseException:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise
    except OSError as error:
        raise ValueError(f"gagal menulis {path}: {error}")
    verb = "ditimpa" if existed else "dibuat"
    return f"File {verb}: {path} ({len(content)} karakter)."


def os_move(args):
    cfg = _config()
    _enforce_not_denied("os_move", args, cfg)
    src = _resolve(os_policy._arg(args, "src", "source", "from"), cfg)
    dst = _resolve(os_policy._arg(args, "dst", "destination", "to"), cfg)
    if not os.path.lexists(src):
        raise ValueError(f"sumber tidak ditemukan: {src}")
    if dst.is_dir():
        raise ValueError(f"tujuan adalah folder yang sudah ada: {dst}; sebutkan path file tujuan persisnya")
    if os.path.normcase(str(src)) == os.path.normcase(str(dst)):
        raise ValueError("sumber dan tujuan sama")
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(src, dst)
        except OSError:
            # Beda drive/volume: salin ke temp di folder tujuan, replace, hapus sumber.
            fd, temp_name = tempfile.mkstemp(dir=str(dst.parent), prefix=".snapgent-", suffix=".tmp")
            os.close(fd)
            try:
                shutil.copyfile(src, temp_name)
                os.replace(temp_name, dst)
            except BaseException:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
                raise
            os.unlink(src)
    except OSError as error:
        raise ValueError(f"gagal memindahkan {src} ke {dst}: {error}")
    return f"Dipindahkan: {src} -> {dst}"


def os_delete_trash(args):
    cfg = _config()
    _enforce_not_denied("os_delete_trash", args, cfg)
    path = _resolve(args.get("path"), cfg)
    if not os.path.lexists(path):
        raise ValueError(f"path tidak ditemukan: {path}")

    trash_dir = os.environ.get("OS_TRASH_DIR")
    if not IS_WINDOWS and trash_dir:
        folder = Path(trash_dir).expanduser()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / path.name
            counter = 1
            while os.path.lexists(target):
                target = folder / f"{path.stem} ({counter}){path.suffix}"
                counter += 1
            shutil.move(str(path), str(target))
        except OSError as error:
            raise ValueError(f"gagal membuang {path} ke trash: {error}")
        return f"Dibuang ke trash: {path} -> {target}"

    _require_windows("buang ke Recycle Bin (atau set env OS_TRASH_DIR untuk test)")
    import ctypes

    class ShFileOp(ctypes.Structure):
        _fields_ = [
            ("hwnd", ctypes.c_void_p),
            ("wFunc", ctypes.c_uint),
            ("pFrom", ctypes.c_void_p),
            ("pTo", ctypes.c_void_p),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", ctypes.c_int),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", ctypes.c_void_p),
        ]

    # pFrom harus double-null-terminated.
    from_buffer = ctypes.create_string_buffer(
        str(path).encode("utf-16-le") + b"\x00\x00\x00\x00")
    operation = ShFileOp()
    operation.hwnd = None
    operation.wFunc = 3  # FO_DELETE
    operation.pFrom = ctypes.cast(from_buffer, ctypes.c_void_p).value
    operation.pTo = None
    # FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT
    operation.fFlags = 0x0040 | 0x0010 | 0x0004
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    result = shell32.SHFileOperationW(ctypes.byref(operation))
    if result != 0 or operation.fAnyOperationsAborted:
        raise ValueError(
            f"gagal membuang {path} ke Recycle Bin (kode {result}"
            + (", dibatalkan" if operation.fAnyOperationsAborted else "") + ")")
    return f"Dibuang ke Recycle Bin: {path}"


# --------------------------------------------------------------------------
# Shell (argv saja, tanpa shell wrapper)
# --------------------------------------------------------------------------

_ENV_KEEP = (
    "PATH", "PATHEXT", "SystemRoot", "windir", "TEMP", "TMP", "HOME",
    "USERPROFILE", "USERNAME", "APPDATA", "LOCALAPPDATA", "ProgramFiles",
    "ProgramData", "LANG", "LC_ALL", "TERM", "TZ",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
)


def _minimal_env():
    return {key: os.environ[key] for key in _ENV_KEEP if key in os.environ}


def os_shell(args):
    cfg = _config()
    _enforce_not_denied("os_shell", args, cfg)  # shell_denied/sensitif/cwd/enabled
    argv = [str(a) for a in args["argv"]]
    if len(argv) > 64 or any(len(a) > 8000 for a in argv):
        raise ValueError("argv terlalu besar (maks 64 argumen, 8000 karakter per argumen)")
    try:
        timeout = int(args.get("timeout", 30))
    except (TypeError, ValueError):
        timeout = 30
    timeout = max(1, min(timeout, 120))
    if args.get("cwd"):
        cwd = str(_resolve(args["cwd"], cfg))
    else:
        cwd = next((r for r in cfg["roots"] if Path(r).is_dir()), None)
    try:
        done = subprocess.run(
            argv, cwd=cwd, env=_minimal_env(), capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        partial = (error.stdout or b"")
        if isinstance(partial, bytes):
            partial = partial.decode("utf-8", errors="replace")
        raise ValueError(
            f"perintah timeout setelah {timeout} detik: {' '.join(argv[:4])}"
            + (f"\noutput sebagian:\n{_truncate(partial, 2000)}" if partial else ""))
    except FileNotFoundError:
        raise ValueError(f"program tidak ditemukan: {argv[0]}")
    except OSError as error:
        raise ValueError(f"gagal menjalankan {argv[0]}: {error}")
    parts = [f"exit code: {done.returncode}"]
    if done.stdout:
        parts.append("stdout:\n" + done.stdout.rstrip("\n"))
    if done.stderr:
        parts.append("stderr:\n" + done.stderr.rstrip("\n"))
    if not done.stdout and not done.stderr:
        parts.append("(tidak ada output)")
    return _truncate("\n".join(parts), MAX_SHELL_OUTPUT)


# --------------------------------------------------------------------------
# Input mouse/keyboard (Windows SendInput)
# --------------------------------------------------------------------------

def _send_inputs(events):
    """events: daftar tuple ('mouse', flags, x, y, data) / ('key', vk, scan, flags)."""
    import ctypes

    class MouseInput(ctypes.Structure):
        _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                    ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                    ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_size_t)]

    class KeyInput(ctypes.Structure):
        _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                    ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                    ("dwExtraInfo", ctypes.c_size_t)]

    class InputUnion(ctypes.Union):
        _fields_ = [("mi", MouseInput), ("ki", KeyInput)]

    class Input(ctypes.Structure):
        _fields_ = [("type", ctypes.c_ulong), ("union", InputUnion)]

    inputs = []
    for event in events:
        item = Input()
        if event[0] == "mouse":
            _, flags, x, y, data = event
            item.type = 0  # INPUT_MOUSE
            item.union.mi = MouseInput(x, y, data, flags, 0, 0)
        else:
            _, vk, scan, flags = event
            item.type = 1  # INPUT_KEYBOARD
            item.union.ki = KeyInput(vk, scan, flags, 0, 0)
        inputs.append(item)
    array = (Input * len(inputs))(*inputs)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    sent = user32.SendInput(len(inputs), array, ctypes.sizeof(Input))
    if sent != len(inputs):
        raise ValueError(f"SendInput hanya mengirim {sent} dari {len(inputs)} event")


def _absolute_coords(x, y):
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    vx = user32.GetSystemMetrics(76)
    vy = user32.GetSystemMetrics(77)
    vw = user32.GetSystemMetrics(78)
    vh = user32.GetSystemMetrics(79)
    if vw <= 1 or vh <= 1:
        vx = vy = 0
        vw = user32.GetSystemMetrics(0)
        vh = user32.GetSystemMetrics(1)
    if not (vx <= x < vx + vw and vy <= y < vy + vh):
        raise ValueError(
            f"koordinat ({x}, {y}) di luar layar virtual "
            f"({vx}..{vx + vw - 1}, {vy}..{vy + vh - 1})")
    return ((x - vx) * 65535 // (vw - 1), (y - vy) * 65535 // (vh - 1))


_MOUSE_MOVE_FLAGS = 0x0001 | 0x8000 | 0x4000  # MOVE | ABSOLUTE | VIRTUALDESK
_BUTTON_FLAGS = {
    "left": (0x0002, 0x0004),
    "right": (0x0008, 0x0010),
    "middle": (0x0020, 0x0040),
}


def os_mouse_move(args):
    cfg = _config()
    _enforce_not_denied("os_mouse_move", args, cfg)
    _require_windows("input mouse")
    x, y = _int_arg(args, "x"), _int_arg(args, "y")
    ax, ay = _absolute_coords(x, y)
    _send_inputs([("mouse", _MOUSE_MOVE_FLAGS, ax, ay, 0)])
    return f"Mouse digerakkan ke ({x}, {y})."


def os_click(args):
    cfg = _config()
    _enforce_not_denied("os_click", args, cfg)
    _require_windows("input mouse")
    x, y = _int_arg(args, "x"), _int_arg(args, "y")
    button = str(args.get("button", "left")).lower()
    if button not in _BUTTON_FLAGS:
        raise ValueError("button harus left, right, atau middle")
    down, up = _BUTTON_FLAGS[button]
    ax, ay = _absolute_coords(x, y)
    events = [("mouse", _MOUSE_MOVE_FLAGS, ax, ay, 0)]
    for _ in range(2 if args.get("double") else 1):
        events.append(("mouse", down, 0, 0, 0))
        events.append(("mouse", up, 0, 0, 0))
    _send_inputs(events)
    return f"Klik {button} di ({x}, {y})" + (" dua kali." if args.get("double") else ".")


def os_type_text(args):
    cfg = _config()
    _enforce_not_denied("os_type_text", args, cfg)
    _require_windows("input keyboard")
    text = args.get("text")
    if not isinstance(text, str) or text == "":
        raise ValueError("argumen text wajib string tidak kosong")
    if len(text) > MAX_TYPE_CHARS:
        raise ValueError(f"text terlalu panjang (maks {MAX_TYPE_CHARS} karakter)")
    keyup = 0x0002
    unicode_flag = 0x0004
    events = []
    for char in text:
        if char == "\n":
            events.append(("key", 0x0D, 0, 0))       # VK_RETURN
            events.append(("key", 0x0D, 0, keyup))
        elif char == "\t":
            events.append(("key", 0x09, 0, 0))       # VK_TAB
            events.append(("key", 0x09, 0, keyup))
        elif char == "\r":
            continue
        else:
            # Unit UTF-16 (termasuk surrogate pair untuk karakter astral).
            for unit in struct.unpack("<" + "H" * (len(char.encode("utf-16-le")) // 2),
                                      char.encode("utf-16-le")):
                events.append(("key", 0, unit, unicode_flag))
                events.append(("key", 0, unit, unicode_flag | keyup))
    # Kirim per potongan agar satu panggilan SendInput tidak raksasa.
    for start in range(0, len(events), 200):
        _send_inputs(events[start:start + 200])
    return f"Diketik {len(text)} karakter."


_KEY_NAMES = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
    "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "pgup": 0x21, "pgdn": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "capslock": 0x14, "printscreen": 0x2C, "pause": 0x13,
    "win": 0x5B, "lwin": 0x5B, "rwin": 0x5C, "menu": 0x5D,
    **{f"f{i}": 0x70 + i - 1 for i in range(1, 13)},
}
_MODIFIERS = {"ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10,
              "win": 0x5B, "meta": 0x5B}
_EXTENDED_KEYS = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B, 0x5C, 0x5D}


def os_key_press(args):
    cfg = _config()
    _enforce_not_denied("os_key_press", args, cfg)
    _require_windows("input keyboard")
    key = str(args.get("key", "")).strip().lower()
    if not key:
        raise ValueError("argumen key wajib diisi, mis. enter atau ctrl+c")
    parts = [p.strip() for p in key.split("+") if p.strip()]
    if not parts or len(parts) > 4:
        raise ValueError(f"format key tidak dikenal: {key}")
    modifiers, main = parts[:-1], parts[-1]
    for mod in modifiers:
        if mod not in _MODIFIERS:
            raise ValueError(f"modifier tidak dikenal: {mod} (pakai ctrl/alt/shift/win)")
    if main in _KEY_NAMES:
        vk = _KEY_NAMES[main]
    elif len(main) == 1 and main.isalnum():
        vk = ord(main.upper())
    elif main in _MODIFIERS:
        vk = _MODIFIERS[main]
        modifiers = []
    else:
        raise ValueError(
            f"tombol tidak dikenal: {main} (pakai enter/tab/esc/space/backspace/"
            "delete/panah/home/end/pageup/pagedown/f1-f12/huruf/angka, mis. ctrl+c)")
    keyup = 0x0002
    extended = 0x0001
    events = [("key", _MODIFIERS[m], 0, 0) for m in modifiers]
    flags = extended if vk in _EXTENDED_KEYS else 0
    events.append(("key", vk, 0, flags))
    events.append(("key", vk, 0, flags | keyup))
    events += [("key", _MODIFIERS[m], 0, keyup) for m in reversed(modifiers)]
    _send_inputs(events)
    return f"Tombol ditekan: {key}"


# --------------------------------------------------------------------------
# Matikan proses
# --------------------------------------------------------------------------

def os_kill_process(args):
    cfg = _config()
    _enforce_not_denied("os_kill_process", args, cfg)
    pid = _int_arg(args, "pid")
    if pid <= 4 or pid == os.getpid():
        raise ValueError(f"pid {pid} tidak boleh dimatikan")
    force = bool(args.get("force", False))
    if IS_WINDOWS:
        argv = ["taskkill", "/PID", str(pid)] + (["/F"] if force else [])
        try:
            done = subprocess.run(argv, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=15)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ValueError(f"gagal menjalankan taskkill: {error}")
        output = (done.stdout + done.stderr).strip()
        if done.returncode != 0:
            raise ValueError(f"taskkill pid {pid} gagal: {output or 'exit ' + str(done.returncode)}")
        return f"Proses pid {pid} dimatikan" + (" paksa. " if force else ". ") + output
    import signal

    try:
        os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
    except ProcessLookupError:
        raise ValueError(f"proses pid {pid} tidak ditemukan")
    except PermissionError:
        raise ValueError(f"tidak ada izin mematikan proses pid {pid}")
    return f"Sinyal {'SIGKILL' if force else 'SIGTERM'} dikirim ke pid {pid}."


# --------------------------------------------------------------------------
# MCP stdio (pola memory_mcp.py: newline JSON-RPC)
# --------------------------------------------------------------------------

_STR = {"type": "string"}
_INT = {"type": "integer"}
_BOOL = {"type": "boolean"}

TOOLS = {
    "os_system_info": (
        os_system_info,
        "Info sistem lokal user: OS, CPU, RAM, disk, roots yang diizinkan. Baca-saja.",
        {}, [],
    ),
    "os_list_processes": (
        os_list_processes,
        "Daftar proses berjalan (maks 200). filter opsional: substring nama proses.",
        {"filter": _STR}, [],
    ),
    "os_window_list": (
        os_window_list,
        "Daftar jendela Windows yang terlihat: judul + pid. Hanya Windows.",
        {}, [],
    ),
    "os_open_app": (
        os_open_app,
        "Buka aplikasi lokal. app = nama (mis. notepad) atau path .exe di roots/System32/"
        "appAllow. Skrip .bat/.cmd/.ps1 ditolak. Di luar appAllow butuh approval user.",
        {"app": _STR, "args": {"type": "array", "items": _STR}}, ["app"],
    ),
    "os_clipboard_read": (
        os_clipboard_read,
        "Baca teks clipboard Windows. Butuh approval user tiap kali.",
        {}, [],
    ),
    "os_clipboard_write": (
        os_clipboard_write,
        "Tulis teks ke clipboard Windows.",
        {"text": _STR}, ["text"],
    ),
    "os_screenshot": (
        os_screenshot,
        "Screenshot layar Windows sebagai PNG (lebar maks 1600). Hanya bila "
        "osControl.screenshot=true dan user approve tiap kali.",
        {}, [],
    ),
    "os_list_dir": (
        os_list_dir,
        "Isi folder di dalam roots (maks 500 entri). path kosong = root pertama. "
        "Path relatif ditafsirkan dari root pertama.",
        {"path": _STR}, [],
    ),
    "os_read_file": (
        os_read_file,
        "Baca file teks di dalam roots (maks 200000 karakter). File sensitif "
        "(.env, kredensial, kunci) selalu ditolak.",
        {"path": _STR}, ["path"],
    ),
    "os_write_file": (
        os_write_file,
        "Tulis file teks di dalam roots secara atomik (maks 1000000 karakter). "
        "File baru otomatis; menimpa file lama butuh approval user.",
        {"path": _STR, "content": _STR}, ["path", "content"],
    ),
    "os_move": (
        os_move,
        "Pindah/rename file di dalam roots. Menimpa tujuan yang sudah ada butuh "
        "approval user.",
        {"src": _STR, "dst": _STR}, ["src", "dst"],
    ),
    "os_delete_trash": (
        os_delete_trash,
        "Buang file/folder di dalam roots ke Recycle Bin (bisa dipulihkan). "
        "Butuh approval user tiap kali.",
        {"path": _STR}, ["path"],
    ),
    "os_shell": (
        os_shell,
        "Jalankan perintah sebagai argv TANPA shell wrapper, mis. "
        "argv=[\"git\",\"status\"]. cwd opsional harus di dalam roots. Timeout "
        "1-120 detik (default 30). Di luar shellAllow butuh approval user; "
        "perintah destruktif selalu ditolak.",
        {"argv": {"type": "array", "items": _STR}, "cwd": _STR, "timeout": _INT},
        ["argv"],
    ),
    "os_click": (
        os_click,
        "Klik mouse di koordinat layar (x, y). Hanya bila osControl.input=true "
        "dan user approve tiap kali.",
        {"x": _INT, "y": _INT,
         "button": {"type": "string", "enum": ["left", "right", "middle"]},
         "double": _BOOL},
        ["x", "y"],
    ),
    "os_type_text": (
        os_type_text,
        "Ketik teks (maks 2000 karakter) ke jendela aktif. Hanya bila "
        "osControl.input=true dan user approve tiap kali.",
        {"text": _STR}, ["text"],
    ),
    "os_key_press": (
        os_key_press,
        "Tekan tombol, mis. enter, tab, esc, f5, ctrl+c, alt+tab. Hanya bila "
        "osControl.input=true dan user approve tiap kali.",
        {"key": _STR}, ["key"],
    ),
    "os_mouse_move": (
        os_mouse_move,
        "Gerakkan mouse ke koordinat layar (x, y). Hanya bila "
        "osControl.input=true dan user approve tiap kali.",
        {"x": _INT, "y": _INT}, ["x", "y"],
    ),
    "os_kill_process": (
        os_kill_process,
        "Matikan proses berdasarkan pid (taskkill; force=true untuk paksa). "
        "Butuh approval user tiap kali.",
        {"pid": _INT, "force": _BOOL}, ["pid"],
    ),
}


def _tool_list():
    return [
        {
            "name": name,
            "description": description,
            "inputSchema": {"type": "object", "properties": props, "required": required},
        }
        for name, (_, description, props, required) in TOOLS.items()
    ]


def _ok(msg_id, result):
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _err(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def handle(msg):
    method, msg_id = msg.get("method"), msg.get("id")
    params = msg.get("params") or {}
    if msg_id is None:
        return None  # notifikasi tidak dibalas
    if method == "initialize":
        return _ok(msg_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        })
    if method == "ping":
        return _ok(msg_id, {})
    if method == "tools/list":
        return _ok(msg_id, {"tools": _tool_list()})
    if method == "tools/call":
        entry = TOOLS.get(params.get("name"))
        if not entry:
            return _err(msg_id, -32602, f"Unknown tool: {params.get('name')}")
        try:
            result = entry[0](params.get("arguments") or {})
            if isinstance(result, list):  # content siap pakai (screenshot)
                content = result
            else:
                content = [{"type": "text", "text": str(result)}]
            return _ok(msg_id, {"content": content})
        except ValueError as error:
            return _ok(msg_id, {"content": [{"type": "text", "text": str(error)}],
                                "isError": True})
        except Exception as error:  # jangan sampai server mati karena satu tool
            return _ok(msg_id, {
                "content": [{"type": "text",
                             "text": f"error internal {params.get('name')}: {error}"}],
                "isError": True,
            })
    return _err(msg_id, -32601, f"Method not found: {method}")


def main():
    try:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    except Exception:
        pass
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(msg, dict):
            continue
        reply = handle(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False, separators=(",", ":")) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
