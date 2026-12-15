# Arsitektur OpenClaw-Level untuk ipayy di Laptop imi — Jalur Lokal-Tab

Status: **dibangun sebagai v4.4.0, dilanjutkan v4.5.0 standalone tanpa ketergantungan VS Code** (15 Des 2026, imi: "ini masih memanfaatkan vs code"). Keputusan imi yang
mengikat desain ini, persisnya: *"buat apa cloudflare? bukannya ini
sepenuhnya lokal?"*, *"gapapa membuka tab"*, *"saya inginkan adalah
optimalisasi dan kendali penuh seperti openclaw"*, dan standar *"buat
proper sampai proper banget dulu, baru push"*.

Artinya: **tidak ada Cloudflare, relay, daemon, atau Tailscale.** Kendali
penuh dikejar dari dalam tab yang memang dibuka imi. Desain relay/daemon
versi sebelumnya (skor diri 88/100) turun jadi opsi masa depan di §10,
bukan jalur utama.

---

## 1. Pola OpenClaw yang dipelajari (fakta vs inferensi)

Sumber dibaca 15 Des 2026; sebagian dokumentasi komunitas yang merujuk
dokumen resmi OpenClaw. *Fakta* = konsisten di beberapa sumber,
*inferensi* = penafsiran kami untuk konteks ipayy.

