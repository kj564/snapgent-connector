# optional/ — server MCP opsional

Folder ini berisi server MCP yang **tidak wajib** dan **tidak aktif secara
default**. Sejak v4.5.0 Snapgent berjalan standalone: target defaultnya
adalah kendali OS (`os_mcp.py` di root paket) lewat tab extension +
bridge lokal `127.0.0.1`, tanpa VS Code, tanpa Cloudflare/relay/daemon.

## vscode_mcp.py — VS Code (murni opsional)

`vscode_mcp.py` adalah server MCP untuk bekerja di folder project yang
sedang terbuka di VS Code. Ia hanya berjalan kalau Anda mengaktifkannya
sendiri; config baru tidak berisi entry `vscode` sama sekali, dan entry
`vscode` lama dari instalasi sebelumnya dibiarkan apa adanya (tidak
dihapus, tidak diubah) sampai Anda sendiri yang menonaktifkannya.

Cara mengaktifkan (pilih salah satu):

1. **Toggle di popup extension** — buka popup Snapgent, bagian
   **Lanjutan**, nyalakan toggle **VS Code**. Bridge yang menyusun entry
   tetapnya sendiri (`python optional/vscode_mcp.py`) dan me-restart
   server; matikan toggle yang sama untuk menonaktifkannya lagi.
2. **Setup script** — jalankan:

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup-config.ps1 -EnableVsCode
   ```

   Tanpa `-EnableVsCode`, setup tidak mendaftarkan VS Code. Layout
   instalasi lama (`vscode_mcp.py` di root paket atau `vscode_mcp.exe`)
   tetap dikenali sebagai fallback.

Catatan:

- Syarat "folder project terbuka di VS Code" hanya berlaku untuk tool
  server `vscode` ini sendiri. Kendali OS, memory, dan Roblox Studio
  (bila terdeteksi) tidak membutuhkannya.
- Entry `vscode` custom buatan Anda sendiri di `config.json` tidak akan
  ditimpa atau dihapus oleh toggle/setup — ubah manual di `config.json`
  bila ingin mengganti atau menonaktifkannya.
- Menonaktifkan VS Code tidak menghapus file ini; menyalakannya lagi
  cukup lewat toggle yang sama.
