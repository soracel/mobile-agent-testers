# Windows version of setup.sh (PowerShell 5.1 or 7). Run it from the repo folder:
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1
# Setup fills missing secrets and publishes the public key for encrypted results.
$ErrorActionPreference = "Continue"
if (-not (Get-Command gh -ErrorAction SilentlyContinue)) { Write-Host "Install the GitHub CLI: winget install --id GitHub.cli"; exit 1 }
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Write-Host "Install Git: winget install --id Git.Git"; exit 1 }
gh auth status *> $null; if ($LASTEXITCODE -ne 0) { Write-Host "Run: gh auth login"; exit 1 }

# openssl ships with Git for Windows
$openssl = (Get-Command openssl -ErrorAction SilentlyContinue).Source
if (-not $openssl) {
  $gitDir = Split-Path (Split-Path (Get-Command git).Source)
  $openssl = @("$gitDir\usr\bin\openssl.exe", "$env:ProgramFiles\Git\usr\bin\openssl.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $openssl) { Write-Host "openssl not found: install Git for Windows (winget install --id Git.Git)"; exit 1 }

$repo = gh repo view --json nameWithOwner -q .nameWithOwner
if ($LASTEXITCODE -ne 0 -or !$repo) { throw "Could not determine the testers repository." }
Write-Host "Setting up agent testers for $repo"
if ((gh repo view $repo --json visibility -q .visibility) -eq "PRIVATE") {
  Write-Host "Note: $repo is private. GitHub's runners are only free for public repos: here each macOS minute counts ten times against your Actions minutes."
}

# gh secret can otherwise target a different remote from gh repo view.
$secrets = @(gh secret list -R $repo --json name -q ".[].name")
if ($LASTEXITCODE -ne 0) { throw "Could not list secrets for $repo." }

$hasOpenAI = $secrets -contains "OPENAI_API_KEY"
$hasClaude = $secrets -contains "CLAUDE_CODE_OAUTH_TOKEN" -or $secrets -contains "ANTHROPIC_API_KEY"
if ($hasOpenAI) { Write-Host "OPENAI_API_KEY already set on $repo" }
if ($hasClaude -and !$hasOpenAI) {
  Write-Host "Claude is configured. To add Codex, run:"
  Write-Host "  gh secret set OPENAI_API_KEY -R $repo"
} elseif (!$hasClaude -and !$hasOpenAI) {
  Write-Host ""
  Write-Host "Choose a credential for GitHub Actions"
  Write-Host "  1) a Claude Pro/Max subscription: run 'claude setup-token' in another terminal and paste the token"
  Write-Host "  2) an Anthropic API key (pay per token)"
  Write-Host "  3) an OpenAI API key for Codex (API usage billed separately from ChatGPT)"
  do { $choice = Read-Host "Choose 1, 2 or 3" } while ($choice -notin "1", "2", "3")
  switch ($choice) {
    "1" { $name = "CLAUDE_CODE_OAUTH_TOKEN"; $prefix = "sk-ant-oat" }
    "2" { $name = "ANTHROPIC_API_KEY"; $prefix = "sk-ant-api" }
    "3" { $name = "OPENAI_API_KEY"; $prefix = "sk-"; $hasOpenAI = $true }
  }
  do {
    $secure = Read-Host "Paste it (hidden)" -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { $plain = ([Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)).Trim() }
    finally {
      [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
      $secure.Dispose()
    }
    if (-not $plain) { Write-Host "Nothing pasted, try again." }
  } while (-not $plain)
  if (-not $plain.StartsWith($prefix)) { Write-Host "Warning: it does not start with $prefix." }
  try {
    $plain | gh secret set $name -R $repo
    if ($LASTEXITCODE -ne 0) { throw "Could not set $name on $repo." }
  } finally { Remove-Variable plain }
  Write-Host "Secret $name set"
}

if ($secrets -notcontains "ARTIFACT_PASSPHRASE") {
  $bytes = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  $passphrase = ($bytes | ForEach-Object { $_.ToString("x2") }) -join ""
  try {
    $passphrase | gh secret set ARTIFACT_PASSPHRASE -R $repo
    if ($LASTEXITCODE -ne 0) { throw "Could not set ARTIFACT_PASSPHRASE on $repo." }
  } finally { Remove-Variable passphrase }
  Write-Host "Secret ARTIFACT_PASSPHRASE set"
}

$branch = git symbolic-ref --quiet --short HEAD
if ($LASTEXITCODE -ne 0) { throw "Check out a branch before setting up the results key." }

# Match the workflow's template fingerprint even on a CRLF checkout.
$templateKey = "3852fd09efc2d4fca26e8154e0595b241b82b850ddcc78bbee2961b03fb3a551"
$fingerprint = $null
if (Test-Path results_public.pem -PathType Leaf) {
  $publicKey = [IO.File]::ReadAllText((Resolve-Path results_public.pem))
  $pem = [Text.Encoding]::ASCII.GetBytes($publicKey.Replace("`r", ""))
  if ($pem.Length) {
    $sha256 = [Security.Cryptography.SHA256]::Create()
    try { $fingerprint = [BitConverter]::ToString($sha256.ComputeHash($pem)) -replace "-", "" }
    finally { $sha256.Dispose() }
  }
}
if ($fingerprint -and $fingerprint -ne $templateKey) {
  & $openssl pkey -pubin -in results_public.pem -noout
  if ($LASTEXITCODE -ne 0) { throw "Could not read results_public.pem." }
  Write-Host "Keeping results_public.pem. Collect reports on the machine that holds the matching private key."
} else {
  $keyDir = Join-Path $HOME ".mobile-agent-testers"
  New-Item -ItemType Directory -Force -Path $keyDir -ErrorAction Stop | Out-Null
  $priv = Join-Path $keyDir (($repo -replace "/", "_") + ".pem")
  if (-not (Test-Path $priv)) {
    & $openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -out $priv 2>$null
    if ($LASTEXITCODE -ne 0) { throw "Could not generate the results key." }
    Write-Host "Private key created: $priv (keep it safe, never commit it)"
  }
  & $openssl pkey -in $priv -pubout -out results_public.pem
  if ($LASTEXITCODE -ne 0) { throw "Could not export the results public key." }
}

git add -- results_public.pem
if ($LASTEXITCODE -ne 0) { throw "Could not stage the results public key." }
git diff --cached --quiet -- results_public.pem
if ($LASTEXITCODE -gt 1) { throw "Could not check the results public key." }
if ($LASTEXITCODE -eq 1) {
  git commit -qm "Add results public key" -- results_public.pem
  if ($LASTEXITCODE -ne 0) { throw "Could not commit the results public key." }
}

# Verify the key on the branch used for the demo, including after a failed push.
$localKey = git rev-parse HEAD:results_public.pem
if ($LASTEXITCODE -ne 0) { throw "Could not find the committed results public key." }
$owner, $repoName = $repo -split "/", 2
$keyQuery = @'
query($owner:String!, $name:String!, $expression:String!) {
  repository(owner:$owner, name:$name) { object(expression:$expression) { oid } }
}
'@
$remoteKey = gh api graphql -f "query=$keyQuery" -f "owner=$owner" -f "name=$repoName" `
  -f "expression=refs/heads/${branch}:results_public.pem" -q ".data.repository.object.oid // empty"
if ($LASTEXITCODE -ne 0) { throw "Could not verify the results public key on $repo ($branch)." }
if ($localKey -ne $remoteKey) {
  $repoUrl = gh repo view $repo --json url -q .url
  if ($LASTEXITCODE -ne 0 -or !$repoUrl) { throw "Could not determine the URL of $repo." }
  git -c 'credential.helper=!gh auth git-credential' push -q $repoUrl HEAD
  if ($LASTEXITCODE -ne 0) { throw "Could not push the results public key to $repo. Push the current branch there before running the demo." }
  Write-Host "Results public key pushed"
}

$demoModel = if ($hasOpenAI -and !$hasClaude) { " -f model=codex" } else { "" }
Write-Host ""
Write-Host "Done. Run the demo (2 Android + 2 iOS testers on the demo app, about 20 min):"
$quotedBranch = "'" + $branch.Replace("'", "''") + "'"
Write-Host "  gh workflow run agent-testers.yml -R $repo --ref $quotedBranch$demoModel"
Write-Host "Follow it:"
Write-Host "  gh run watch -R $repo"
