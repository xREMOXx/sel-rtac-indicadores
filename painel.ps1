#Requires -RunAsAdministrator
<#
Controla o painel de indicadores (tarefa agendada PainelIndicadores, porta 8422).
Rode no PowerShell como administrador, na maquina do painel:

    .\painel.ps1 status        # estado da tarefa, porta e fim do log
    .\painel.ps1 iniciar       # sobe o painel
    .\painel.ps1 parar         # derruba o painel (fica fora do ar)
    .\painel.ps1 reiniciar     # parar + iniciar, ~1s fora do ar
    .\painel.ps1 atualizar     # troca o .exe pelo PainelAberturas.exe.novo e reinicia
    .\painel.ps1 instalar      # registra a tarefa (sobe no boot) e inicia
    .\painel.ps1 desinstalar   # para e remove a tarefa; os arquivos ficam

Pasta do painel: a deste script, se o PainelAberturas.exe estiver aqui; senao
C:\PainelAberturas. Outra pasta: -Pasta "D:\Paineis\PainelAberturas".

Tela, logo e nomes NAO precisam deste script: edite painel.html, logo.png ou
nomes_equipamento.json na pasta e de F5. Veja "Corrigir sem derrubar o servico"
no README.

A tarefa roda como SYSTEM: sobe no boot sem ninguem logado, sem janela, e
reinicia sozinha se cair. Nao e servico do Windows (nao aparece em
services.msc), mas entrega o mesmo comportamento sem wrapper (NSSM, WinSW).
#>
param(
    [Parameter(Mandatory, Position = 0)]
    [ValidateSet("status", "iniciar", "parar", "reiniciar", "atualizar", "instalar", "desinstalar")]
    [string]$Acao,

    [string]$Pasta = $(if (Test-Path (Join-Path $PSScriptRoot "PainelAberturas.exe")) { $PSScriptRoot }
                       else { "C:\PainelAberturas" }),

    # So no instalar: conta que pode editar os arquivos da pasta sem elevacao.
    # Sem isso, so Administradores e SYSTEM enxergam a pasta.
    [string]$Mantenedor
)

$ErrorActionPreference = "Stop"
$TAREFA = "PainelIndicadores"
$PORTA = 8422
$exe = Join-Path $Pasta "PainelAberturas.exe"
$novo = "$exe.novo"
$log = Join-Path $Pasta "painel_indicadores.log"

function Get-Tarefa { Get-ScheduledTask -TaskName $TAREFA -ErrorAction SilentlyContinue }

function Assert-Instalado {
    if (-not (Get-Tarefa)) { throw "Tarefa $TAREFA nao instalada. Rode: .\painel.ps1 instalar" }
}

function Get-Escutando {
    Get-NetTCPConnection -LocalPort $PORTA -State Listen -ErrorAction SilentlyContinue
}

function Stop-Painel {
    Assert-Instalado
    Stop-ScheduledTask -TaskName $TAREFA
    # Stop-ScheduledTask mata so o cmd.exe que a tarefa iniciou. O exe e filho
    # dele e no Windows sobrevive a morte do pai, segurando a porta. O
    # PyInstaller ainda roda o exe em dois processos (bootloader + python).
    # Entao mata pelo nome (vale mesmo com o .exe renomeado para .bak, o nome
    # do processo nao muda) e por quem escuta a porta.
    $alvos = @(Get-Process PainelAberturas -ErrorAction SilentlyContinue | ForEach-Object Id)
    $alvos += @(Get-Escutando | ForEach-Object OwningProcess)
    $alvos | Sort-Object -Unique | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }

    for ($i = 0; $i -lt 20 -and (Get-Escutando); $i++) { Start-Sleep -Milliseconds 500 }
    if (Get-Escutando) { throw "A porta $PORTA continua aberta. Veja quem a segura: Get-NetTCPConnection -LocalPort $PORTA" }
    Write-Host "Painel parado (porta $PORTA fechada)."
}

