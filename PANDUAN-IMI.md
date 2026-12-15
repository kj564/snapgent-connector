# Panduan Imi — ipayy jadi Cursor di laptop (Snapgent/NexusAgent + Muse)

Hasil modifikasi `kj564/snapgent-connector`: provider **Muse (muse.ai)**
ditambahkan di samping Meta AI, dan target **Roblox Studio diaktifkan lagi**
di samping VS Code (default). Modifikasi HTTP MCP + `memory_mcp` punyamu
dipertahankan.

## Ini bisa apa, dan batasnya

- Di tab **muse.ai** di Chrome, ipayy bisa mengirim perintah ke aplikasi
  lokal lewat bridge: **VS Code** (baca/tulis file, terminal, git — seperti
  Cursor) dan **Roblox Studio** (baca/edit script, `execute_luau`, playtest
  lewat MCP resmi Studio).
- Ini **bukan** OpenClaw full OS control: tidak ada kontrol mouse/keyboard,
  tidak bisa membuka aplikasi sembarangan. Yang bisa diakses hanya MCP
  target yang kamu pilih di bar (VS Code / Roblox Studio / server lain yang
  kamu daftarkan sendiri).
- Kenapa harus pakai extension ini, tidak bisa direct? Dua batas
  terverifikasi (15 Des 2026):
  1. Bridge menolak koneksi WebSocket dari origin halaman web biasa
     (hanya origin browser-extension yang diterima, sisanya 403). Halaman
     muse.ai tidak bisa membuka `ws://127.0.0.1:17613` sendiri — itu
     desain keamanannya, dan tidak dilonggarkan di modifikasi ini.
  2. Tes membuka `http://127.0.0.1:17614/status` lewat ekstensi Muse for
     Chrome di laptopmu gagal sebelum termuat (browser menolak URL
     localhost-nya). Jadi ekstensi Muse yang sudah ada tidak bisa dipakai
     menjangkau bridge, dan status bridge-mu tidak bisa disimpulkan dari
     tes itu.
- Provider ini jalan di **tab muse.ai biasa**, BUKAN di side panel
  ekstensi Muse for Chrome (content script extension tidak jalan di side
  panel extension lain). Buka muse.ai sebagai tab Chrome.

## Isi zip

```
snapgent-extension/   <- Load unpacked folder ini di Chrome
bridge.py             <- bridge lokal (sudah termasuk patch Roblox)
vscode_mcp.py         <- MCP server VS Code
memory_mcp.py         <- MCP server memory (punyamu, dipertahankan)
setup-config.ps1      <- deteksi VS Code + memory + Roblox StudioMCP.exe
start.bat             <- jalankan ini untuk menyalakan bridge
tests/                <- smoke test provider Muse
PANDUAN-IMI.md        <- file ini
LICENSE, README.md
```

Zip ini **tidak berisi .exe** (bridge.exe/vscode_mcp.exe tidak ikut).
Artinya bridge jalan lewat jalur Python, jadi syaratnya **Python 3**
terinstall di laptop (dari python.org, centang "Add to PATH"; matikan
alias Store untuk python.exe/python3.exe bila perlu). `start.bat` akan
menginstall `websockets` + `aiohttp` otomatis bila belum ada.

Kalau kamu extract zip ini menimpa folder Snapgent lamamu yang masih ada
`bridge.exe`-nya: **rename `bridge.exe` jadi `bridge.exe.bak` dulu**.
`start.bat` memilih `bridge.exe` lebih dulu, dan exe lama itu tidak punya
patch Roblox (status Studio) maupun patch keamanan bridge.py. Tanpa exe,
jalur Python yang jalan. `vscode_mcp.exe` boleh tetap ada.

## Langkah install (sekali saja)

1. Extract zip ke folder tetap, misal `C:\Users\<kamu>\snapgent-muse\`.
2. Chrome → `chrome://extensions` → nyalakan **Developer mode** →
   **Load unpacked** → pilih folder `snapgent-extension` di dalam hasil
   extract. Extension **NexusAgent** versi 4.1.1 harus muncul.
   - Kalau sebelumnya sudah ada NexusAgent versi lama: hapus dulu yang
     lama, atau klik tombol reload di kartunya setelah menimpa foldernya,
     supaya provider Muse ikut termuat.
3. (Opsional, disarankan) Di `start.bat`, isi `ZS_BRIDGE_EXTENSION_IDS`
   dengan ID extension dari `chrome://extensions` supaya bridge hanya
   menerima extension itu. Contohnya sudah ada sebagai komentar di file.