- *Fakta:* OpenClaw berpusat pada proses **Gateway** long-running yang
  memiliki sesi, agent loop, tool, channel, dan automasi, melayani
  WebSocket + HTTP di loopback (default `127.0.0.1:18789`)
  ([openclaw.im/docs](https://openclaw.im/docs),
  [clawdocs.org/architecture/overview](https://clawdocs.org/architecture/overview)).
- *Fakta:* **Node** adalah device ter-pairing yang menawarkan kemampuan
  lokal ke Gateway: layar, kamera, lokasi, notifikasi, menjalankan
  command di mesin itu ([clawdocs.org/getting-started/core-concepts](https://clawdocs.org/getting-started/core-concepts)).
- *Fakta:* tool surface `exec` (shell), `read`/`write`/`edit` (file),
  `browser`, memory, messaging; dikontrol profil allow/deny dan mode exec
  (`deny`/`allowlist`/`ask`/`auto`/`full`, default `full` tanpa prompt),
  sandbox default `off` (tool jalan di host dengan izin user)
  ([clawdocs.org/getting-started/core-concepts](https://clawdocs.org/getting-started/core-concepts)).
- *Fakta:* memory Markdown persisten, skill folder `SKILL.md`, heartbeat
  berkala dan cron ([aplite.ai/blog/what-is-openclaw](https://aplite.ai/blog/what-is-openclaw)).
- *Inferensi:* yang membuat OpenClaw terasa "level lain" adalah proses
  selalu hidup + device ter-pairing + tool native di bawah policy.
  Channel chat yang banyak adalah permukaan, bukan intinya.
- *Keputusan kami:* default permisif OpenClaw (exec `full`, sandbox `off`)
  **tidak ditiru**. Default ipayy dibalik: allowlist dulu, approval untuk
  yang berisiko, destruktif tidak pernah auto.

Kami mengambil pola arsitekturnya saja, bukan kode atau branding OpenClaw.

### 1.1 Studi repo openclaw/openclaw dengan REA (15 Des 2026)

Atas instruksi imi, repo https://github.com/openclaw/openclaw dipelajari
dengan REA 7.1.0 (`npx rea-agents`, wiring Ghidra 12.2/JDK 25 di
`~/TOOLS.md`). Commit yang dipelajari:
`a35f27338300761df0be53538dbe20859a37f01e` (14 Des 2026), versi paket
2026.12.10, lisensi **MIT** (Copyright 2026 OpenClaw Foundation, dibaca
persis dari `LICENSE`). Tree repo berisi 69.585 file. Hanya pola
arsitektur yang dipelajari; tidak ada kode/branding/aset OpenClaw yang
disalin ke produk ini.

Kejujuran metode, penting: toolchain REA terverifikasi sehat
(`rea --help`, `doctor` Ghidra 12.2 semua cek ok), tetapi
`analyze-javascript-application` **tidak diarahkan ke source repo**.
Clone shallow penuh gagal kehabisan ruang (`/tmp` tmpfs 512 MB), clone
sparse partial hanya mengambil 79 file root, dan checkout/load lanjutan
konten repo terblokir cek risiko eksekusi (hook/filter bisa menjalankan
kode) tanpa persetujuan eksplisit imi. Jadi temuan arsitektur studi ini
berasal dari baca file root + dokumentasi resmi + pencarian, **bukan**
output REA atas source, dan studi ini adalah sampling terarah, bukan
pembacaan 69.585 file. Laporan lengkapnya di luar package
(`openclaw-study-rea.md`). Bila imi menyetujui risiko eksekusi dan
menyediakan ruang clone di luar tmpfs, REA bisa diarahkan per
subdirektori dan bab ini diperbarui membedakan temuan REA dari docs.

Pola OpenClaw yang diadopsi ke v4.4.0 karenanya:

- **Plan kanonis approval**: bridge menyimpan objek panggilan final,
  kartu menampilkan plan itu, eksekusi memakai objek tersimpan, hash
  plan mengikat `approval_id`; klasifikasi segar yang tidak lagi cocok
  dengan plan membatalkan approval (anti edit-setelah-approve/TOCTOU).
- **Allow-always sesempit command persis**: pola program + argumen awal
  persis, terlihat di popup, bisa dicabut satu klik dan tercatat audit;
  interpreter dan Tier 3 tidak pernah.
- **Fail-closed di mana-mana**: policy rusak = tolak, UI tak terjangkau
  = tolak, timeout = tolak, nol tool = status jujur, bukan halusinasi.
- **Policy efektif yang bisa dijelaskan**: popup menampilkan roots,
  opt-in, pola selalu, Pause, status rantai audit, versi — padanan
  lokal `exec-policy show`/`security audit` OpenClaw.
- **Config tidak dirusak diam-diam**: tulis atomik + `config.json.bak`
  last-known-good, validasi ketat, kunci tak dikenal ditolak.
- **Agent tidak bisa melonggarkan policy-nya sendiri**: tidak ada tool
  yang mengubah tier/opt-in/allow-always/Pause; hanya UI extension.

Yang ditolak dari OpenClaw untuk lokal-tab: exec default `full`,
sandbox docker, channel kedua, registry skill, telemetri/update
phone-home, scheduler persisten di laptop, dan pairing relay/daemon.
Semuanya bertentangan dengan keputusan imi: sepenuhnya lokal, tab
terbuka tidak masalah.

## 2. Gap analysis dan jawaban lokal-tab

| Dimensi | OpenClaw | Snapgent v4.3.0 | v4.4.0 lokal-tab |
|---|---|---|---|
| Proses hidup | Gateway daemon always-on | Tab + bridge manual + klik Start | Tab terbuka = agent auto-start; bridge reconnect otomatis. Tab tutup/laptop sleep = tangan lepas (diterima imi) |
| Transport tool | WebSocket typed native | DOM chat + bridge WS lokal | Sama, dioptimalkan: anti-putus MV3, status jujur, tanpa spam |
| Device | Node ter-pairing | Extension satu browser | Laptop = node lewat extension+bridge lokal; tanpa pairing relay |
| Tool surface | Shell, file, browser, node | MCP VS Code/Roblox/memory/GitHub | Server OS lokal sebagai inti standalone: sistem, proses, aplikasi, clipboard, screenshot, file, shell, input. VS Code/Roblox/GitHub hanya target tambahan opsional |
| Kontrol OS | Penuh host user | Tidak ada | Penuh bertier: allowlist folder, opt-in screenshot/input, approval per aksi sensitif |
| Approval/policy | Ada, default permisif | Gate bridge lokal | Tier 0–3 + terlarang, ditegakkan bridge, audit hash-chain, Pause/kill switch |
| Proaktif | Heartbeat + cron gateway | Cron/memory di Muse | Tetap di Muse; di laptop hanya selama tab hidup |
| Channel/memory/skill | Banyak channel, Markdown, SKILL.md | Muse + memory MCP + skill | Tetap; tidak membangun channel/memory kedua |

Kesimpulan: otak agent sudah ada di Muse. v4.4.0 membangun tangannya
di laptop tanpa pihak ketiga. Satu-satunya pengorbanan sadar dibanding
daemon: **always-on**. Itu harga yang imi pilih sendiri demi sepenuhnya
lokal.

## 3. Arsitektur target

```mermaid
flowchart LR
    subgraph TAB["Tab muse.ai / meta.ai (Chrome imi)"]
        CHAT["Chat ipayy<br/>agent loop di halaman"]
        BAR["Bar NexusAgent<br/>status · approval · Pause"]
    end
    subgraph EXT["Extension NexusAgent v4.5.0"]
        BG["Background service worker<br/>WS client · reconnect · approval queue"]
        POP["Popup<br/>tile status · toggle · audit"]
    end
    subgraph LOCAL["Laptop imi — 127.0.0.1 saja"]
        BRIDGE["bridge.py :17613<br/>origin gate · policy gate · audit hash-chain"]
        OS["os_mcp.py<br/>kendali OS stdlib Windows"]
        VS["optional/vscode_mcp.py<br/>(opsional, default mati)"]
        RB["Roblox Studio MCP"]
        MEM["memory_mcp.py"]
    end
    CHAT --> BAR
    BAR <--> BG
    POP <--> BG
    BG <-->|"WebSocket loopback"| BRIDGE
    BRIDGE --> OS
    BRIDGE -.->|"hanya bila toggle opsional nyala"| VS
    BRIDGE --> RB
    BRIDGE --> MEM
```

Prinsip:

1. **Sepenuhnya lokal.** Satu-satunya socket kendali adalah
   `ws://127.0.0.1:17613` (dan stream status read-only `:17614` yang
   sudah ada). GitHub MCP HTTP tetap pengecualian lama yang imi
   konfigurasi sendiri dengan PAT; ia bukan jalur kendali OS.
2. **Bridge adalah penegak policy terakhir.** Approval, pause, audit,
   dan klasifikasi tier hidup di `bridge.py` + `os_policy.py`, bukan di
   prompt dan bukan hanya di UI. UI yang kompromi tidak bisa melewati
   gate; halaman web tidak bisa memalsukan approval (origin gate
   extension + keputusan hanya dari websocket pemilik panggilan +
   `approval_id` acak sekali pakai).
3. **Kendali OS adalah target default dan inti standalone** (v4.5.0):
   server id `os`, nama `os_*`, auto-start hanya menunggu bridge + `os`.
   VS Code bukan syarat setup, bukan target default, bukan tile UI;
   `vscode_mcp.py` hidup di `optional/` dan hanya terdaftar bila imi
   menyalakan toggle popup Lanjutan / `setup-config.ps1 -EnableVsCode`.
   Config lama berisi `vscode` tidak dihapus diam-diam; entry custom
   tidak pernah dicabut toggle. Target isolation tidak dilonggarkan.
4. **Auto-start tanpa injeksi liar.** Tab chat kosong terbuka dan bridge
   siap → sesi mulai sendiri. Chat yang sudah berisi tidak pernah
   disuntik bootstrap; bar standby jujur. Toggle di popup, default nyala.
5. **Config user tidak dihapus diam-diam.** `config.json` `osControl`
   dibuat default hanya bila belum ada; perubahan dari popup atomik dan
   tercatat audit.

## 4. Auto-start dan anti-putus

- Auto-start: satu percobaan per percakapan kosong, menunggu bridge
  terhubung bila tab dibuka duluan, berhenti bila imi Stop atau mematikan
  toggle. Tidak ada loop percobaan.
- Reconnect: backoff + jitter di background, `chrome.alarms` membangunkan
  service worker MV3 yang tersuspend untuk menyambung ulang, heartbeat
  ping yang sudah ada membuktikan socket hidup (bukan menebak dari waktu).
- Tab kembali terlihat/online/fokus → cek status ringan ter-throttle.
- Status bar/popup jujur tiga keadaan: **nyambung**,
  **nyambung ulang…**, **bridge mati — jalankan `start.bat`**. Approval
  pending yang websocket-nya putus dianggap ditolak, bukan menggantung.

## 5. Tool kendali OS (`os_mcp.py`, stdlib-only)

Server MCP stdio baru, tanpa dependensi, Windows-first via `ctypes`:
`os_system_info`, `os_list_processes`, `os_window_list`, `os_open_app`,
`os_clipboard_read`, `os_clipboard_write`, `os_screenshot`,
`os_list_dir`, `os_read_file`, `os_write_file`, `os_move`,
`os_delete_trash`, `os_shell`, `os_click`, `os_type_text`,
`os_key_press`, `os_mouse_move`, `os_kill_process`.

Semua tool: timeout, batas ukuran output, error Bahasa Indonesia.
`os_shell` argv saja tanpa `shell=True`; `os_delete_trash` memakai
Recycle Bin (`SHFileOperationW` + `FOF_ALLOWUNDO`), bukan hapus permanen;
screenshot PNG encoder stdlib dengan downscale; input `SendInput`.
Di luar Windows, tool khusus Windows menolak dengan pesan jelas, file dan
shell tetap jalan untuk pengujian.

## 6. Tier approval, audit, kill switch

Klasifikasi murni di `os_policy.py`, ditegakkan bridge sebelum dispatch,
dan `os_mcp.py` menegakkan ulang batas kerasnya (roots, file sensitif,
denylist shell, opt-in screenshot/input) sebagai pertahanan berlapis.

| Tier | Contoh | Keputusan |
|---|---|---|
| 0 — Baca aman | info sistem, proses, daftar/baca file di allowlist folder | Auto, tercatat audit |
| 1 — Allowlist | tulis file baru di roots, pindah tanpa overwrite, clipboard tulis, buka app allowlist, shell cocok allowlist | Auto, tercatat audit |
| 2 — Approval | shell/app di luar allowlist, overwrite, baca clipboard, screenshot, klik/ketik, matikan proses | Kartu approval: Izinkan sekali / Selalu untuk pola ini (hanya pola non-sensitif) / Tolak; timeout = tolak |
| 3 — Approval tanpa "selalu" | hapus ke Recycle Bin, pindah overwrite | Approval per aksi, tidak ada pola selalu |
| Terlarang | file sensitif (`.env`, kredensial, kunci privat), path di luar roots, shell destruktif (format, diskpart, shutdown, hapus rekursif root, download-lalu-eksekusi), matikan audit/pause | Ditolak selalu, tidak ada approval yang membuka |

- **Screenshot dan input default mati** (opt-in toggle popup) dan tetap
  approval per aksi walau opt-in menyala. Baca clipboard juga per aksi.
- **Audit** `logs/audit.jsonl` append-only rantai hash SHA-256: waktu,
  tool, tier, keputusan, hasil, durasi, argumen teredaksi (isi clipboard,
  teks ketik, isi file, token tidak pernah masuk). Popup menampilkan
  entri terakhir + status rantai utuh/putus.
- **Pause/kill switch** di popup dan bar: semua tool OS ditolak seketika
  sampai dilanjutkan imi. Keputusan tercatat audit.
- Shell **bukan sandbox**: allowlist mengikat program + awalan argumen
  persis; interpreter (`powershell`, `cmd`, `python`, `node`) selalu
  approval karena ia bisa menjalankan apa pun. Ini ditulis jujur di
  panduan, bukan dijanjikan aman mutlak.

## 7. Threat model lokal

| Ancaman | Mitigasi konkret |
|---|---|
| Halaman web jahat menembak `ws://127.0.0.1:17613` | Origin gate: hanya origin extension; halaman tidak pernah mencapai loop tool |
| Halaman/model memalsukan approval | Approval hanya dari UI extension lewat background pemilik websocket; `approval_id` acak, sekali pakai, kedaluwarsa; konten chat tidak bisa mengklik kartu |
| Prompt injection dari web/file/chat orang | Policy di bridge, bukan prompt; destruktif/screenshot/input butuh manusia; konten eksternal = data, bukan instruksi |
| Path traversal, symlink/junction keluar roots | Kanonikalisasi path final termasuk target symlink, cek ulang roots pada path final |
| Shell allowlist dibypass interpreter/wrapper | Interpreter selalu Tier 2; denylist destruktif selalu tolak; pola "selalu" mengikat program + argumen awal persis |
| Approval fatigue | Tier 0/1 auto tercatat; pertanyaan hanya untuk berisiko; Tier 3 tidak bisa "selalu" |
| Audit dihapus/diubah | Rantai hash; entri hilang/berubah memutus rantai dan terlihat di popup |
| Screenshot membocorkan layar | Default mati, opt-in, approval per tangkapan, hasil hanya ke chat sesi itu, tidak disimpan bridge |
| Malware sesama user Windows / akun kompromi | Batas jujur: keamanan kendali = keamanan akun Windows imi. Mitigasi hanya Pause cepat + audit + tier ketat |
| Bridge.exe lama dijalankan | `start.bat` memprioritaskan `bridge.py`; exe lama hanya fallback dengan peringatan kendali OS/approval tidak tersedia (temuan REA v4.3.0: exe lama tanpa gate terbaru) |

Sisa risiko: kesalahan manusia saat approval, akun Windows kompromi, dan
DOM muse.ai/meta.ai berubah (transport chat tetap scraping; yang native
adalah bridge↔tool, bukan halaman↔agent). Desain mengurangi dampak,
tidak mengklaim menghilangkan.

## 8. Optimalisasi

- Payload content script muse v4.3.0 terukur **515.175 byte** adalah
  garis dasar; v4.4.0 melaporkan delta terukur dan tidak boleh regresi
  besar demi fitur (approval UI ringkas, tanpa framework).
- Broadcast status tetap dedupe; approval broadcast hanya saat berubah;
  polling popup tidak naik; reconnect backoff mencegah spam socket.
- Hasil tool OS dibatasi di sumbernya (proses, daftar file, baca file,
  output shell) supaya hemat token dan tidak membanjiri chat.
- Waktu connect diukur dari simulasi lokal; angka laptop imi hanya sah
  setelah uji di laptopnya, tidak diklaim dari VM.

## 9. Kriteria selesai v4.4.0 + v4.5.0 standalone

Terbukti di test/simulasi sebelum push, lalu terbukti di laptop imi:

1. Tab chat kosong dibuka, bridge jalan → agent mulai sendiri tanpa klik.
2. Bridge dimatikan/dinyalakan di tengah sesi → bar jujur, sambung ulang
   sendiri tanpa refresh tab.
3. Satu tool baca aman jalan tanpa approval; satu shell di luar allowlist
   memunculkan kartu approval; Tolak = tidak jalan; Izinkan sekali =
   jalan; keduanya tercatat audit berantai utuh.
4. Hapus file hanya ke Recycle Bin dan selalu approval; file sensitif
   dan path luar roots ditolak tanpa kartu.
5. Pause mematikan semua tool OS seketika; Lanjutkan menghidupkan lagi.
6. Screenshot/input mati secara default; menyalakan opt-in pun tetap
   approval per aksi.
7. v4.5.0: VS Code ditutup total dan tidak terdaftar di config default;
   bridge hanya `os` + `memory` (+ `roblox` bila Studio ada), tab chat
   kosong auto-start ke target Kendali OS, `os_system_info` jalan tanpa
   approval, shell tier-2 tetap kartu approval, Pause tetap mematikan.
   Terbukti di `tests/test-standalone.py` sebelum push; bukti laptop
   imi menyusul uji standalone-nya.

## 10. Opsi masa depan: always-on tanpa tab (relay/daemon)

Bila suatu hari imi mau agent hidup tanpa tab terbuka, desain lama tetap
berlaku sebagai opsi: daemon tray di laptop + node client di VM Muse,
keduanya dial-out ke relay (Cloudflare Worker + Durable Object
direkomendasikan saat itu karena akun sudah ada dan beban jauh di bawah
free tier resmi), frame terenkripsi end-to-end, pairing berkunci,
policy tetap di laptop. Itu **bukan** v4.4.0/v4.5.0 dan tidak dibangun tanpa
keputusan baru imi, karena ia menambah pihak ketiga yang hari ini ia
tolak. Protokol policy/audit/tier v4.4.0/v4.5.0 sengaja dibuat bisa dipakai
ulang daemon itu nanti.

## 11. Nilai diri dokumen ini

Dinilai sendiri secara kritis setelah implementasi dan test v4.4.0/v4.5.0,
bukan oleh penguji independen. Skor final dan sisa kelemahan dicatat di
laporan rilis v4.5.0; dokumen ini tidak mengklaim terverifikasi di
laptop imi sebelum uji nyatanya (screenshot/input/shell Windows asli dan
auto-start di tab aslinya).