function Start-Painel {
    Assert-Instalado
    if (Get-Escutando) {
        Write-Host "Painel ja esta rodando (porta $PORTA aberta). Para trocar de versao: .\painel.ps1 reiniciar"
        return
    }
    Start-ScheduledTask -TaskName $TAREFA
    for ($i = 0; $i -lt 20 -and -not (Get-Escutando); $i++) { Start-Sleep -Milliseconds 500 }
    Show-Status
}

function Show-Status {
    $t = Get-Tarefa
    if (-not $t) { Write-Host "Tarefa ${TAREFA}: nao instalada."; return }
    $info = $t | Get-ScheduledTaskInfo
    $porta = Get-Escutando
    Write-Host "Tarefa:  $TAREFA ($($t.State))"
    Write-Host "Ultima:  $($info.LastRunTime)  resultado $($info.LastTaskResult)"
    Write-Host "Porta:   $PORTA $(if ($porta) { 'respondendo' } else { 'FECHADA' })"
    Write-Host "Pasta:   $Pasta"
    if (Test-Path $novo) { Write-Host "Aviso:   existe $novo esperando: .\painel.ps1 atualizar" }
    if (Test-Path $log) { Write-Host "--- log ---"; Get-Content $log -Tail 4 }
}

function Install-Painel {
    if (-not (Test-Path $exe)) {
        throw "Nao achei $exe. Gere o executavel com o PyInstaller e copie pra essa pasta, ou passe -Pasta."
    }
    if (-not (Test-Path (Join-Path $Pasta ".env"))) {
        throw "Nao achei o .env em $Pasta. Sem ele o painel sobe e morre com 'Faltando no .env', no log, sem console pra mostrar."
    }

    # Pasta criada em C:\ herda leitura pra BUILTIN\Usuarios: qualquer conta
    # local leria a senha do RTAC no .env. Fica so SYSTEM e Administradores.
    # SIDs em vez de nomes: "Administradores"/"Administrators" depende do idioma.
    $acl = @("*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F")
    if ($Mantenedor) { $acl += "${Mantenedor}:(OI)(CI)F" }
    Write-Host "Restringindo o acesso a $Pasta..."
    icacls $Pasta /inheritance:r /grant $acl | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "icacls falhou em $Pasta com codigo $LASTEXITCODE." }

    # cmd /c so pra redirecionar o log: headless, e o unico lugar onde aparece
    # o detalhe de um erro da API, que de proposito nao vai pro navegador.
    $action = New-ScheduledTaskAction -Execute "cmd.exe" `
        -Argument "/c `"`"$exe`" >> `"$log`" 2>&1`"" -WorkingDirectory $Pasta
    $principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
        -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $TAREFA -Action $action -Principal $principal `
        -Settings $settings -Trigger (New-ScheduledTaskTrigger -AtStartup) `
        -Description "Painel de historico de aberturas do RTAC SEL, porta $PORTA" -Force | Out-Null
    Write-Host "Tarefa $TAREFA registrada."
    Start-Painel
}

switch ($Acao) {
    "status"      { Show-Status }
    "iniciar"     { Start-Painel }
    "parar"       { Stop-Painel }
    "reiniciar"   { Stop-Painel; Start-Painel }
    "instalar"    { Install-Painel }
    "desinstalar" {
        if (Get-Tarefa) {
            Stop-Painel
            Unregister-ScheduledTask -TaskName $TAREFA -Confirm:$false
            Write-Host "Tarefa $TAREFA removida. Os arquivos em $Pasta continuam la."
        } else { Write-Host "Tarefa $TAREFA ja nao existe." }
    }
    "atualizar" {
        if (-not (Test-Path $novo)) { throw "Nao achei $novo. Copie o exe novo com esse nome antes." }
        Stop-Painel
        $bak = "PainelAberturas.exe.{0:yyyy-MM-dd_HHmm}.bak" -f (Get-Date)
        Rename-Item $exe $bak
        Rename-Item $novo "PainelAberturas.exe"
        Write-Host "Exe trocado. Anterior guardado como $bak (para desfazer: parar, apagar o exe, renomear o .bak)."
        Start-Painel
    }
}
