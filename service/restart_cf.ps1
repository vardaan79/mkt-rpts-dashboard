$svc = "E:\CRM_Reports\mkt_rpts_dashboard\service"
schtasks /Run /TN "MKT_Dashboard_Cloudflared"
Start-Sleep 15
# parse the newest trycloudflare URL from the cloudflared log
$logText = Get-Content "$svc\cloudflared_service.log" -Raw
$m = [regex]::Matches($logText, "https://[a-z\-]+\.trycloudflare\.com")
$cfUrl = $m[$m.Count - 1].Value
$stamp = [DateTime]::Now.ToString("yyyy-MM-dd HH:mm:ss")
"CLOUDFLARE_URL=$cfUrl`nUPDATED=$stamp" | Out-File "$svc\CLOUDFLARE_URL.txt" -Encoding ascii
# test it
try {
    $r = Invoke-WebRequest -Uri "$cfUrl/login" -TimeoutSec 30 -UseBasicParsing -Headers @{ "User-Agent" = "Mozilla/5.0" }
    "CHECK: $($r.StatusCode) OK" | Out-File "$svc\CLOUDFLARE_URL.txt" -Append -Encoding ascii
    "VERIFY OK: $cfUrl -> $($r.StatusCode)"
} catch {
    "VERIFY FAILED: $($_.Exception.Message)" | Out-File "$svc\CLOUDFLARE_URL.txt" -Append -Encoding ascii
}
$cfUrl
