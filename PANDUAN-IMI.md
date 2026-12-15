# Panduan Imi — ipayy kendali penuh laptop, standalone (Snapgent/NexusAgent + Muse)

Hasil modifikasi `kj564/snapgent-connector`: provider **Muse (muse.ai)**
ditambahkan di samping Meta AI. **Sejak v4.5.0 agent ini standalone:
VS Code bukan syarat, bukan target default, bukan pusat UI.** Target
default adalah **Kendali OS** (`os_*`); Roblox Studio dan VS Code adalah
target tambahan opsional yang hanya muncul bila kamu aktifkan sendiri.
Modifikasi HTTP MCP + `memory_mcp` punyamu dipertahankan.

## Ini bisa apa, dan batasnya

- Di tab **muse.ai** di Chrome, ipayy mengendalikan laptopmu langsung
  lewat bridge lokal dan server OS (`os_mcp.py`, 18 tool `os_*`): info
  sistem, proses, buka aplikasi, clipboard, screenshot, file di folder
  yang kamu izinkan, shell, klik/ketik. **Tanpa membuka VS Code sama
  sekali.** Semua lewat approval bertier di bar/popup + audit log +
  tombol Pause.
- Target tambahan opsional: **Roblox Studio** (baca/edit script,
  `execute_luau`, playtest lewat MCP resmi Studio) dan **VS Code**
  (tool editor, hanya bila kamu nyalakan toggle-nya di popup Lanjutan).
- **v4.5.0 standalone** meneruskan kendali penuh OpenClaw-level v4.4.0,
  sepenuhnya lokal via tab. Tanpa Cloudflare, relay, daemon, atau
  Tailscale; tab muse.ai terbuka adalah syaratnya (kamu setuju:
  "gapapa membuka tab"). Detail di bagian v4.5.0 di bawah.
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
bridge.py             <- bridge lokal (policy gate approval + audit OS)
os_policy.py          <- klasifikasi tier approval kendali OS
os_mcp.py             <- MCP server kendali OS (18 tool os_*, stdlib)
optional/vscode_mcp.py <- MCP server VS Code (OPSIONAL, lihat optional/README.md)
memory_mcp.py         <- MCP server memory (punyamu, dipertahankan)
setup-config.ps1      <- daftarkan OS + memory (+ Roblox bila terdeteksi); VS Code hanya via -EnableVsCode
start.bat             <- jalankan ini untuk menyalakan bridge
tests/                <- smoke test provider Muse
skills/               <- skill snapgent-mcp-connect (playbook connect MCP)
PANDUAN-IMI.md        <- file ini
LICENSE, README.md
```

Zip ini **tidak berisi .exe** (bridge.exe/vscode_mcp.exe tidak ikut).
Artinya bridge jalan lewat jalur Python, jadi syaratnya **Python 3**
terinstall di laptop (dari python.org, centang "Add to PATH"; matikan
alias Store untuk python.exe/python3.exe bila perlu). `start.bat` akan
menginstall `websockets` + `aiohttp` otomatis bila belum ada.

Sejak v4.4.0 `start.bat` **memprioritaskan `bridge.py`**; `bridge.exe`
lama hanya fallback bila Python tidak ada, dengan peringatan kendali OS +
approval tidak tersedia di exe lama (audit REA: exe lama tanpa gate
keamanan terbaru). Rename `bridge.exe` jadi `bridge.exe.bak` tetap
disarankan supaya tidak ada keraguan jalur mana yang jalan.

## Langkah install (sekali saja)

1. Extract zip ke folder tetap, misal `C:\Users\<kamu>\snapgent-muse\`.
2. Chrome → `chrome://extensions` → nyalakan **Developer mode** →
   **Load unpacked** → pilih folder `snapgent-extension` di dalam hasil
   extract. Extension **NexusAgent** versi 4.5.0 harus muncul.
   - Kalau sebelumnya sudah ada NexusAgent versi lama: hapus dulu yang
     lama, atau klik tombol reload di kartunya setelah menimpa foldernya,
     supaya provider Muse ikut termuat.
3. (Opsional, disarankan) Di `start.bat`, isi `ZS_BRIDGE_EXTENSION_IDS`
   dengan ID extension dari `chrome://extensions` supaya bridge hanya
   menerima extension itu. Contohnya sudah ada sebagai komentar di file.

## Cara pakai — standalone Kendali OS (default, tanpa VS Code)