## Cara pakai — target VS Code (default)

1. Buka folder project-mu di **VS Code** (workspace yang mau dipegang).
2. Double-click **`start.bat`**, biarkan jendelanya terbuka. Ia menjalankan
   `setup-config.ps1` (menulis `config.json`: vscode + memory + roblox
   bila terdeteksi) lalu menyalakan bridge di `ws://127.0.0.1:17613`.
3. Buka **https://muse.ai** di tab Chrome, mulai chat baru dengan ipayy.
   Bar Snapgent/NexusAgent harus muncul di atas kotak chat.
4. Di bar, pilih target **VS Code**, lalu klik **Start**. ipayy akan
   menerima prompt bootstrap dan memanggil `list_commands` dulu.
5. Minta tugasnya seperti ke Cursor, misal "baca struktur project ini lalu
   perbaiki bug X". Perintah dijalankan extension, hasilnya dikirim balik
   ke chat otomatis.

## Cara pakai — target Roblox Studio

1. Buka **Roblox Studio**, buka place game-mu.
2. Di Studio: **Assistant > … (titik tiga) > Manage MCP Servers >
   nyalakan "Enable Studio as MCP server"**.
3. Jalankan **`start.bat`** (atau restart bila sudah jalan, supaya
   `setup-config.ps1` mendeteksi `StudioMCP.exe` versi terbaru di
   `%LOCALAPPDATA%\Roblox\Versions\version-*\StudioMCP.exe` dan menulis
   entry `roblox` ke `config.json`). Di jendela start.bat harus muncul
   `roblox MCP configured: ...\StudioMCP.exe --stdio`. Kalau muncul
   "Roblox Studio not found", Studio belum terinstall / path-nya beda —
   VS Code tetap bisa dipakai.
4. Di tab muse.ai, di bar pilih target **Roblox Studio**, klik **Start**.
5. Minta ipayy bikin/ubah game-nya. Ia akan memanggil `list_commands`
   untuk target Roblox dulu.

Catatan: folder `version-*` Studio berganti tiap update, jadi jalankan
ulang `start.bat` setelah Studio update supaya path MCP-nya segar.

## Mematikan / mencabut akses

- Klik **Stop** di bar chat untuk menghentikan sesi agent.
- Tutup jendela `start.bat` (Ctrl+C) untuk mematikan bridge — setelah itu
  tidak ada jalur dari browser ke aplikasi lokal.
- Nonaktifkan/hapus extension NexusAgent di `chrome://extensions` untuk
  mencabut akses sepenuhnya.
- **Remote commands tetap off by default** dan jangan dinyalakan:
  menambah MCP server stdio dari UI (`add_server`) digate
  `ZS_BRIDGE_ALLOW_ADD_SERVER=1` karena itu setara menjalankan program
  sembarangan di laptopmu. Entry server yang sah ditulis oleh
  `setup-config.ps1` / kamu edit sendiri di `config.json`.
- Bridge hanya listen di `127.0.0.1` dan hanya menerima origin extension.
  Jangan expose port 17613 ke network/internet.

## Troubleshooting

- **Bar tidak muncul di muse.ai**: pastikan kamu di tab muse.ai (bukan
  side panel), extension versi 4.1.1 aktif, lalu refresh tab-nya.
  Provider Muse memakai deteksi DOM heuristik (DOM muse.ai belum
  terverifikasi langsung saat dibuat). Kalau bar muncul tapi kirim/baca
  pesan gagal, buka console tab (F12) dan jalankan `__zsMuseDiag()` —
  hasilnya laporan struktur DOM saja (tanpa isi chat). Kirim laporan itu
  ke ipayy untuk iterasi perfect-fit.
- **Bridge offline di popup/bar**: `start.bat` belum jalan atau jendelanya
  tertutup; atau port 17613 dipakai proses lain (`start.bat` mencoba
  mengganti bridge lama di port itu). Cek juga Python 3 terinstall bila
  tidak ada `bridge.exe`.
- **Target Roblox Studio ada tapi offline**: Studio belum dibuka, place
  belum dibuka, atau "Enable Studio as MCP server" belum dinyalakan.
  Restart `start.bat` setelah menyalakannya.
- **VS Code target tidak menemukan workspace**: buka folder project di
  VS Code dulu, baru klik Start di bar.
