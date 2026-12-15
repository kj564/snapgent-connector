#!/usr/bin/env python3
"""Kebijakan kontrol OS lokal untuk snapgent (murni, tanpa efek samping).

Modul ini hanya memutuskan: apakah sebuah tool OS boleh jalan otomatis,
butuh approval user, atau ditolak. Penegakan approval/audit/pause ada di
bridge.py; eksekusi ada di os_mcp.py. Tidak ada network, tidak ada eksekusi
proses, dan tidak ada penulisan file di sini (hanya membaca config.json dan
memeriksa keberadaan file untuk membedakan tulis-baru vs overwrite).

Config dibaca dari config.json di folder yang sama, kunci top-level
"osControl": {enabled, roots, shellAllow, appAllow, screenshot, input,
approvalTimeoutSec, alwaysAllow}. Default aman bila config tidak ada/rusak:
enabled true, roots [~/Documents, ~/Downloads], shellAllow/appAllow kosong,
screenshot/input false (opt-in eksplisit), approvalTimeoutSec 120.
"""

import fnmatch
import json
import os
import re
import sys
from pathlib import Path

# --------------------------------------------------------------------------
# Metadata tool
# --------------------------------------------------------------------------

# tier dasar tiap tool; tier akhir bisa naik (mis. overwrite) di classify().
OS_TOOLS = {
    "os_system_info": {"tier": 0, "description": "Info sistem (OS, CPU, RAM, disk)"},
    "os_list_processes": {"tier": 0, "description": "Daftar proses berjalan"},
    "os_window_list": {"tier": 0, "description": "Daftar jendela terbuka (judul + pid)"},
    "os_open_app": {"tier": 1, "description": "Buka aplikasi (allowlist = auto, selain itu approval)"},
    "os_clipboard_read": {"tier": 2, "description": "Baca clipboard (approval tiap kali)"},
    "os_clipboard_write": {"tier": 1, "description": "Tulis teks ke clipboard"},
    "os_screenshot": {"tier": 2, "description": "Screenshot layar (opt-in config + approval tiap kali)"},
    "os_list_dir": {"tier": 0, "description": "Isi folder di dalam roots"},
    "os_read_file": {"tier": 0, "description": "Baca file teks di dalam roots"},
    "os_write_file": {"tier": 1, "description": "Tulis file di dalam roots (overwrite = approval)"},
    "os_move": {"tier": 1, "description": "Pindah/rename di dalam roots (overwrite = approval tanpa always)"},
    "os_delete_trash": {"tier": 3, "description": "Buang file/folder ke Recycle Bin (approval, tanpa always)"},
    "os_shell": {"tier": 1, "description": "Jalankan argv tanpa shell (allowlist = auto, selain itu approval)"},
    "os_click": {"tier": 2, "description": "Klik mouse (opt-in config + approval tiap kali)"},
    "os_type_text": {"tier": 2, "description": "Ketik teks (opt-in config + approval tiap kali)"},
    "os_key_press": {"tier": 2, "description": "Tekan tombol keyboard (opt-in config + approval tiap kali)"},
    "os_mouse_move": {"tier": 2, "description": "Gerakkan mouse (opt-in config + approval tiap kali)"},
    "os_kill_process": {"tier": 2, "description": "Matikan proses berdasarkan pid (approval tiap kali)"},
}