1. **Tutup VS Code total** (tidak wajib ditutup, tapi ini membuktikan
   standalone). Double-click **`start.bat`**, biarkan jendelanya terbuka.
   Ia menjalankan `setup-config.ps1` (menulis `config.json`: `os` +
   `memory`, plus `roblox` bila Studio terdeteksi — **tanpa `vscode`**)
   lalu menyalakan bridge di `ws://127.0.0.1:17613`.
2. Buka **https://muse.ai** di tab Chrome, mulai chat baru dengan ipayy.
   Bar NexusAgent muncul dan chat kosong **auto-start sendiri** begitu
   bridge + kendali OS siap. Target di bar tertulis **Kendali OS**.
3. Minta tugasnya, misal "cek info sistem laptopku" atau "baca file
   Documents\\catatan.txt lalu ringkas". File/shell langsung lewat tool
   `os_*`; aksi berisiko memunculkan kartu approval — baca perintah
   persisnya sebelum Izinkan.

### VS Code opsional (hanya bila kamu mau tool editornya)

VS Code tidak terdaftar secara default dan `vscode_mcp.py` pindah ke
`optional/`. Mengaktifkannya: klik ikon NexusAgent → **Lanjutan** →
nyalakan toggle **VS Code (opsional)**, lalu buka folder project di
VS Code dan pilih target VS Code di bar. Matikan toggle-nya untuk
kembali standalone murni. Config lama yang sudah punya entry `vscode`
tidak dihapus diam-diam oleh setup — entry itu tetap jalan sampai kamu
matikan sendiri lewat toggle. Entry custom buatanmu sendiri juga tidak
pernah dihapus toggle; edit `config.json` manual untuk yang itu.
Detail: `optional/README.md`.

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
   Kendali OS standalone tetap jalan penuh.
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
- **Target VS Code opsional tidak menemukan workspace**: itu hanya
  untuk target tambahan VS Code — buka folder project di VS Code dulu.
  Target default Kendali OS tidak butuh itu.
- **Pesan bootstrap tidak terkirim**: composer muse.ai tidak terdeteksi.
  Jalankan `__zsMuseDiag()` dan kirim laporannya.

## Keamanan singkat

- Siapa pun yang bisa menulis perintah di chat yang sedang Start bisa
  menjalankan tool kendali OS (termasuk shell yang kamu approve). Jangan
  Start di chat yang isinya dari orang lain, dan Stop setelah selesai.
- Periksa diff/commit sebelum menerima perubahan besar; agent ini bekerja
  di folder yang kamu izinkan di popup (default Documents + Downloads)
  untuk tool file; shell yang kamu approve tetap bisa menjangkau lebih
  jauh, jadi perlakukan approval shell seperti memberi akses terminal.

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

## Connect MCP server — GitHub tanpa OAuth App/homepage (v4.2.0, UI baru di v4.3.0)

Bingung soal OAuth + homepage URL? Untuk GitHub, kamu **tidak perlu**
bikin OAuth App, homepage URL, atau callback URL sama sekali. Login
OAuth 1-klik GitHub MCP hanya untuk host yang punya GitHub/OAuth App
terdaftar (mis. VS Code). Extension ini tidak terdaftar, jadi jalurnya
sama seperti Cursor/Claude Code: **fine-grained PAT** sebagai
`Authorization: Bearer`. Field Client ID/Client Secret lama di popup
sekarang disembunyikan di bagian "Lanjutan (lama)" — GitHub tidak
memakainya.

Cara connect GitHub (sekali saja):

1. Buat fine-grained PAT di
   https://github.com/settings/personal-access-tokens/new — scope
   minimal **read-only dulu**, expiry pendek (mis. 30 hari). Tambah
   izin write hanya kalau memang perlu.
2. Klik ikon **NexusAgent** → **Connector MCP** → **+ Tambah** →
   preset **GitHub**. Nama `github` dan URL
   `https://api.githubcopilot.com/mcp/` sudah terisi.
3. Paste PAT ke field token → **Connect** → setujui izin Chrome untuk
   `https://api.githubcopilot.com` (izin per-origin, bukan semua situs).
4. Berhasil: baris `github` hijau + jumlah tools + "token tersimpan".
   Gagal: pesan error muncul di bawah nama server — **401** = token
   ditolak/expired, **403** = scope kurang, **404** = URL salah,
   tidak bisa connect = server/izin host. Perbaiki lalu klik **Test**
   di baris server itu.

Preset lain: **Localhost** untuk server MCP lokalmu
(`http://127.0.0.1:3000/mcp`, ganti port/path sesuai servermu; token
kosongkan kalau tidak diminta) dan **Custom** untuk URL https lain.
Semua server HTTP sekarang connect **paralel** saat startup, jadi satu
server mati tidak menahan yang lain.

