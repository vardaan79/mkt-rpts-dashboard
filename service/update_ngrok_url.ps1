# Reads the current public URL from ngrok's local API (127.0.0.1:4040) and writes it
# to NGROK_URL.txt next to this script. Runs 20s after boot via the URL-update task,
# and can be run manually any time:  powershell -File update_ngrok_url.ps1
$out = Join-Path $PSScriptRoot "NGROK_URL.txt"
for ($i = 0; $i -lt 10; $i++) {
    try {
        $t = Invoke-RestMethod "http://127.0.0.1:4040/api/tunnels" -TimeoutSec 5
        $url = $t.tunnels | Where-Object { $_.proto -eq "https" } | Select-Object -First 1 -ExpandProperty public_url
        if ($url) {
            "NGROK_URL=$url`nUPDATED=$([DateTime]::Now.ToString('yyyy-MM-dd HH:mm:ss'))" | Out-File $out -Encoding ascii
            exit 0
        }
    } catch { }
    Start-Sleep -Seconds 3
}
"NGROK_URL=unavailable`nUPDATED=$([DateTime]::Now.ToString('yyyy-MM-dd HH:mm:ss'))" | Out-File $out -Encoding ascii
