# Audit REA + optimalisasi v4.3.0 (15 Des 2026)

Analisis mendalam memakai REA 7.1.0 (`rea-agents`, provider Ghidra 12.2,
JDK 25, heap 1G — wiring `~/TOOLS.md`), diverifikasi dulu di
`~/tools/rea-test/hello` (`rea analyze --provider ghidra` exit 0).
Target binary diambil dari `kj564/snapgent-connector` main
(`563fe7e`), **dianalisis statis, tidak dijalankan**.

## Temuan REA: bridge.exe / vscode_mcp.exe

| | bridge.exe | vscode_mcp.exe | pengganti di zip |
|---|---|---|---|
| Ukuran | 40.744.477 B | 8.407.299 B | bridge.py 62.883 B, vscode_mcp.py 35.083 B |
| Format | PyInstaller, Python 3.14, 2.561 member, terekstrak 102 MB | PyInstaller, Python 3.14 | Python 3 + `websockets`/`aiohttp` |
| Bytecode inti | `bridge` 94.698 B, versi **3.9.14** polos | `vscode_mcp` 51.815 B | 3.9.14+muse-roblox |
| Isi bundle | numpy+OpenBLAS ±21 MB, PIL ±13 MB, pydantic_core 5,4 MB, pygments 4,2 MB — bridge.py hanya import stdlib + websockets/aiohttp, jadi ini bloat lingkungan build | python314.dll + libcrypto dominan | — |

Perilaku dari string bytecode terekstrak (`rea extract-artifact` +
`rea audit-release-exposure`, format terdeteksi `pyinstaller`,
payload `exposed/low` karena bisa diekstrak siapa pun):

- **bridge.exe** ternyata sudah punya origin gate
  (`EXTENSION_ORIGIN_SCHEMES`, `_origin_allowed`, `ZS_BRIDGE_EXTRA_ORIGINS`)
  dan Roblox (`get_studio_state`, `RobloxStudioBeta.exe`) — lebih baru
  dari yang diklaim komentar lama. Yang **tidak ada** di exe:
  `ZS_BRIDGE_EXTENSION_IDS` (lock ke satu extension),
  `ZS_BRIDGE_ALLOW_ADD_SERVER` (gate add_server stdio), dan HTTP MCP
  (`MCPHttpServer`/`transport` absen — terkonfirmasi exe tidak support
  HTTP, makanya HTTP MCP hidup di extension).
- **vscode_mcp.exe** lebih tua dari `vscode_mcp.py`: ada `run_command`,
  **tidak ada** `run_terminal`, tidak ada `ZS_WORKSPACE`.

Kesimpulan: jalur Python di zip bukan cuma lebih ringan (±49 MB exe
diganti ±98 KB script), tapi juga satu-satunya yang punya gate
keamanan terbaru. Syaratnya tetap: rename `bridge.exe`/`vscode_mcp.exe`
lama supaya `start.bat` tidak memilih exe.

## Optimalisasi yang diterapkan di v4.3.0

Keamanan (dari audit bridge):

- `MCPHttpServer` di bridge **dihapus** (−97 baris): HTTP MCP hanya di
  extension. Menutup SSRF + penimpaan config lewat `add_server` HTTP
  tanpa gate/validasi URL di bridge. Entry `transport:"http"` lama di
  `config.json` diabaikan dengan log jelas.
- Server bawaan `vscode`/`roblox`/`memory` tidak bisa ditimpa/dihapus
  lewat `add_server`/`remove_server`.
- Pesan timeout bridge eksplisit ("mungkin masih berjalan, jangan
  retry side-effect membabi buta"), tidak lagi string kosong.
- Frame WebSocket maks 128 MB → 16 MB.
- `run_command` tidak lagi diiklankan sebagai tool (duplikat longgar
  `run_terminal`); docstring `run_terminal` jujur: terminal penuh,
  blocklist hanya menangkap ejaan destruktif tertentu, bukan sandbox.
  Timeout `run_terminal` di-clamp 1–300 detik di fungsi.

Performa:

- HTTP MCP connect paralel (`Promise.allSettled`) + dedupe startup;
  satu server mati tidak menahan yang lain. Accept JSON+SSE, parse
  respons SSE, simpan `Mcp-Session-Id`.
- `studio_status` di-cache 8 detik + singleflight di bridge
  (sebelumnya tiap heartbeat 10 detik per klien = spawn `tasklist` +
  tool call).
- Root VS Code di-cache 2 detik (`read_files` 50 file: 50× probe
  `tasklist`+parse `storage.json` → 1×).
- `read_file` baca terbatas (bukan file utuh lalu potong);
  `search_files` skip file >2 MB/biner, maks 2.000 file dipindai.
- Hasil tool vscode tidak lagi dikirim dua kali
  (`content` + `structuredContent`) — payload pipe ±½.

UI/UX (redesign):

- Popup: status 4 tile sekali lihat (Bridge/VS Code/Roblox/GitHub +
  jumlah tools + aksi berikutnya), preset GitHub PAT jalur utama,
  error bahasa manusia + tombol Test per server, Restart/Settings
  disembunyikan di "Lanjutan", field OAuth/homepage tidak ada di
  permukaan. Screenshot sebelum/sesudah dibuat headless (Playwright).
- Bar overlay di muse.ai/meta.ai: bahasa visual sama dengan popup
  (radius 12px, satu aksen, chip tool lebih bersih), tanpa ubah DOM.

## Delta ukuran (sebelum → sesudah, byte)

- Payload content script per tab muse.ai: 626.739 → 515.175 B
  (**−111.564 B, −17,8%**), terutama antislop lazy-load (−98.823 B/tab)
  + CSS provider mati dibuang (overlay.css 74.955 → 63.752 B).
- Folder extension 741.367 → 729.089 B (fitur baru preset/skill/UI
  menambah, diet di atas mengurangi; payload per tab yang turun besar).
- bridge.py 66.025 → 62.883 B; vscode_mcp.py 34.562 → 35.083 B
  (cache/cap, dibayar payload hasil ±½).
- Broadcast status: hanya saat berubah, dihitung sekali; popup poll
  2 dtk → fallback 10 dtk (push utama).
- Berikutnya bila mau lebih ringan lagi: build step minify
  (estimasi audit payload → ±243 KB, −61%) dan throttle placeBar rAF
  + gate interval 200 ms — keduanya butuh verifikasi live DOM muse.ai
  dulu, sengaja tidak dilakukan membabi buta di v4.3.0.

## Belum terverifikasi di laptop user

Reload extension 4.3.0 + popup/bar tampil benar di Chrome-nya,
connect GitHub PAT asli, round-trip tool pertama, DOM muse.ai,
deteksi Roblox Studio MCP, dan apakah yang jalan benar `bridge.py`
3.9.14+muse-roblox (bukan exe lama).