Keamanan token: PAT hanya disimpan di `chrome.storage.local` di
browser laptopmu, hanya dikirim ke URL server itu sendiri, tidak
pernah ditampilkan lagi di UI/log/status (status hanya menulis
"token tersimpan"), dan field-nya dikosongkan setelah Connect.
Jangan paste PAT ke chat. Cabut akses: hapus connector (✕) di popup
dan/atau revoke token-nya di GitHub. Playbook lengkapnya ada di
`skills/snapgent-mcp-connect/SKILL.md` di dalam zip ini.

Update: extract zip v4.3.0 di `D:\LOL\Downloads\` (Replace),
reload NexusAgent di `chrome://extensions`, pastikan versi **4.3.0**.

## v4.3.0: UI baru + audit REA + optimalisasi

Popup didesain ulang: status Bridge/VS Code/Roblox/GitHub sekali
lihat, preset GitHub PAT sebagai jalur utama, error bahasa manusia
+ tombol Test, fitur jarang dipakai disembunyikan di "Lanjutan".
Bar di tab muse.ai/meta.ai disamakan bahasa visualnya.

Audit mendalam pakai REA terhadap `bridge.exe` (40,7 MB) dan
`vscode_mcp.exe` (8,4 MB) dari repo: keduanya PyInstaller Python
3.14 dengan bloat besar (numpy/PIL/pydantic di bridge.exe), exe
tidak punya gate `ZS_BRIDGE_EXTENSION_IDS`/`ALLOW_ADD_SERVER` dan
tidak support HTTP MCP. Detail + delta optimalisasi ada di
`AUDIT-REA.md` di dalam zip. Yang penting buatmu: pastikan
`bridge.exe` dan `vscode_mcp.exe` lama sudah di-rename, supaya yang
jalan `bridge.py`/`vscode_mcp.py` dari zip ini.


## v4.4.0: kendali penuh OpenClaw-level, sepenuhnya lokal via tab

Keputusanmu 15 Des 2026: tidak ada Cloudflare/relay/daemon/Tailscale,
membuka tab tidak masalah, yang diinginkan optimalisasi + kendali penuh
seperti OpenClaw. Itu yang dibangun di v4.4.0.

### Yang baru

- **Auto-start**: chat kosong di muse.ai/meta.ai langsung mulai sendiri
  saat bridge + target siap, tanpa klik Start. Toggle **Auto-start
  agent** di popup (default nyala). Chat yang sudah berisi tidak pernah
  disuntik bootstrap.
- **Anti-putus**: bridge mati/dinyalakan di tengah sesi → bar jujur
  ("Menyambung ulang…" / "Bridge mati — jalankan start.bat") dan sambung
  ulang sendiri tanpa refresh tab, termasuk setelah service worker
  Chrome tersuspend.
- **Kendali OS lokal** (server `os`, 18 tool `os_*`, selalu tersedia di
  samping target VS Code/Roblox): info sistem, daftar proses/jendela,
  buka aplikasi, clipboard baca/tulis, screenshot, daftar/baca/tulis/
  pindah/hapus-ke-Recycle-Bin file di folder yang kamu izinkan, shell,
  klik/ketik/tombol, matikan proses.
- **Approval bertier** di bar dan popup: baca aman + allowlist jalan
  sendiri; shell/app di luar allowlist, overwrite, baca clipboard,
  screenshot, klik/ketik, matikan proses minta izin per aksi
  (Izinkan sekali / Selalu untuk pola ini / Tolak, kedaluwarsa =
  tolak); hapus file selalu izin per aksi dan hanya ke Recycle Bin;
  file sensitif (`.env`, kredensial, kunci privat), path di luar
  folder izin, dan shell destruktif ditolak selalu.
- **Screenshot dan input klik/ketik default mati.** Nyalakan toggle-nya
  di popup bila mau; tetap approval per aksi.
- **Pause kendali OS** di popup adalah kill switch: semua tool OS
  ditolak seketika sampai kamu lanjutkan.
- **Audit log** `logs/audit.jsonl` berantai hash: setiap keputusan
  tercatat, isi clipboard/teks/file/token tidak pernah masuk. Popup
  bagian Lanjutan menampilkan entri terakhir + status rantai.
- **Pola "selalu"** terlihat di popup dan bisa dicabut satu klik.
  Config ditulis atomik dengan `config.json.bak` cadangan.

### Update dari v4.3.0

