# Arsitektur OpenClaw-Level untuk ipayy di Laptop imi

Status: **desain, belum dibangun** (15 Des 2026). Dokumen ini adalah hasil
keputusan imi "desain arsitektur dulu" sebelum daemon v2 dibangun. Tidak ada
daemon, relay, atau deploy dari dokumen ini.

Tujuan: ipayy punya "tangan" yang selalu nempel di laptop Windows imi —
always-on, tool call native terstruktur, kontrol OS bertahap dengan approval —
tanpa install Tailscale, tanpa tab muse.ai harus terbuka, tanpa scraping DOM.
Snapgent v4.3.0 tetap jadi v1 yang jalan duluan; desain ini adalah v2-nya.

---

## 1. Pola OpenClaw yang dipelajari (fakta vs inferensi)

Sumber yang dibaca 15 Des 2026. Catatan jujur: sebagian adalah dokumentasi
komunitas yang merujuk dokumen resmi OpenClaw, bukan semuanya sumber resmi
langsung; yang diberi label *fakta* adalah yang konsisten di beberapa sumber,
*inferensi* adalah penafsiran kami untuk konteks ipayy.

- *Fakta:* OpenClaw berpusat pada satu proses **Gateway** yang long-running:
  memiliki sesi, agent loop, tool, koneksi channel, automasi, dan web UI,
  melayani WebSocket + HTTP di satu port (default `127.0.0.1:18789`,
  loopback) ([openclaw.im/docs](https://openclaw.im/docs) untuk gateway loopback/token/node,
  [clawdocs.org/architecture/overview](https://clawdocs.org/architecture/overview)).
- *Fakta:* **Node** adalah device ter-pairing (HP, Mac, Windows PC, host
  headless) yang menawarkan kemampuan lokal device ke Gateway — kamera,
  layar, lokasi, canvas, notifikasi, menjalankan command di mesin itu —
  pairing disetujui owner ([clawdocs.org/getting-started/core-concepts](https://clawdocs.org/getting-started/core-concepts)).
- *Fakta:* tool surface-nya `exec` (shell), `read`/`write`/`edit`/`apply_patch`
  (file), `browser`, web, memory, messaging; dikontrol profil allow/deny,
  mode exec (`deny`/`allowlist`/`ask`/`auto`/`full`, default `full` tanpa
  prompt), dan sandbox mode (default `off`, tool jalan di host dengan izin
  user yang menjalankan OpenClaw)
  ([clawdocs.org/getting-started/core-concepts](https://clawdocs.org/getting-started/core-concepts)).
- *Fakta:* auth Gateway wajib secara default (token), menolak bind
  non-loopback tanpa auth, dan tiap klien mempresentasikan identitas device
  Ed25519 lalu menandatangani nonce challenge saat connect
  ([clawdocs.org/architecture/gateway](https://clawdocs.org/architecture/gateway)).
- *Fakta:* memory berupa file Markdown persisten di workspace
  (`MEMORY.md`, catatan harian), skill berupa folder `SKILL.md`, heartbeat
  berkala (default ±30 menit) dan cron untuk automasi terjadwal
  ([aplite.ai/blog/what-is-openclaw](https://aplite.ai/blog/what-is-openclaw)).
- *Inferensi kami:* yang membuat OpenClaw terasa "level lain" bukan modelnya,
  tapi tiga hal: (1) prosesnya **selalu hidup**, (2) device user ter-pairing
  sebagai **node** dengan kemampuan lokal, (3) tool call **native
  terstruktur** di bawah policy. Channel chat yang banyak adalah permukaan,
  bukan intinya.
- *Inferensi kami:* default OpenClaw yang permisif (exec `full`, sandbox
  `off`) **tidak** kami tiru. Untuk ipayy, default-nya dibalik: remote
  commands off, approval untuk yang berisiko, allowlist dulu baru longgar.
  Ini konsisten dengan kesepakatan keamanan yang sudah ada di Snapgent.

Kami mengambil pola arsitekturnya saja (gateway/node/policy), bukan kode atau
branding OpenClaw.

## 2. Gap analysis

| Dimensi | OpenClaw | Snapgent v4.3.0 (sekarang) | Target kita |
|---|---|---|---|
| Proses hidup | Gateway daemon always-on | Tab muse.ai + bridge manual + klik Start | Daemon tray auto-start di laptop; agent runtime tetap di VM Muse |
| Transport tool | WebSocket typed, native | Scraping DOM chat, hasil disuntik sebagai pesan | WebSocket dial-out dua sisi ke relay, frame terstruktur terenkripsi E2E |
| Device | Node ter-pairing, capability dideklarasikan | Extension di satu browser | Laptop = node ter-pairing, capability + policy per device |
| Tool surface | Shell, file, browser, node command, cron | MCP terdaftar saja (VS Code/Roblox/memory/GitHub) | Bertahap: file workspace, shell allowlist, proxy MCP lama, lalu screenshot/input |
| Kontrol OS | Penuh (host user) | Tidak ada | Bertahap + gerbang approval per fase |
| Approval/policy | Ada, tapi default permisif | Gate bridge lokal, remote off | Tier approval eksplisit, default ketat (lihat §6) |
| Proaktif di device | Heartbeat + cron di gateway | Tidak ada di laptop | Heartbeat node + antrean tugas; cron/heartbeat agent sudah ada di Muse |
| Channel | Banyak chat app | muse.ai / meta.ai saja | Channel yang sudah dimiliki Muse; tidak membangun channel baru |
| Memory/skill | Markdown + SKILL.md | Memory Muse + skill snapgent-mcp-connect | Tetap memory/skill Muse; node tidak menyimpan memori agent |
| Ketahanan | Reconnect klien/node | Tab tutup = mati | Reconnect/backoff, antrean offline ber-TTL, idempotency |

Kesimpulan gap: otak agent (model, memori, skill, subagent, cron, browser,
channel) **sudah ada di Muse**. Yang kurang satu organ: node always-on di
laptop dengan transport native. Desain di bawah hanya membangun organ itu,
bukan mengkloning OpenClaw utuh.

## 3. Arsitektur target

```mermaid
flowchart LR
    subgraph VM["VM Muse (ipayy)"]
        AGENT["Agent runtime<br/>memori · skill · cron · subagent"]
        CLIENT["Node client<br/>dial-out WSS"]
        AGENT --> CLIENT
    end
    subgraph CF["Relay (Cloudflare)"]
        DO["Durable Object per pasangan device<br/>routing frame + antrean offline terenkripsi<br/>buta isi (E2E)"]
    end
    subgraph LAPTOP["Laptop imi (Windows)"]
        DAEMON["ipayy-node daemon (tray, auto-start)<br/>dial-out WSS · policy · audit log"]
        TOOLS["Tool lokal<br/>file workspace · shell allowlist · screenshot"]
        BRIDGE["Bridge Snapgent lama<br/>127.0.0.1:17613 (MCP vscode/roblox/memory)"]
        DAEMON --> TOOLS
        DAEMON -->|"proxy lokal"| BRIDGE
    end
    CLIENT <-->|"WSS, frame AEAD"| DO
    DAEMON <-->|"WSS, frame AEAD"| DO
```

Prinsip:

1. **Kedua sisi dial-out.** VM Muse tidak menerima koneksi masuk
   sembarangan dan laptop di balik NAT; jadi daemon dan node client sama-sama
   membuka WebSocket keluar ke relay. Tidak ada port masuk di laptop, tidak
   ada Tailscale/VPN.
2. **Relay buta isi.** Relay hanya merutekan frame dan menyimpan antrean
   offline dalam bentuk ciphertext. Isi tool call/hasil hanya bisa dibaca
   dua ujung.
3. **Daemon adalah penegak policy terakhir.** Sekalipun relay atau jalur
   agent kompromi, daemon menolak tool di luar allowlist/tier approval-nya.
   Policy hidup di laptop, bukan di relay.
4. **Snapgent lama tidak dibuang.** Daemon mem-proxy bridge MCP lokal yang
   sudah ada (VS Code/Roblox/memory), jadi investasi v4.3.0 tetap dipakai
   dan extension bisa pensiun bertahap setelah node terbukti.
5. **Satu device, satu identitas.** Laptop imi = satu node dengan kunci
   identitas sendiri; device lain (nanti) pairing terpisah, policy terpisah.

### 3.1 Pairing & autentikasi

- Pairing sekali: daemon menampilkan kode pairing pendek (atau QR) di tray;
  imi memasukkannya di chat Muse. Di belakang layar ini adalah pertukaran
  kunci publik identitas (Ed25519 untuk tanda tangan, X25519 untuk
  kesepakatan kunci sesi) yang diikat ke kode pairing, supaya relay tidak
  bisa menyisipkan kunci palsu (pola PAKE/SPAKE2 atau verifikasi sidik jari
  kunci di kedua sisi — detail dipilih saat implementasi, syaratnya: relay
  tidak dipercaya saat pairing).
- Sesudah pairing: token per-device yang bisa di-revoke dari tray maupun
  chat, plus challenge-response dua arah tiap sesi (masing-masing pihak
  menandatangani nonce lawan, pola yang sama seperti identitas device
  OpenClaw di §1). Token bocor saja tidak cukup tanpa kunci privat device.
- Kunci privat daemon disimpan terenkripsi at-rest memakai DPAPI Windows
  (terikat akun user imi), tidak pernah di-log, tidak pernah dikirim.
- Sesi: kunci sesi ephemeral per koneksi (ECDH X25519) + AEAD
  (ChaCha20-Poly1305, konsisten dengan kripto VuCall yang sudah dibangun),
  nonce monoton untuk anti-replay, rotasi kunci sesi berkala.

### 3.2 Koneksi, heartbeat, antrean offline

- Heartbeat ringan ±30 detik dari daemon (status: versi, capability,
  policy aktif, beban) — sekaligus menjaga koneksi dan memberi tahu agent
  node hidup/mati tanpa polling agresif.
- Reconnect exponential backoff + jitter, cap wajar; koneksi putus tidak
  pernah mengeksekusi ulang tool yang sudah jalan (idempotency key per tool
  call, hasil terakhir di-cache daemon untuk dijawab ulang bila ditanya).
- Laptop offline/sleep: relay mengantre frame terenkripsi dengan TTL
  (usulan: tugas baca/status 1 jam, tugas tulis 15 menit, tugas destruktif
  **tidak pernah** diantre — harus ada sesi hidup + approval segar).
  Antrean punya batas ukuran; yang kedaluwarsa dibuang dan dilaporkan,
  bukan dijalankan diam-diam saat laptop bangun.
- Frame besar (screenshot, file) di-chunk dengan batas ukuran; hasil tool
  diringkas di daemon sebelum dikirim (hemat bandwidth + token).

### 3.3 Audit, pause, kill switch, update

- **Audit log lokal** append-only di laptop: waktu, tool, argumen teredaksi
  (token/secret tidak pernah masuk), tier approval, keputusan, hasil
  ringkas. Bisa dibuka dari tray; rotasi ukuran.
- **Pause** di tray: node tetap connect tapi menolak semua tool (status
  terlihat agent). **Stop/Revoke**: putus sesi + cabut token; pairing ulang
  wajib untuk hidup lagi. Keduanya satu klik, tidak perlu buka terminal.
- **Update daemon aman**: binary ditandatangani (Ed25519), daemon
  memverifikasi tanda tangan + hash sebelum ganti, simpan versi lama untuk
  rollback, update tidak pernah jalan saat ada tool aktif, dan versi baru
  tidak boleh memperluas capability tanpa persetujuan imi di tray.

## 4. Pilihan relay

| Opsi | Cara kerja | Biaya | Batas/risiko | Nilai |
|---|---|---|---|---|
| **Cloudflare Worker + Durable Object** (rekomendasi) | Satu DO per pasangan device, WebSocket Hibernation API, SQLite DO untuk antrean offline | Free tier: 100.000 request/hari, 13.000 GB-s/hari, pesan WS masuk dihitung 20:1, DO hibernasi tidak kena biaya durasi ([developers.cloudflare.com/durable-objects/platform/pricing](https://developers.cloudflare.com/durable-objects/platform/pricing/)) | Ketergantungan Cloudflare; CPU per request kecil di free tier (cukup untuk routing frame) | Akun imi sudah ada (VuCall), pola DO+WS sudah terbukti di backend VuCall, biaya praktis Rp0 |
| VPS kecil (Fly.io/Railway/VM murah) | Proses relay sendiri, WS + antrean di disk | estimasi kasar mulai ±US$5/bln, selalu nyala (bukan kutipan harga resmi, cek saat memilih) | Harus patch/monitor sendiri; satu titik kompromi yang kita operasikan | Kontrol penuh, tapi beban ops untuk satu user |
| MQTT broker terkelola | Pub/sub per device | Free tier ada, tapi topik/retained message perlu desain hati-hati | Semantik request/response + antrean harus dibangun di atasnya; E2E tetap tanggung jawab kita | Layak, tapi tidak lebih sederhana dari DO |
| GitHub sebagai transport async | Push branch/PR, watcher lokal | Gratis | Latensi menit, bukan interaktif | Fallback aman, bukan jalur utama |

Estimasi beban relay kita: heartbeat 30 detik = 2.880 pesan/hari dari daemon
(±144 request terhitung setelah rasio 20:1), tool call harian realistis
ratusan — jauh di bawah 100.000 request/hari free tier. Dengan Hibernation
API, koneksi idle tidak menghabiskan durasi. Jadi rekomendasi: **Cloudflare
Worker + Durable Object**, satu DO per pasangan (agent, device), relay buta
isi karena E2E di §3.1. Syarat biaya ringan imi terpenuhi tanpa server baru.

## 5. Pilihan bahasa daemon

| | Rust single-exe (rekomendasi) | Python |
|---|---|---|
| Ukuran | Target desain satu exe ±3–8 MB, tanpa runtime (target, belum dibuktikan build nyata) | Script ±100 KB tapi butuh Python terinstall; PyInstaller terbukti bloat 40,7 MB di bridge.exe (temuan REA v4.3.0) |
| Tray/auto-start Windows | Native, satu binary, DPAPI + screenshot/input via crate Windows | Bisa, tapi dependensi GUI/packaging rapuh |
| Keamanan | Memory-safe, kripto matang (ring/RustCrypto), permukaan serangan kecil | Cepat ditulis, tapi distribusi + update lebih sulit diamankan |
| Kecepatan bangun | Lebih lambat di awal; imi sudah Rust di VuCall/vox-engine | Paling cepat, konsisten bridge.py |
| Konsistensi | Sejalan preferensi super ringan + Rust imi | Konsisten Snapgent lama |

Rekomendasi: **Rust** untuk daemon node. Alasan penentu bukan gaya, tapi
distribusi: satu exe kecil yang bisa ditandatangani, auto-start, dan
di-update aman, tanpa mengulang bloat PyInstaller yang sudah dibuktikan REA.
Python tetap hidup di bridge MCP lama yang di-proxy daemon. Harga yang
dibayar: usaha awal lebih besar (diakui di roadmap §8).

## 6. Tool surface bertahap & tier approval

Fase tool (tiap fase butuh persetujuan imi sebelum diaktifkan, bukan
sekali setuju untuk semua):

- **MVP:** status node; baca/tulis file **hanya** di workspace allowlist;
  shell dari allowlist command + approval; proxy MCP bridge lama
  (VS Code/Roblox/memory/GitHub tetap lewat jalur yang sudah terbukti);
  screenshot **hanya** bila imi menyalakannya (default off).
- **Fase lanjut 1:** buka aplikasi/file, clipboard baca/tulis, notifikasi
  Windows, manajemen proses (daftar/matikan dengan approval).
- **Fase lanjut 2:** input klik/ketik (kontrol GUI penuh), rekam layar
  pendek, otomasi aplikasi di luar VS Code/Roblox. Ini fase paling berisiko
  dan hanya dibuka setelah audit log + approval terbukti nyaman dipakai.

Tier approval (default ketat, bisa dilonggarkan per tool oleh imi):

| Tier | Contoh | Keputusan |
|---|---|---|
| 0 — Baca aman | status, daftar file workspace, baca file allowlist | Auto, tercatat di audit |
| 1 — Tulis workspace | tulis/edit file allowlist, git status/diff | Auto dalam allowlist, tercatat; di luar allowlist ditolak |
| 2 — Shell & efek keluar | command allowlist, install paket, git push, publish | Tanya imi (approval di chat/tray), sekali pakai, kedaluwarsa cepat |
| 3 — Destruktif/sensitif | hapus massal, ubah policy, screenshot/input, akses di luar allowlist | Tanya + konfirmasi eksplisit; tidak pernah diantre offline |
| Terlarang | matikan audit/kill switch, baca kredensial, ubah kunci pairing | Ditolak daemon selalu, tidak ada approval yang bisa membuka |

Spending tetap di luar daemon: tidak ada tool pembayaran; keputusan uang
tetap milik imi seperti aturan GriyaAsik.

## 7. Threat model

| Ancaman | Dampak bila terjadi | Mitigasi konkret |
|---|---|---|
| Relay kompromi / operator relay penasaran | Lihat metadata (kapan, seberapa besar), coba sisip frame | E2E AEAD + tanda tangan dua arah; relay buta isi; frame sisipan gagal verifikasi; metadata diminimalkan |
| Token pairing bocor | Pihak lain coba menyamar jadi node/agent | Token saja tidak cukup: wajib kunci privat device (DPAPI) + challenge; revoke satu klik; token per-device |
| Laptop dicuri / akun Windows bocor | Daemon + kunci bisa disalahgunakan | DPAPI terikat akun, pause/revoke dari chat, audit log; ini batas jujur: keamanan node = keamanan akun Windows imi |
| Prompt injection dari konten yang dibaca agent (web/file/chat orang) | Agent disuruh menjalankan tool berbahaya | Policy + tier approval di daemon (bukan di prompt); tool destruktif butuh manusia; konten eksternal diperlakukan data, bukan instruksi |
| Daemon sebagai permukaan serangan | Bug daemon = akses OS | Tidak ada port masuk (dial-out saja); parser frame ketat + batas ukuran; Rust memory-safe; update bertanda tangan; capability sekecil fase aktif |
| Replay / eksekusi dobel | Tool jalan dua kali | Nonce monoton, idempotency key, cache hasil, tugas destruktif tidak diantre |
| Agent salah paham / halusinasi tool | File tertimpa, command keliru | Allowlist workspace, diff sebelum tulis besar, audit + rollback file, approval tier 2–3 |
| Ketergantungan Cloudflare | Relay mati = node tidak terjangkau | Daemon tetap aman lokal; Snapgent v1 tetap jalan; relay bisa dipindah karena protokol tidak terikat CF |

## 8. Roadmap fase

Usaha relatif (S/M/L), bukan janji waktu. Tiap fase selesai hanya bila
kriteria verifikasinya terbukti di laptop imi, bukan hanya test lokal.

| Fase | Isi | Usaha | Kriteria selesai terverifikasi |
|---|---|---|---|
| 0 — Desain (dokumen ini) | Arsitektur, relay, bahasa, tier, keputusan imi | S | Imi memilih 5 keputusan di §9 |
| 1 — MVP node | Daemon Rust tray auto-start, pairing, relay DO, E2E, heartbeat, audit, pause/revoke, tool MVP §6, proxy bridge lama | L | Dari chat, tanpa tab muse.ai terbuka: status node terbaca, satu baca/tulis workspace, satu shell allowlist dengan approval, satu tool MCP lama — semua tercatat di audit; revoke mematikan akses seketika |
| 2 — Nyaman harian | Antrean offline, notifikasi, clipboard, buka aplikasi, update bertanda tangan, laporan ukuran/biaya relay | M | Laptop sleep/bangun: tugas antre jalan atau kedaluwarsa dengan laporan; update versi baru terverifikasi + rollback terbukti |
| 3 — Kontrol GUI | Screenshot default-on pilihan imi, klik/ketik, otomasi aplikasi | L | Satu tugas GUI nyata selesai dengan approval per aksi sensitif; kill switch menghentikan di tengah jalan |
| 4 — OpenClaw-level | Multi-device pairing, capability per device, heartbeat proaktif node (laporan perubahan penting), skill node | M | Device kedua ter-pairing dengan policy sendiri; agent proaktif melaporkan kejadian laptop yang imi setujui, tanpa spam |

Snapgent extension pensiun hanya setelah Fase 1 terbukti; sebelum itu ia
tetap jalur cadangan.

## 9. Keputusan yang hanya imi yang bisa ambil

Maksimal lima, format pilihan jelas. Rekomendasi kami ditandai ★.

1. **Relay:** ★ Cloudflare Worker + Durable Object (akun sudah ada, ±Rp0)
   vs VPS sendiri (±US$5/bln, kontrol penuh, beban ops).
2. **Bahasa daemon:** ★ Rust single-exe (ringan, update aman, usaha awal
   lebih besar) vs Python (cepat, tapi runtime/PyInstaller bloat).
3. **Approval shell default:** ★ allowlist + tanya untuk di luar allowlist
   vs tanya semua command vs longgar seperti OpenClaw `full` (tidak
   direkomendasikan).
4. **Screenshot & input GUI:** ★ screenshot opt-in di MVP, input klik/ketik
   ditunda ke Fase 3 vs langsung kontrol GUI penuh di MVP.
5. **Workspace allowlist awal:** folder mana saja yang boleh dibaca/ditulis
   daemon di MVP (mis. hanya folder proyek tertentu vs seluruh
   `D:\LOL\Downloads` vs tentukan daftar sendiri).

## 10. Yang sengaja tidak dibangun

- Channel chat baru (WhatsApp/Telegram/dll) — Muse sudah punya channel;
  meniru permukaan OpenClaw tidak menambah kemampuan di laptop.
- Memory/skill baru di node — tetap milik Muse; node adalah tangan, bukan
  otak kedua.
- Akses tanpa approval ala default OpenClaw — ditolak sadar demi keamanan.
- Tailscale/VPN/port masuk — ditolak imi dan tidak dibutuhkan desain ini.

## 11. Review adversarial terhadap desain ini

Bagian ini sengaja mencoba mematahkan desain di atas. Tiap serangan ditulis
dengan mitigasi yang **wajib** masuk implementasi, bukan saran opsional.
Kalau mitigasi tidak bisa dipenuhi, fitur terkait tidak boleh diaktifkan.

| Serangan | Cara mematahkan desain | Mitigasi wajib |
|---|---|---|
| Relay menyisipkan kunci saat pairing (MITM) | Relay mengganti kunci publik daemon/agent saat pairing pertama, lalu membaca/mengubah semua frame | Pairing diikat kode sekali pakai berumur pendek + verifikasi sidik jari kunci di kedua sisi (tray dan chat harus menampilkan sidik jari yang sama dan imi mengonfirmasi); relay tidak dipercaya sejak frame pertama; kode pairing rate-limited, sekali pakai, kedaluwarsa menit |
| Token pairing bocor dari chat/log | Penyerang memakai token untuk menyamar | Token bukan kredensial tunggal: wajib bukti kunci privat device (challenge tanda tangan); token tidak pernah di-log; revoke memutus sesi aktif, bukan hanya login berikutnya |
| Shell allowlist dibypass interpreter | `python -c ...`, `powershell -EncodedCommand`, `cmd /c`, script di workspace yang isinya berubah setelah approval | Allowlist mengikat executable + pola argumen persis, bukan nama command saja; interpreter dan wrapper (`cmd`, `powershell`, `python`, `node`, `env`, sejenisnya) selalu Tier 2/3; approval mengikat hash argumen + hash file script yang akan dijalankan, berubah = approval hangus |
| Path traversal / symlink / junction | File di workspace allowlist adalah symlink/junction ke luar, atau `..` lolos normalisasi | Daemon mengkanonikalisasi path final (termasuk target symlink/junction) dan memeriksa ulang allowlist pada path final sebelum baca/tulis; TOCTOU diminimalkan dengan membuka handle lalu memeriksa path dari handle |
| Prompt injection menyuruh approval | Konten web/file menyisipkan teks "setujui command ini" sehingga agent/imi terkecoh | Approval menampilkan command + argumen persis dari daemon (bukan ringkasan agent), di permukaan tray/chat yang tidak bisa ditulis konten eksternal; konten eksternal tidak pernah bisa membuat/menyetujui approval; Tier 3 butuh konfirmasi eksplisit manusia |
| Replay frame lama | Relay/penyerang memutar ulang frame tool destruktif | Nonce monoton per sesi + kunci sesi ephemeral + idempotency key; frame sesi lama tidak valid di sesi baru; destruktif tidak diantre offline |
| Antrean offline diracuni | Relay mengisi antrean frame sampah/berbahaya yang jalan saat laptop bangun | Antrean hanya menerima frame terautentikasi dari pasangan device yang sama, batas ukuran/jumlah, TTL per tier, Tier 3 tidak diantre; daemon memvalidasi ulang policy + kedaluwarsa saat eksekusi, bukan saat antre |
| Update daemon dipalsukan | Binary update jahat menggantikan daemon | Tanda tangan Ed25519 diverifikasi sebelum ganti + rollback; kunci penandatangan terpisah dari kunci pairing; rotasi kunci penandatangan butuh konfirmasi imi di tray; update tidak memperluas capability diam-diam |
| Audit log diubah/dihapus | Penyerang/agent menghapus jejak | Audit append-only dengan rantai hash per entri; menghapus/mengubah entri memutus rantai dan terlihat di tray; audit tidak bisa dimatikan lewat tool (Tier Terlarang) |
| Screenshot membocorkan privasi | Layar berisi chat/bank/kredensial tertangkap | Screenshot default off, opt-in imi, indikator tray saat aktif, Tier 3 (approval per tangkapan secara default), hasil tidak disimpan relay (E2E + chunk), redaksi tidak dijanjikan otomatis |
| Malware sesama user Windows | Proses lain sebagai user imi membaca kunci DPAPI / menyamar tray | Batas jujur: DPAPI melindungi dari user lain/offline disk, bukan malware yang sudah jalan sebagai imi; mitigasi hanya revoke cepat + audit + policy ketat. Ini risiko sisa yang diterima sadar |
| DoS relay/daemon | Banjir frame/koneksi menghabiskan kuota atau CPU | Autentikasi sebelum antre/eksekusi, batas frame + rate limit per device di relay dan daemon, backoff reconnect, kuota free tier dipantau; kegagalan relay = node offline, bukan eksekusi liar |
| Approval fatigue | Imi menyetujui semua karena terlalu sering ditanya | Tier 0/1 auto tercatat supaya pertanyaan hanya untuk yang berisiko; approval berkelompok tidak diizinkan untuk Tier 3; ringkasan audit berkala supaya pola approval terlihat |

Sisa risiko yang tidak hilang oleh desain ini: akun Windows imi kompromi,
kunci penandatangan update kompromi sebelum rotasi, metadata relay (waktu
dan ukuran frame), dan kesalahan manusia saat approval. Desain mengurangi
dampaknya, tidak mengklaim menghilangkannya.

## 12. Nilai diri dokumen ini

Kriteria dan skor setelah review adversarial di atas (0–100, dinilai
sendiri secara kritis, bukan oleh penguji independen):

| Kriteria | Bobot | Skor | Alasan |
|---|---:|---:|---|
| Kelengkapan (gap, arsitektur, relay, bahasa, tool, threat, roadmap, keputusan) | 25 | 23 | Semua bagian diminta ada; detail protokol frame belum dispesifikasi byte-per-byte (memang tahap implementasi) |
| Kebenaran sumber | 20 | 17 | Angka Cloudflare dari dokumen resmi pricing; pola OpenClaw dari docs + dokumentasi komunitas yang merujuk resmi, dilabeli fakta/inferensi; biaya VPS dan ukuran exe Rust adalah estimasi/target, bukan fakta terukur |
| Keamanan | 25 | 22 | Threat model + serangan konkret + mitigasi wajib; belum ada review kriptografi independen dan pilihan PAKE persis belum dikunci |
| Kejelasan keputusan user | 15 | 14 | Lima keputusan dengan rekomendasi; keputusan workspace butuh daftar folder dari imi |
| Kesiapan implementasi | 15 | 12 | Fase + kriteria verifikasi jelas; skema frame, format config, dan API tray belum dirinci |
| **Total** | **100** | **88** | Proper untuk keputusan arsitektur; belum proper sebagai spesifikasi implementasi final |

Kelemahan jujur yang tersisa: (1) sumber OpenClaw sebagian sekunder,
(2) protokol pairing persis (PAKE vs sidik jari) belum dipilih,
(3) estimasi ukuran daemon Rust belum dibuktikan build nyata,
(4) belum ada prototipe relay untuk mengukur latensi nyata — dokumen ini
sengaja tidak mengklaim angka latensi. Keempatnya adalah pekerjaan fase
implementasi, bukan alasan menunda keputusan arsitektur.
