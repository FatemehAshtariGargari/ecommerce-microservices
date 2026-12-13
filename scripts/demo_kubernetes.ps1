# Narrated-by-banners demo of the Kubernetes deployment (used to record the demo video).
#   powershell -File scripts/demo_kubernetes.ps1 -Python <path-to-python> [-Done <sentinel-file>]
param(
  [Parameter(Mandatory = $true)][string]$Python,
  [string]$Done = ""
)

$ErrorActionPreference = "Continue"
$Host.UI.RawUI.WindowTitle = "K8S-DEMO"
Set-Location (Split-Path -Parent $PSScriptRoot)

function Banner([string]$text) {
  Write-Host ""
  Write-Host ("=" * 78) -ForegroundColor Cyan
  Write-Host "  $text" -ForegroundColor Cyan
  Write-Host ("=" * 78) -ForegroundColor Cyan
  Start-Sleep -Seconds 2
}

function Run([string]$cmd, [int]$pause = 4) {
  Write-Host "PS> $cmd" -ForegroundColor Yellow
  Start-Sleep -Milliseconds 800
  Invoke-Expression $cmd
  Start-Sleep -Seconds $pause
}

Clear-Host
Banner "Microservice shop on Kubernetes - demo"
Run "kubectl get nodes" 3

Banner "1. Everything runs in namespace 'shop': 5 microservices, databases, RabbitMQ, monitoring"
Run "kubectl -n shop get pods" 6

Banner "2. Services, Ingress (public entry point) and autoscalers (HPA)"
Run "kubectl -n shop get svc" 4
Run "kubectl -n shop get ingress" 4
Run "kubectl -n shop get hpa" 5

Banner "3. End-to-end test through the Ingress controller (13 checks)"
$env:HOST_HEADER = "shop.local"
$env:BASE_URL = "http://127.0.0.1"
Run "& '$Python' scripts/e2e_smoke.py" 5

Banner "4. Self-healing: delete both order-service pods, Kubernetes recreates them"
Run "kubectl -n shop delete pod -l app=order-service --wait=false" 2
for ($i = 0; $i -lt 6; $i++) {
  kubectl -n shop get pods -l app=order-service
  Write-Host ""
  Start-Sleep -Seconds 4
}

Banner "5. Resource usage (metrics-server) and autoscaler state"
Run "kubectl -n shop top pods" 5
Run "kubectl -n shop get hpa" 4

Banner "Demo finished"
Start-Sleep -Seconds 4
if ($Done) { Set-Content -Path $Done -Value "done" }