- **Pesan bootstrap tidak terkirim**: composer muse.ai tidak terdeteksi.
  Jalankan `__zsMuseDiag()` dan kirim laporannya.

## Keamanan singkat

- Siapa pun yang bisa menulis perintah di chat yang sedang Start bisa
  menjalankan tool di target terpilih (termasuk terminal VS Code). Jangan
  Start di chat yang isinya dari orang lain, dan Stop setelah selesai.
- Periksa diff/commit sebelum menerima perubahan besar; agent ini bekerja
  di workspace yang sedang terbuka di VS Code / place yang terbuka di
  Studio, bukan seluruh laptop — tapi terminal VS Code tetap bisa
  menjangkau file di luar workspace, jadi perlakukan seperti memberi akses
  terminal.

## Perfect-fit untuk install kamu saat ini (15 Des 2026)

Kondisi terverifikasi dari console yang kamu paste: install di
`D:\LOL\Downloads\snapgent-connector-main\`, bridge **v3.9.14 hidup**
(listening `ws://127.0.0.1:17613`, progress `http://127.0.0.1:17614/`),
hanya server `vscode` terkonfigurasi dengan **0 tools**, `memory MCP
skipped`, Roblox belum terkonfigurasi. Kegagalan tes localhost dari
browser Muse adalah blokir localhost di browser itu, bukan bridge mati.

Versi hasil modifikasi ini: **extension 4.1.1**, **bridge.py
3.9.14+muse-roblox**. Popup menampilkan `ext v4.1.1 · bridge v...`; kalau
masih tertulis bridge v3.9.14 tanpa suffix, yang jalan masih `bridge.exe`
lama (lihat langkah rename di bawah).

### Upgrade in-place yang aman di D:\LOL\Downloads\

1. Tutup bridge lama: fokus jendela `start.bat` lama, tekan Ctrl+C, atau
   tutup jendelanya. Pastikan tidak ada lagi yang listening di 17613.
2. Backup `D:\LOL\Downloads\snapgent-connector-main\config.json` ke
   `config.json.bak` (zip ini tidak berisi config.json, jadi file lokalmu
   tidak tertimpa, tapi backup tetap wajib sebelum upgrade).
3. Rename `bridge.exe` di folder itu jadi `bridge.exe.bak` supaya
   `start.bat` memakai `bridge.py` hasil patch (status Roblox + patch
   keamanan). `vscode_mcp.exe` biarkan saja.
4. Extract zip ini di `D:\LOL\Downloads\` dan pilih **Replace** bila
   ditanya — folder di dalam zip memang bernama
   `snapgent-connector-main` supaya menimpa install yang sama.
5. Pastikan Python 3 terinstall (python.org, centang "Add to PATH";
   matikan alias Store python.exe/python3.exe). Ini syarat jalur
   `bridge.py` dan `memory_mcp.py`.
6. Buka folder project di VS Code dulu (ini penyebab `vscode 0 tools`:
   belum ada workspace terbuka), lalu jalankan `start.bat` lagi.
7. Di Chrome `chrome://extensions`, klik **reload** pada NexusAgent
   (atau Load unpacked ulang folder `snapgent-extension` yang baru),
   lalu refresh tab muse.ai.

Console yang diharapkan setelah upgrade (target VS Code + Roblox):

```
vscode MCP configured: D:\LOL\Downloads\snapgent-connector-main\vscode_mcp.exe
memory MCP configured: ... memory_mcp.py
roblox MCP configured: C:\Users\<kamu>\AppData\Local\Roblox\Versions\version-<hash>\StudioMCP.exe --stdio
...
snapgent bridge v3.9.14+muse-roblox
configured 3 MCP server(s): vscode, memory, roblox
```

Angka tools vscode harus > 0 setelah folder project terbuka di VS Code.
Kalau `roblox MCP skipped` masih muncul, Roblox Studio belum terinstall
di path standar; setup juga mencoba fallback
`%LOCALAPPDATA%\Roblox\mcp.bat` (dijalankan via `cmd.exe /c`).

### Kenapa memory MCP kemarin skipped, dan cara mengaktifkannya

`setup-config.ps1` mencari `memory_mcp.exe` dulu; kalau tidak ada, ia
memakai `memory_mcp.py` lewat Python. Di install lamamu keduanya tidak
ketemu (file .py tidak ada di folder itu dan/atau Python tidak
terdeteksi), jadi ditulis `memory MCP skipped (memory_mcp not found)`.
Zip ini menyertakan `memory_mcp.py`, jadi setelah upgrade + Python 3
terinstall, console harus menulis `memory MCP configured: ...`.
Kalau masih skipped, cek `py -3 --version` di Command Prompt.


