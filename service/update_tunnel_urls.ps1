# Updates both URL files: NGROK_URL.txt (from ngrok API 4040) and
# CLOUDFLARE_URL.txt (parsed from the cloudflared log). Runs hourly via tasks.
$svc = "E:\CRM_Reports\mkt_rpts_dashboard\service"
$stamp = [DateTime]::Now.ToString("yyyy-MM-dd HH:mm:ss")

# ---- ngrok ----
try {
    $t = Invoke-RestMethod "http://127.0.0.1:4040/api/tunnels" -TimeoutSec 5
    $url = $t.tunnels | Where-Object { $_.proto -eq "https" } | Select-Object -First 1 -ExpandProperty public_url
    if ($url) {
        "NGROK_URL=$url`nUPDATED=$stamp" | Out-File "$svc\NGROK_URL.txt" -Encoding ascii
    }
} catch { }

# ---- cloudflare quick tunnel ----
try {
    $logText = Get-Content "$svc\cloudflared_service.log" -Raw -ErrorAction Stop
    $m = [regex]::Matches($logText, "https://[a-z\-]+\.trycloudflare\.com")
    if ($m.Count -gt 0) {
        # last occurrence = current session
        $cfUrl = $m[$m.Count - 1].Value
        "CLOUDFLARE_URL=$cfUrl`nUPDATED=$stamp" | Out-File "$svc\CLOUDFLARE_URL.txt" -Encoding ascii
    }
} catch { }

# ---- combined quick-reference file ----
$ng = "(ngrok quota exhausted - auto-resumes on reset)"
$cf = "(not running)"
try { $ng = (Get-Content "$svc\NGROK_URL.txt" -First 1) } catch { }
try { $cf = (Get-Content "$svc\CLOUDFLARE_URL.txt" -First 1) } catch { }
"DASHBOARD LINKS - updated $stamp`n1. CLOUDFLARE (free, unlimited): $cf`n2. NGROK (free, 1GB/month cap): $ng" |
    Out-File "$svc\ACTIVE_URLS.txt" -Encoding utf8