1. Tutup bridge lama (Ctrl+C di jendela start.bat), backup `config.json`.
2. Extract zip v4.4.0 di `D:\LOL\Downloads\`, pilih Replace.
3. Jalankan `start.bat` — ia mendaftarkan server `os` dan membuat
   `osControl` default hanya bila belum ada: folder izin Documents +
   Downloads, shellAllow `git status`/`git diff`, appAllow
   notepad/explorer/code, screenshot/input mati. Config lamamu tidak
   ditimpa.
4. Reload NexusAgent di `chrome://extensions`, pastikan versi **4.4.0**
   dan popup menulis `bridge v3.10.0+muse-os`.
5. Uji aman pertama: buka chat kosong muse.ai (harus auto-start), minta
   "cek info sistem laptopku" (tanpa approval), lalu minta perintah
   shell di luar allowlist (kartu approval harus muncul; coba Tolak
   dulu), terakhir tekan Pause dan pastikan tool OS ditolak.

### Batas jujur

- Agent hidup selama tab terbuka dan bridge jalan. Tab tutup/laptop
  sleep = tangan lepas. Always-on tanpa tab butuh relay/daemon yang
  kamu tolak; desainnya disimpan sebagai opsi masa depan di
  `ARSITEKTUR-OPENCLAW-LEVEL.md` §10.
- Shell bukan sandbox: perintah yang kamu approve tetap bisa merusak.
  Approval menampilkan perintah persis; baca sebelum Izinkan.
- Screenshot/input/clipboard/shell Windows asli belum terverifikasi di
  laptopmu sampai kamu uji; kode Windows-nya stdlib `ctypes` dan baru
  teruji logika + simulasi di Linux.
- Studi OpenClaw: repo `openclaw/openclaw` commit `a35f273` (MIT)
  dipelajari pola arsitekturnya; REA 7.1.0 terverifikasi sehat tetapi
  analisis REA langsung ke source repo terblokir ruang clone + cek
  risiko eksekusi, jadi temuan berasal dari file root + docs resmi.
  Detail jujurnya di `ARSITEKTUR-OPENCLAW-LEVEL.md` §1.1. Tidak ada
  kode/branding OpenClaw yang disalin.

## v4.5.0: standalone, tanpa ketergantungan VS Code

Kamu menunjuk v4.4.0: "ini masih memanfaatkan vs code". Benar — setup
mewajibkan server vscode, target default-nya VS Code, auto-start
menunggu workspace editor, tile popup-nya VS Code. Semua itu dicabut:

- **Setup**: `setup-config.ps1` tidak lagi mendaftarkan `vscode`;
  config default hanya `os` (wajib) + `memory` (+ `roblox` bila Studio
  terdeteksi). VS Code hanya via toggle popup Lanjutan atau
  `setup-config.ps1 -EnableVsCode`. Config lama berisi `vscode` tidak
  dihapus/diubah diam-diam.
- **Default**: target bar = **Kendali OS**, auto-start hanya menunggu
  bridge + `os` siap. Target tersimpan `vscode` yang servernya sudah
  tidak ada otomatis pindah ke Kendali OS.
- **Prompt agent** tidak lagi mengasumsikan VS Code/editor/workspace;
  file dan shell langsung lewat `os_*` dengan approval tier yang sama.
- **UI**: tile popup Bridge/Kendali OS/Roblox/GitHub; VS Code hanya
  muncul sebagai toggle opsional di Lanjutan dan sebagai target bar
  bila memang terkonfigurasi.
- **Paket**: `vscode_mcp.py` pindah ke `optional/` (lihat
  `optional/README.md`); paket utama tidak memuatnya di root.

### Update dari v4.4.0 + uji standalone

1. Tutup bridge lama (Ctrl+C), backup `config.json`, extract zip
   v4.5.0 di `D:\LOL\Downloads\` Replace. File `vscode_mcp.py` lama
   di root install-mu tidak tertimpa zip (zip tidak memuatnya di root);
   boleh kamu hapus manual, atau biarkan — tidak dipakai default.
2. **Tutup VS Code total.** Jalankan `start.bat`: console harus
   mendaftarkan `os` + `memory` tanpa baris vscode (kecuali config
   lamamu memang masih punya entry vscode — itu pilihanmu, matikan via
   toggle popup bila mau standalone murni).
3. Reload NexusAgent, pastikan versi **4.5.0** dan popup menulis
   `bridge v3.11.0+muse-os-standalone`, tile kedua **Kendali OS**.
4. Buka chat kosong muse.ai: harus auto-start dengan target Kendali
   OS. Minta "cek info sistem laptopku" — harus jalan tanpa VS Code,
   tanpa approval. Lalu shell di luar allowlist (kartu approval;
   coba Tolak), terakhir Pause.