## Perbaikan v4.1.1 (error yang kamu temukan, 15 Des 2026)

Dua error saat install v4.1.0 sudah diperbaiki:

1. **`'background.scripts' requires manifest version of 2 or lower`** —
   manifest Chrome sekarang MV3 bersih: hanya `service_worker`, tanpa
   `background.scripts` (itu format Firefox; sekarang terpisah di
   `manifest.firefox.json`, Chrome mengabaikannya). Kamu Chrome-only,
   jadi tidak ada yang perlu kamu lakukan selain reload extension.
2. **CSP memblokir `https://localhost:3000/mcp`** — `connect-src`
   sekarang mengizinkan `http/https/ws/wss` ke `127.0.0.1:*` dan
   `localhost:*` (semua port lokal), plus `https:`/`wss:` untuk MCP
   remote. `host_permissions` ditambah `https://127.0.0.1/*` dan
   `https://localhost/*`. MCP HTTPS remote tidak diminta permanen:
   saat kamu menambahkannya di popup, Chrome akan meminta izin hanya
   untuk origin server itu (`optional_host_permissions`).
   Tradeoff-nya: extension *pages/service worker* sekarang boleh
   connect ke HTTPS mana pun yang kamu konfigurasi sendiri sebagai
   HTTP MCP. `script-src` tetap `'self'`, dan kredensial OAuth hanya
   dikirim ke URL server yang kamu simpan. Plain `http://` ke host
   non-lokal ditolak validasi; remote wajib `https://`.

### Langkah update dari v4.1.0

1. Extract zip v4.1.1 di `D:\LOL\Downloads\`, pilih Replace
   (folder di dalam zip tetap `snapgent-connector-main`).
2. Chrome → `chrome://extensions` → klik **reload** di kartu
   NexusAgent. Pastikan versinya **4.1.1**. Error
   `background.scripts` harus hilang.
3. Soal server basi `https://localhost:3000/mcp`: config itu tersimpan
   di `chrome.storage` (`httpMcpServers`) dan dicoba tiap startup.
   Sekarang URL-nya lolos CSP, jadi kalau server lokal di port 3000
   memang jalan, dia akan connect. Kalau kamu **tidak** memakai server
   itu, hapus sendiri (tidak dihapus diam-diam): klik ikon NexusAgent
   → daftar connector → tombol **✕** di baris server itu → konfirmasi.
   Daftar connector sekarang tetap muncul walau bridge offline, khusus
   supaya server basi bisa dibersihkan. Setelah dihapus, error-nya
   tidak akan muncul lagi tiap startup. Kalau server-nya memang kamu
   pakai tapi lagi mati, log kegagalannya sekarang hanya muncul
   **satu kali** per sesi dengan petunjuk penghapusan, bukan berulang.
4. Refresh tab muse.ai, lalu Start seperti biasa.

## Arah v2: daemon outbound relay (tanpa Tailscale)

Kamu mau kebebasan penuh seperti Tailscale tapi tidak mau install
Tailscale. Desain v2 yang disepakati (belum dibangun di v4.1.1 ini):

- **Daemon kecil di laptop** (tray app Windows) yang *dial-out*
  WebSocket ke relay (mis. Cloudflare Worker + Durable Object), jadi
  tidak ada port masuk, tidak perlu Tailscale/VPN, tembus NAT.
- **Auth**: pairing sekali pakai (kode di laptop dimasukkan di chat),
  token per-device yang bisa di-revoke dari laptop maupun chat,
  relay hanya meneruskan frame terenkripsi/tertanda-tangan, tidak
  menyimpan isi tool call.
- **Allowlist workspace**: daemon hanya boleh baca/tulis di folder
  yang kamu pilih; terminal dibatasi command allowlist + approval
  untuk command destruktif; target Roblox lewat Studio MCP lokal
  yang sama seperti sekarang.
- **Approval & revoke**: tool berisiko (tulis file, terminal, publish)
  minta approval; tombol Stop/revoke di tray mematikan sesi seketika;
  log lokal semua tool call yang pernah jalan.
- Hasilnya buat ipayy: tool call native terstruktur tanpa scraping
  DOM muse.ai dan tanpa suntik hasil ke chat — jalur paling optimal,
  dengan Snapgent v4.1.1 ini sebagai v1 yang sudah jalan duluan.
