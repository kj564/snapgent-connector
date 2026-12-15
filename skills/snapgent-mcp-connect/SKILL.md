---
name: snapgent-mcp-connect
description: Connect MCP servers to the Snapgent/NexusAgent extension (Muse provider, kj564/snapgent-connector) — GitHub remote MCP via fine-grained PAT without OAuth App/homepage, localhost HTTP MCP, custom HTTP MCP, standalone OS control default, optional VS Code/Roblox targets, memory, token safety, and troubleshooting 401/403/CSP/CORS/stale servers. Use whenever imi asks to connect/add/fix an MCP server or connector in NexusAgent/Snapgent, or is confused by OAuth homepage/callback fields.
---

# Snapgent MCP Connect

Playbook for connecting MCP servers to NexusAgent (extension v4.5.0+, package
`~/workspace/projects/snapgent-muse/package/`, branch `feat/muse-provider`,
PR #1 in `kj564/snapgent-connector`). Reply to imi in Indonesian.

## The GitHub confusion, resolved first

GitHub's remote MCP server is `https://api.githubcopilot.com/mcp/`. One-click
OAuth only works in hosts that have a registered GitHub/OAuth App (VS Code
etc.). NexusAgent is not registered, so — like Cursor / Claude Code — it
authenticates with a **fine-grained PAT** sent as `Authorization: Bearer`.

Therefore the user must **never** be told to create an OAuth App, homepage
URL, or callback URL for GitHub MCP in this extension. The old Client
ID/Client Secret fields in the popup are deprecated legacy Basic auth for
other servers; GitHub does not use them.

## Connect recipes (popup: ikon NexusAgent → Connector MCP → + Tambah)

### GitHub (preset, 1 klik)

1. Klik preset **GitHub** — nama `github` dan URL
   `https://api.githubcopilot.com/mcp/` terisi otomatis.
2. Buat fine-grained PAT di
   https://github.com/settings/personal-access-tokens/new — scope minimal
   **read-only dulu** (repository permissions sesuai kebutuhan), expiry
   pendek (mis. 30 hari). Tambahkan write scope hanya kalau memang perlu.
3. Paste PAT ke field token, klik **Connect**, setujui izin host untuk
   `https://api.githubcopilot.com` (optional_host_permissions per-origin).
4. Sukses = baris `github` hijau dengan jumlah tools + "token tersimpan".
   Gagal = pesan error di bawah nama server; perbaiki lalu klik **Test**.

### Localhost HTTP MCP (preset)

Server MCP yang jalan di laptop user, mis. `http://127.0.0.1:3000/mcp`.
Plain `http://` hanya boleh loopback. Token dikosongkan kecuali servernya
meminta Bearer token. Server harus sudah jalan sebelum Connect/Test.

### Custom HTTP MCP (preset)

URL `https://…/mcp` untuk remote (http remote ditolak validator), token
Bearer opsional, header custom JSON opsional di bagian Lanjutan (maks 8,
tidak bisa override Authorization/Cookie). Izin host diminta per-origin.

### Bridge stdio (bukan HTTP)

Kendali OS (`os`, default standalone), memory, dan Roblox Studio jalan
lewat bridge lokal (`bridge.py`, `ws://127.0.0.1:17613`), bukan HTTP MCP.
**VS Code opsional murni sejak v4.5.0**: tidak terdaftar di config
default, `vscode_mcp.py` di `optional/`, aktif hanya via toggle popup
Lanjutan "VS Code (opsional)" atau `setup-config.ps1 -EnableVsCode`.
Jangan pernah menyuruh user membuka VS Code untuk jalur default.
Config lama berisi `vscode` tidak dihapus diam-diam; entry custom tidak
dicabut toggle. Pilih jenis "Lokal (stdio…)" di popup hanya untuk
menambah server stdio baru ke bridge. Bridge harus jalan (`start.bat`,
Python 3, `bridge.exe` lama di-rename).

## Kapan stdio vs HTTP

- **stdio via bridge**: server lokal berupa command/script (os, memory,
  Roblox StudioMCP, VS Code opsional, script Python/Node user). Butuh bridge jalan.
- **HTTP MCP via extension**: server remote (GitHub) atau server lokal yang
  sudah expose HTTP. Tidak butuh bridge; extension fetch langsung.

## Aturan keamanan token (tidak bisa ditawar)

- Jangan pernah minta/terima PAT/token user di chat. User paste sendiri di
  field password popup; field dikosongkan setelah submit.
- Token disimpan di `chrome.storage.local` browser user, hanya dikirim
  sebagai header ke URL server itu sendiri, tidak pernah di-log, tidak
  pernah masuk status/UI (status hanya boolean `hasToken`).
- Jangan hardcode token di kode, zip, repo, panduan, atau skill ini.
- Sarankan fine-grained PAT scope minimal read-only + expiry pendek;
  cabut token = hapus connector di popup (✕) dan/atau revoke di GitHub.
- Jangan longgarkan CSP/host permission melebihi v4.1.1: remote HTTPS tetap
  `optional_host_permissions` per-origin, bukan `<all_urls>` permanen.
- Bridge tetap `127.0.0.1` saja; jangan expose port 17613 ke jaringan.

## Troubleshooting

- **401 Unauthorized** — token ditolak: expired/dicabut/salah copy. Buat PAT
  baru, hapus connector lama, tambah ulang, atau ganti token lalu Test.
- **403 Forbidden** — scope/izin kurang (GitHub: repository permissions),
  atau server menolak origin. Tambah scope minimal yang dibutuhkan.
- **404** — URL/path salah. GitHub persis `https://api.githubcopilot.com/mcp/`.
- **Tidak bisa connect (network/CORS/CSP/izin host)** — localhost: server
  mati/port salah; remote: izin host origin itu belum disetujui di popup.
  CSP extension sejak v4.1.1 sudah mengizinkan HTTP MCP; kalau error CSP
  muncul lagi, extension belum ter-reload ke versi baru.
- **Timeout** — server tidak menjawab; cek server lokal jalan + port benar.
- **Server basi** (mis. `https://localhost:3000/mcp` sisa config lama yang
  error tiap startup): hapus lewat ✕ di daftar connector popup — daftar
  tetap muncul walau bridge offline. Config tidak dihapus diam-diam.
- **`background.scripts` MV2 error** — manifest lama; update ke ≥4.1.1,
  reload extension di `chrome://extensions`.
- **Tools 0 padahal connected** — untuk target opsional VS Code: belum
  buka folder project; Roblox: belum buka place / MCP belum di-enable.
  Target default Kendali OS harus 18 tools tanpa keduanya; kalau 0,
  cek bridge/`os_mcp.py`/Python, bukan VS Code.

## Implementasi (untuk agent yang mengubah kode)

- Preset + header Bearer/Basic + redaksi + terjemahan error: pure logic di
  `snapgent-extension/core/guard.js` (`HTTP_MCP_PRESETS`,
  `buildHttpMcpHeaders`, `redactSecrets`, `describeHttpMcpError`,
  `validateHttpMcpUrl`), dipakai background + popup + node tests.
- `background.js`: `httpMcpRequest` (Accept JSON+SSE, parse SSE, simpan
  `Mcp-Session-Id`), `initAllHttpServers` paralel `Promise.allSettled`
  dengan dedupe startup, pesan `test_server` untuk Test/Reconnect per
  server, status per server tanpa token.
- `popup.html`/`popup.js`: preset GitHub/Localhost/Custom, field token
  password, OAuth lama di-deprecate, status+error+Test per server.
- Test: `node tests/test-muse-provider.js` dari root package; pin preset
  GitHub, Bearer terbentuk, token tidak bocor di log/status, validasi URL.
- Deliverable pola imi: zip root `snapgent-connector-main/` untuk upgrade
  in-place `D:\LOL\Downloads\`, push branch `feat/muse-provider` PR #1,
  main tidak ditimpa, laporkan ukuran+SHA256+commit.

## Kendali OS v4.4.0/v4.5.0 standalone (lokal-tab, tanpa relay, tanpa VS Code)

Server `os` (`os_mcp.py`, 18 tool `os_*`) adalah target default
standalone; VS Code/Roblox hanya tambahan opsional. Approval bertier ditegakkan bridge (`os_policy.py`):
Tier 0/1 auto tercatat audit, Tier 2 approval per aksi (selalu hanya
pola non-sensitif, terlihat + bisa dicabut di popup), Tier 3 hapus
tanpa selalu, file sensitif/path luar roots/shell destruktif ditolak
selalu. Screenshot/input opt-in default mati + tetap approval. Pause
di popup = kill switch semua tool OS. Audit `logs/audit.jsonl`
hash-chain, tanpa isi clipboard/teks/token. Auto-start chat kosong
toggle popup default nyala; chat berisi tidak disuntik bootstrap.
Jangan pernah menyarankan Cloudflare/relay/daemon/Tailscale untuk
jalur ini — user menolaknya, tab terbuka tidak masalah. Approval
hanya dari kartu bar/popup, jangan minta user mengetik persetujuan
di chat, jangan retry tool yang ditolak/kedaluwarsa.