_INPUT_TOOLS = {"os_click", "os_type_text", "os_key_press", "os_mouse_move"}
_INTERPRETERS = {
    "powershell", "pwsh", "cmd", "python", "python3", "py", "node",
    "wscript", "cscript", "mshta", "bash", "sh", "zsh",
}
# Flag interpreter yang menjalankan kode dari argumen: pola always-allow
# "shell:<program> <flag>" akan mengizinkan kode apa pun, jadi dilarang.
_CODE_FLAGS = {
    "-c", "/c", "-command", "-encodedcommand", "-enc", "-e", "--eval",
    "-file", "-f", "-",
}
_SCRIPT_EXTS = {".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".msi", ".lnk"}


def _default_roots():
    home = Path.home()
    return [str(home / "Documents"), str(home / "Downloads")]


DEFAULT_OS_CONFIG = {
    "enabled": True,
    "roots": _default_roots(),
    "shellAllow": [],
    "appAllow": [],
    "screenshot": False,
    "input": False,
    "approvalTimeoutSec": 120,
    "alwaysAllow": [],
}


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

def _package_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _str_list(value):
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for item in value:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
    return out


def _normalize_config(raw, root_dir=None):
    """Normalisasi dict osControl mentah (atau config penuh) jadi dict aman."""
    if isinstance(raw, dict) and isinstance(raw.get("osControl"), dict):
        raw = raw["osControl"]
    if not isinstance(raw, dict):
        raw = {}
    base = Path(root_dir).expanduser() if root_dir else _package_dir()

    roots = []
    for entry in _str_list(raw.get("roots")):
        path = Path(os.path.expandvars(entry)).expanduser()
        if not path.is_absolute():
            path = base / path
        roots.append(str(path))
    if not roots:
        roots = _default_roots()

    timeout = raw.get("approvalTimeoutSec", 120)
    try:
        timeout = int(timeout)
    except (TypeError, ValueError):
        timeout = 120
    timeout = max(5, min(timeout, 3600))

    return {
        # Hanya bool sejati yang dihormati; nilai aneh jatuh ke default aman.
        "enabled": raw.get("enabled") if isinstance(raw.get("enabled"), bool) else True,
        "roots": roots,
        "shellAllow": _str_list(raw.get("shellAllow")),
        "appAllow": _str_list(raw.get("appAllow")),
        "screenshot": raw.get("screenshot") is True,
        "input": raw.get("input") is True,
        "approvalTimeoutSec": timeout,
        "alwaysAllow": _str_list(raw.get("alwaysAllow")),
    }


def load_os_config(root_dir=None):
    """Baca osControl dari config.json di root_dir (default: folder modul ini).

    Config tidak ada / JSON rusak / osControl bukan dict -> default aman.
    """
    base = Path(root_dir).expanduser() if root_dir else _package_dir()
    try:
        data = json.loads((base / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _normalize_config({}, base)
    return _normalize_config(data, base)


# --------------------------------------------------------------------------
# Path: roots + sensitif
# --------------------------------------------------------------------------

def resolve_candidate(path, roots=None):
    """Path absolut terkanonikalisasi (symlink/junction target final).

    Path relatif ditafsirkan relatif terhadap roots[0] agar konsisten antara
    bridge (classify) dan os_mcp (eksekusi), bukan terhadap cwd proses.
    """
    candidate = Path(os.path.expandvars(str(path))).expanduser()
    if not candidate.is_absolute():
        root_list = [r for r in (roots or []) if isinstance(r, str) and r.strip()]
        anchor = Path(os.path.expandvars(root_list[0])).expanduser() if root_list else Path.cwd()
        candidate = anchor / candidate
    try:
        return candidate.resolve(strict=False)
    except (OSError, RuntimeError):
        return Path(os.path.abspath(str(candidate)))


def is_path_allowed(path, roots):
    """True bila target final path berada di dalam salah satu root.

    Root itu sendiri boleh (untuk list_dir). Symlink/junction di dalam root
    yang menunjuk keluar root ditolak karena resolve() mengikuti targetnya.
    """
    if path is None or str(path).strip() == "" or not roots:
        return False
    target = resolve_candidate(path, roots)
    target_norm = os.path.normcase(str(target))
    for root in roots:
        if not isinstance(root, str) or not root.strip():
            continue
        root_path = resolve_candidate(root)
        root_norm = os.path.normcase(str(root_path))
        if target_norm == root_norm:
            return True
        try:
            common = os.path.commonpath([target_norm, root_norm])
        except ValueError:
            continue  # beda drive di Windows
        if common == root_norm:
            return True
    return False


_SENSITIVE_DIRS = {".ssh", ".aws", ".gnupg", ".azure", ".kube"}
_SENSITIVE_NAME_PATTERNS = (
    ".env", ".env.*", ".envrc",
    "*credential*", "*secret*", "*password*", "*passwd*",
    "id_rsa*", "id_ed25519*", "id_ecdsa*", "id_dsa*",
    "*.pem", "*.key", "*.pfx", "*.p12", "*.keystore",
    "*token*", ".netrc", ".npmrc", ".pypirc",
    "*api_key*", "*apikey*", "private_key*", "*privatekey*",
)


def is_sensitive_path(path):
    """True untuk file kredensial/rahasia yang tidak boleh dibaca/ditulis/dihapus."""
    if path is None or str(path).strip() == "":
        return False
    parts = [p.lower() for p in re.split(r"[\\/]+", str(path)) if p not in ("", ".")]
    if any(part in _SENSITIVE_DIRS for part in parts):
        return True
    if not parts:
        return False
    name = parts[-1]
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in _SENSITIVE_NAME_PATTERNS)


# --------------------------------------------------------------------------
# Shell: pola destruktif
# --------------------------------------------------------------------------

_DESTRUCTIVE_PROGRAMS = {
    "format", "diskpart", "shutdown", "restart", "bcdedit", "vssadmin", "reg",
}
_ROOT_TARGETS = {
    "/", "\\", "~", "~/", "~\\", "$home", "${home}", "%userprofile%",
    "%systemroot%", "%windir%", "c:\\windows", "c:/windows",
    "/etc", "/usr", "/var", "/home", "/root", "/system",
}


def _program_name(token):
    name = re.split(r"[\\/]", str(token).strip().strip('"').strip("'"))[-1].lower()
    for ext in (".exe", ".bat", ".cmd", ".com", ".ps1", ".msi"):
        if name.endswith(ext):
            name = name[: -len(ext)]
            break
    return name


def _is_root_target(token):
    text = str(token).strip().strip('"').strip("'").rstrip(",;").lower()
    if text in _ROOT_TARGETS:
        return True
    if re.fullmatch(r"[a-z]:[\\/]?", text):  # C:\ atau C:
        return True
    home = os.path.normcase(str(Path.home())).lower()
    if os.path.normcase(text).lower() in (home, home + "\\", home + "/"):
        return True
    return False


def shell_denied(argv):
    """Alasan penolakan (Bahasa Indonesia) bila argv destruktif, else None.

    Interpreter (powershell/cmd/python/node/...) tidak ditolak total, tetapi
    string perintah di dalam argumennya tetap diperiksa pola destruktifnya.
    """
    if not isinstance(argv, (list, tuple)) or not argv:
        return "argv kosong atau bukan daftar"
    tokens = [str(t) for t in argv]
    program = _program_name(tokens[0])
    joined = " ".join(tokens)
    lowered = joined.lower()

    # Skrip batch/PowerShell langsung: isinya tidak terlihat di approval.
    ext = Path(tokens[0].strip().strip('"')).suffix.lower()
    if ext in (".bat", ".cmd", ".ps1"):
        return f"menjalankan skrip {ext} langsung ditolak; gunakan interpreter eksplisit agar perintah terlihat"

    # Fork bomb (bentuk umum bash).
    if re.search(r":\s*\(\s*\)\s*\{[^}]*:\s*\|\s*:[^}]*\}\s*;\s*:", joined):
        return "pola fork bomb terdeteksi"

    # Download-and-exec lewat pipe: iwr/curl/wget ... | iex/sh/bash/...
    if re.search(
        r"\b(iwr|invoke-webrequest|curl|wget|invoke-restmethod|irm)\b[^|]*\|\s*"
        r"(iex|invoke-expression|sh|bash|zsh|powershell|pwsh|python3?|node)\b",
        lowered,
    ) or re.search(r"\b(iex|invoke-expression)\b.*\b(iwr|invoke-webrequest|curl|wget|irm)\b", lowered):
        return "pola download-and-exec (unduh lalu langsung dieksekusi) ditolak"

    # Encoded command tidak bisa diperiksa user saat approval.
    if program in ("powershell", "pwsh") and any(
        t.lower() in ("-encodedcommand", "-enc", "-e") for t in tokens[1:]
    ):
        return "powershell -EncodedCommand ditolak karena isinya tidak terbaca saat approval"

    # Program destruktif langsung.
    if program in _DESTRUCTIVE_PROGRAMS or program.startswith("mkfs"):
        return f"program destruktif '{program}' ditolak"
    if program == "cipher" and any(t.lower().startswith("/w") for t in tokens[1:]):
        return "cipher /w (wipe ruang kosong disk) ditolak"
    if program == "dd" and any(t.lower().startswith("of=/dev") for t in tokens[1:]):
        return "dd ke device (of=/dev/...) ditolak"

    # Pola destruktif di dalam string perintah interpreter/wrapper.
    if re.search(r"\bformat\s+[a-z]:", lowered):
        return "perintah format drive ditolak"
    if re.search(r"\b(diskpart|bcdedit|vssadmin\s+delete|shutdown|restart-computer|stop-computer)\b", lowered):
        return "perintah destruktif sistem (diskpart/bcdedit/vssadmin/shutdown) ditolak"
    if re.search(r"\bcipher(\.exe)?\s+/w", lowered):
        return "cipher /w (wipe ruang kosong disk) ditolak"
    if re.search(r"\bmkfs(\.\w+)?\b", lowered) or re.search(r"\bdd\b[^;|&]*\bof=/dev/", lowered):
        return "perintah mkfs/dd ke device ditolak"
    if re.search(r"\breg(\.exe)?\s+(delete|add|import)\b", lowered):
        return "mengubah registry lewat reg ditolak"

    # Hapus rekursif ke root/home/sistem.
    if re.search(r"\b(remove-item|ri|rm|del|erase|rmdir|rd)\b", lowered):
        recursive = bool(re.search(r"(-recurse\b|-rf\b|-fr\b|-r\b|/s\b)", lowered))
        targets = [t for t in tokens[1:] if _is_root_target(t)]
        # Target bisa menempel di dalam string -Command "... C:\ ...".
        inner = re.findall(r"[^\s\"']+", joined)
        targets += [t for t in inner if _is_root_target(t)]
        if recursive and targets:
            return f"hapus rekursif ke root/home ({targets[0]}) ditolak"
        if re.search(r"\brm\s+-[a-z]*r[a-z]*f?\s+(/|~|\$home)(\s|$|;|&|\|)", lowered):
            return "rm rekursif ke root/home ditolak"

    return None


def _argv_sensitive_token(argv):
    """Token argv yang menunjuk file sensitif (path-like saja, bukan kata biasa)."""
    for token in argv[1:]:
        text = str(token).strip().strip('"').strip("'")
        if not text or text.startswith("-"):
            # --file=.env tetap diperiksa nilai setelah '='.
            if "=" in text:
                text = text.split("=", 1)[1]
            else:
                continue
        looks_like_path = any(c in text for c in ("/", "\\")) or text.lower().startswith(".env")
        if looks_like_path and is_sensitive_path(text):
            return text
    return None


# --------------------------------------------------------------------------
# Redaksi untuk audit
# --------------------------------------------------------------------------

_SECRET_ARG = re.compile(
    r"(?i)\b(token|password|passwd|secret|api[_-]?key|authorization|bearer)\b\s*[=:]\s*\S+"
)
_LONG_TOKEN = re.compile(r"^[A-Za-z0-9_\-]{32,}$")


def _redact_token(token):
    text = str(token)
    # "Authorization: Bearer <token>" harus habis seluruhnya, bukan separuh.
    text = re.sub(r"(?i)\bauthorization\b\s*[=:].*$", "Authorization=***", text)
    text = re.sub(r"(?i)\bbearer\s+\S+", "Bearer ***", text)
    text = _SECRET_ARG.sub(lambda m: m.group(0).split("=")[0].split(":")[0] + "=***", text)
    if _LONG_TOKEN.match(text) and any(c.isdigit() for c in text) and any(c.isalpha() for c in text):
        return "***"
    return text[:120] + ("…" if len(text) > 120 else "")


def _redact_argv(argv):
    if not isinstance(argv, (list, tuple)):
        return []
    out = []
    hide_next = False
    for token in list(argv)[:20]:
        text = str(token)
        if hide_next:
            out.append("***")
            hide_next = False
            continue
        if re.fullmatch(r"(?i)--?(password|passwd|token|secret|api[_-]?key|authorization)", text):
            out.append(text)
            hide_next = True
            continue
        out.append(_redact_token(text))
    if len(argv) > 20:
        out.append(f"…(+{len(argv) - 20} argumen)")
    return out


def redact_args(tool, args):
    """Versi args yang aman ditulis ke audit log (tanpa isi rahasia/teks)."""
    args = args if isinstance(args, dict) else {}
    if tool in ("os_clipboard_write", "os_type_text"):
        return {"chars": len(str(args.get("text", "")))}
    if tool == "os_write_file":
        return {"path": str(args.get("path", "")), "chars": len(str(args.get("content", "")))}
    if tool == "os_shell":
        out = {"argv": _redact_argv(args.get("argv"))}
        if args.get("cwd"):
            out["cwd"] = str(args["cwd"])
        if args.get("timeout") is not None:
            out["timeout"] = args["timeout"]
        return out
    if tool in ("os_click", "os_mouse_move"):
        out = {"x": args.get("x"), "y": args.get("y")}
        if tool == "os_click":
            out["button"] = args.get("button", "left")
            out["double"] = bool(args.get("double", False))
        return out
    if tool == "os_key_press":
        return {"key": str(args.get("key", ""))[:40]}
    if tool in ("os_list_dir", "os_read_file", "os_delete_trash"):
        return {"path": str(args.get("path", ""))}
    if tool == "os_move":
        return {"src": str(_arg(args, "src", "source", "from") or ""),
                "dst": str(_arg(args, "dst", "destination", "to") or "")}
    if tool == "os_open_app":
        out = {"app": str(_arg(args, "app", "name", "path") or "")}
        if args.get("args"):
            out["args"] = _redact_argv(args["args"])
        return out
    if tool == "os_kill_process":
        return {"pid": args.get("pid"), "force": bool(args.get("force", False))}
    # os_system_info/os_list_processes/os_window_list/os_clipboard_read/
    # os_screenshot/tool tak dikenal: tidak ada yang perlu dicatat.
    return {}


# --------------------------------------------------------------------------
# Classify
# --------------------------------------------------------------------------

def _arg(args, *names):
    for name in names:
        if args.get(name) not in (None, ""):
            return args[name]
    return None


def _result(tier, action, pattern, allow_always, summary, reason):
    return {
        "tier": tier,
        "action": action,
        "pattern": pattern,
        "allowAlways": bool(allow_always),
        "summary": summary,
        "reason": reason,
    }


def _shell_allow_match(argv, shell_allow):
    program = _program_name(argv[0])
    for entry in shell_allow:
        parts = entry.split()
        if not parts or _program_name(parts[0]) != program:
            continue
        if len(parts) == 1:
            return True
        if [str(a) for a in argv[1:1 + len(parts) - 1]] == parts[1:]:
            return True
    return False


def _app_allow_match(app, app_allow):
    app_text = str(app).strip()
    app_base = _program_name(app_text)
    for entry in app_allow:
        if entry.lower() == app_text.lower() or _program_name(entry) == app_base:
            return True
    return False


def classify(tool, args, config):
    """Putuskan tier/action untuk satu panggilan tool OS.

    Return dict {tier, action: auto|approval|deny, pattern, allowAlways,
    summary, reason}. Summary Bahasa Indonesia menyebut target persisnya.
    Bila pattern ada di config.alwaysAllow dan allowAlways, approval naik
    jadi auto.
    """
    args = args if isinstance(args, dict) else {}
    cfg = _normalize_config(config)
    roots = cfg["roots"]

    if tool not in OS_TOOLS:
        return _result(3, "deny", "", False,
                       f"Tool tidak dikenal: {tool}",
                       "tool tidak ada di daftar tool OS yang diizinkan")
    tier = OS_TOOLS[tool]["tier"]

    if not cfg["enabled"]:
        return _result(tier, "deny", "", False,
                       f"{tool} ditolak karena kontrol OS dimatikan",
                       "osControl.enabled=false di config.json")

    def deny(summary, reason, at_tier=None):
        return _result(tier if at_tier is None else at_tier, "deny", "", False, summary, reason)

    def check_file_path(raw_path, verb):
        """(resolved_str, error_result|None) untuk tool file."""
        if raw_path is None or str(raw_path).strip() == "":
            return None, deny(f"{verb}: path tidak diisi", "argumen path wajib diisi")
        resolved = resolve_candidate(raw_path, roots)
        if is_sensitive_path(str(raw_path)) or is_sensitive_path(str(resolved)):
            return None, deny(f"{verb} file sensitif: {resolved}",
                              "path sensitif (kredensial/rahasia) selalu ditolak")
        if not is_path_allowed(str(raw_path), roots):
            return None, deny(f"{verb} di luar roots: {resolved}",
                              "path di luar roots yang diizinkan: " + ", ".join(roots))
        return str(resolved), None

    # --- Tier 0: baca-saja -------------------------------------------------
    if tool == "os_system_info":
        return _result(0, "auto", "", False, "Melihat info sistem", "baca-saja")
    if tool == "os_list_processes":
        filt = str(args.get("filter", "")).strip()
        suffix = f" (filter: {filt})" if filt else ""
        return _result(0, "auto", "", False, f"Melihat daftar proses{suffix}", "baca-saja")
    if tool == "os_window_list":
        return _result(0, "auto", "", False, "Melihat daftar jendela terbuka", "baca-saja")
    if tool == "os_list_dir":
        raw = _arg(args, "path") or roots[0]
        resolved, error = check_file_path(raw, "Melihat isi folder")
        if error:
            return error
        return _result(0, "auto", "", False, f"Melihat isi folder {resolved}", "di dalam roots")
    if tool == "os_read_file":
        resolved, error = check_file_path(_arg(args, "path"), "Membaca file")
        if error:
            return error
        return _result(0, "auto", "", False, f"Membaca file {resolved}", "di dalam roots, tidak sensitif")

    # --- Tier 1/2/3: file --------------------------------------------------
    if tool == "os_write_file":
        resolved, error = check_file_path(_arg(args, "path"), "Menulis file")
        if error:
            return error
        chars = len(str(args.get("content", "")))
        pattern = f"write:{Path(resolved).parent}"
        exists = os.path.lexists(resolved)
        if exists:
            return _maybe_always(cfg, _result(
                2, "approval", pattern, True,
                f"Menimpa file yang sudah ada {resolved} ({chars} karakter)",
                "overwrite file yang sudah ada butuh approval"))
        return _result(1, "auto", pattern, True,
                       f"Menulis file baru {resolved} ({chars} karakter)",
                       "file baru di dalam roots")

    if tool == "os_move":
        src, error = check_file_path(_arg(args, "src", "source", "from"), "Memindahkan dari")
        if error:
            return error
        dst, error = check_file_path(_arg(args, "dst", "destination", "to"), "Memindahkan ke")
        if error:
            return error
        if os.path.lexists(dst):
            return _result(3, "approval", "", False,
                           f"Memindahkan {src} menimpa {dst} yang sudah ada",
                           "move dengan overwrite butuh approval dan tidak bisa always-allow")
        return _result(1, "auto", "", False,
                       f"Memindahkan {src} ke {dst}",
                       "di dalam roots, tanpa overwrite")

    if tool == "os_delete_trash":
        raw = _arg(args, "path")
        resolved, error = check_file_path(raw, "Membuang ke Recycle Bin")
        if error:
            return error
        if any(os.path.normcase(resolved) == os.path.normcase(str(resolve_candidate(r)))
               for r in roots):
            return deny(f"Membuang root itu sendiri: {resolved}",
                        "folder root tidak boleh dibuang", at_tier=3)
        return _result(3, "approval", "", False,
                       f"Membuang {resolved} ke Recycle Bin",
                       "hapus butuh approval dan tidak bisa always-allow")

    # --- Clipboard ---------------------------------------------------------
    if tool == "os_clipboard_write":
        chars = len(str(args.get("text", "")))
        return _result(1, "auto", "", False,
                       f"Menulis {chars} karakter ke clipboard",
                       "isi clipboard tidak dicatat")
    if tool == "os_clipboard_read":
        return _result(2, "approval", "", False,
                       "Membaca isi clipboard",
                       "clipboard bisa berisi rahasia; approval tiap kali")

    # --- Screenshot & input (opt-in) ---------------------------------------
    if tool == "os_screenshot":
        if not cfg["screenshot"]:
            return deny("Screenshot layar ditolak",
                        "screenshot belum di-opt-in: set osControl.screenshot=true di config.json",
                        at_tier=2)
        return _result(2, "approval", "", False,
                       "Mengambil screenshot layar",
                       "layar bisa berisi rahasia; approval tiap kali")
    if tool in _INPUT_TOOLS:
        summaries = {
            "os_click": f"Klik {args.get('button', 'left')} di ({args.get('x')}, {args.get('y')})"
                        + (" dua kali" if args.get("double") else ""),
            "os_mouse_move": f"Gerakkan mouse ke ({args.get('x')}, {args.get('y')})",
            "os_type_text": f"Mengetik {len(str(args.get('text', '')))} karakter",
            "os_key_press": f"Menekan tombol {str(args.get('key', ''))[:40]}",
        }
        if not cfg["input"]:
            return deny(summaries[tool] + " ditolak",
                        "input mouse/keyboard belum di-opt-in: set osControl.input=true di config.json",
                        at_tier=2)
        return _result(2, "approval", "", False, summaries[tool],
                       "input mengendalikan komputer; approval tiap kali")

    # --- Proses ------------------------------------------------------------
    if tool == "os_kill_process":
        try:
            pid = int(args.get("pid"))
        except (TypeError, ValueError):
            return deny("Mematikan proses: pid tidak valid", "pid wajib bilangan bulat", at_tier=2)
        if pid <= 4 or pid == os.getpid():
            return deny(f"Mematikan proses pid {pid} ditolak",
                        "pid sistem/proses ini sendiri tidak boleh dimatikan", at_tier=2)
        force = " paksa" if args.get("force") else ""
        return _result(2, "approval", "", False,
                       f"Mematikan proses pid {pid}{force}",
                       "approval tiap kali")

    # --- Buka aplikasi -----------------------------------------------------
    if tool == "os_open_app":
        app = _arg(args, "app", "name", "path")
        if app is None or str(app).strip() == "":
            return deny("Membuka aplikasi: nama tidak diisi", "argumen app wajib diisi", at_tier=2)
        app_text = str(app).strip()
        if any(c in app_text for c in ";&|><`\n\r"):
            return deny(f"Membuka aplikasi {app_text} ditolak",
                        "nama aplikasi mengandung karakter shell", at_tier=2)
        if Path(app_text).suffix.lower() in _SCRIPT_EXTS:
            return deny(f"Membuka {app_text} ditolak",
                        "file skrip/shortcut tidak boleh dibuka langsung", at_tier=2)
        extra = args.get("args") or []
        extra_text = f" dengan argumen {extra}" if extra else ""
        pattern = f"app:{app_text.lower()}"
        if _app_allow_match(app_text, cfg["appAllow"]):
            return _result(1, "auto", pattern, True,
                           f"Membuka aplikasi {app_text}{extra_text}",
                           "ada di appAllow")
        return _maybe_always(cfg, _result(
            2, "approval", pattern, True,
            f"Membuka aplikasi {app_text}{extra_text}",
            "tidak ada di appAllow"))

    # --- Shell -------------------------------------------------------------
    if tool == "os_shell":
        argv = args.get("argv")
        if (not isinstance(argv, (list, tuple)) or not argv
                or not all(isinstance(a, str) and a != "" for a in argv)):
            return deny("Menjalankan perintah: argv tidak valid",
                        "argv wajib daftar string tidak kosong", at_tier=2)
        argv = [str(a) for a in argv]
        shown = " ".join(_redact_argv(argv))
        cwd = args.get("cwd")
        if cwd:
            _, error = check_file_path(cwd, "Menjalankan perintah dengan cwd")
            if error:
                return error
        denied = shell_denied(argv)
        if denied:
            return deny(f"Menjalankan perintah {shown} ditolak", denied, at_tier=2)
        sensitive = _argv_sensitive_token(argv)
        if sensitive:
            return deny(f"Menjalankan perintah {shown} ditolak",
                        f"argumen menunjuk file sensitif: {sensitive}", at_tier=2)
        program = _program_name(argv[0])
        pattern = f"shell:{program} {argv[1]}" if len(argv) > 1 else f"shell:{program}"
        # Pola always hanya aman bila argumen pertama spesifik, bukan flag
        # pengeksekusi kode dan bukan program telanjang.
        allow_always = len(argv) > 1 and argv[1].lower() not in _CODE_FLAGS
        if program not in _INTERPRETERS and _shell_allow_match(argv, cfg["shellAllow"]):
            return _result(1, "auto", pattern, allow_always,
                           f"Menjalankan perintah {shown}",
                           "cocok prefix shellAllow")
        reason = ("interpreter selalu butuh approval" if program in _INTERPRETERS
                  else "tidak cocok shellAllow")
        return _maybe_always(cfg, _result(
            2, "approval", pattern, allow_always,
            f"Menjalankan perintah {shown}", reason))

    # Tidak terjangkau: semua tool di OS_TOOLS tertangani di atas.
    return deny(f"Tool {tool} ditolak", "tidak ada aturan klasifikasi", at_tier=3)


def _maybe_always(cfg, result):
    """Naikkan approval jadi auto bila polanya ada di alwaysAllow."""
    if (result["action"] == "approval" and result["allowAlways"] and result["pattern"]
            and any(os.path.normcase(p) == os.path.normcase(result["pattern"])
                    for p in cfg["alwaysAllow"])):
        result = dict(result)
        result["action"] = "auto"
        result["reason"] = f"pola '{result['pattern']}' ada di alwaysAllow"
    return result
