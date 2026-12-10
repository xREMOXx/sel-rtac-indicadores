# Indicadores: aberturas de equipamentos da rede de distribuição

Painel web que mostra o histórico de aberturas de religadores, disjuntores e
chaves, lido da API REST do RTAC SEL. Para cada abertura mostra a hora e quanto
tempo levou até o fechamento seguinte.

O painel é **somente leitura**. Ele só faz `GET`. Nunca escreve, nunca comanda
equipamento, nunca altera configuração do RTAC.

Nada específico de uma rede está no código. Você cria os arquivos da sua
instalação seguindo os passos abaixo.

---

## Antes de começar

Confira estes três itens. Se algum faltar, resolva primeiro.

1. **Python 3.10 ou mais novo** instalado. Confira abrindo o PowerShell e
   digitando:

   ```powershell
   py --version
   ```

   Se aparecer "não é reconhecido", instale de python.org e marque a opção
   "Add Python to PATH" durante a instalação.

2. **A máquina alcança o RTAC.** Troque `10.0.0.196` pelo endereço do seu:

   ```powershell
   Test-NetConnection 10.0.0.196 -Port 443
   ```

   Precisa aparecer `TcpTestSucceeded : True`. Se aparecer `False`, o problema é
   de rede ou de rota, e nenhum passo seguinte vai funcionar.

3. **Uma conta de serviço no RTAC.** Se você ainda não tem, ela é criada no
   Passo 1.

---

## Passo 1: criar a conta de serviço no RTAC

Não use a sua conta de operador. Não use a conta de engenharia. Não use
nenhuma conta que consiga comandar equipamento.

O motivo: a senha fica em texto puro num arquivo dessa máquina. Se ela vazar, o
estrago possível é o que a conta permite fazer, e não o que este código faz.

O painel precisa de exatamente duas permissões: `API_Login` e `Report_Read`.

**No RTAC, vá em User, depois User Roles.** Você tem duas opções:

* **Recomendado.** Crie um papel novo e marque apenas `API_Login` e
  `Report_Read`. É o menor privilégio que faz o painel funcionar.
* **Aceitável.** Use o papel `Monitor`, que já vem de fábrica. Ele funciona,
  mas carrega a permissão `Reboot_Device` junto. Quem tiver essa senha
  consegue reiniciar o RTAC.

**Não use o papel `File Transfer`.** Ele tem `Report_Read` mas não tem
`API_Login`. Toda requisição volta erro `401`, e parece senha errada quando na
verdade é papel errado. `File Transfer` dá acesso por SFTP, não por API.

**Depois crie o usuário** e associe ao papel escolhido. Duas regras para a
senha:

1. Diferente do nome de usuário.
2. Não reaproveitada de nenhum outro sistema.

Anote usuário e senha. Você vai usar no Passo 3.

---

## Passo 2: instalar as dependências

Abra o PowerShell **na pasta `indicadores`** e rode:

```powershell
py -m pip install -r requirements.txt
```

Isso instala `requests`, `urllib3` e `python-dotenv`. O painel é autocontido:
não importa nada de fora desta pasta.

---

## Passo 3: criar o arquivo `.env`

Este arquivo guarda o endereço e a credencial do RTAC. Ele nunca vai para o
repositório.

Ainda na pasta `indicadores`:

```powershell
Copy-Item .env.example .env
notepad .env
```

Preencha três campos, no mínimo:

| Campo | O que colocar |
|---|---|
| `SEL_RTAC_HOST` | endereço do RTAC na sua rede, sem `https://` |
| `SEL_RTAC_USER` | o usuário criado no Passo 1 |
| `SEL_RTAC_PASSWORD` | a senha dele |

Os outros campos já vêm com valor que funciona na maioria das instalações. O
próprio `.env.example` explica cada um, caso precise mexer.

Um deles merece atenção: `PAINEL_CARIMBO_RTAC`, que diz como interpretar o
relógio do seu RTAC. O padrão funciona na maioria dos casos, mas quando não
funciona o painel não acusa erro nenhum: ele simplesmente mostra todos os
horários deslocados. O Passo 5.1 tem a conferência, que leva um minuto.

Salve e feche o Notepad.

---

## Passo 4: testar a interface sem tocar no RTAC

Este passo é opcional, mas vale fazer antes do painel real. Ele mostra se a
interface funciona na sua máquina, usando dados falsos.

```powershell
py mock_aberturas.py
```

Abra `http://localhost:8423` no navegador. Você vai ver 7 anos de histórico
inventado. Nenhuma conexão é feita com o RTAC, e o `.env` nem é lido.

Para parar, volte ao PowerShell e aperte `Ctrl+C`.

---

## Passo 5: subir o painel de verdade

```powershell
py historico_aberturas.py
```

Abra `http://localhost:8422`.

A primeira carga demora, porque o painel busca o histórico completo de cada
equipamento. Acompanhe o PowerShell: quando aparecer a linha
`N equipamentos, M aberturas no total`, os dados estão prontos.

Enquanto a janela do PowerShell estiver aberta, o painel roda. Fechar a janela
mata o painel.

---

## Passo 5.1: conferir se o horário está certo

Faça isto na primeira vez que subir o painel. É rápido e evita um erro que
passa despercebido por semanas.

Abra qualquer mês com ocorrências e compare a hora de uma abertura com a hora
em que a operação abriu a ordem de falta de energia correspondente. Se bater,
está certo e você não precisa mexer em nada.

Se estiver deslocada exatamente pelo offset do seu fuso, por exemplo 3 horas
no Brasil, o seu RTAC carimba a hora do próprio relógio mas rotula o campo
como `+00:00`. O padrão do painel (`local`) já trata esse caso. Se o seu RTAC
carimba UTC de verdade, ponha no `.env`:

```
PAINEL_CARIMBO_RTAC=utc
```

Para decidir sem depender de comparar com ordens, use os eventos
`Acknowledged` do histórico de alarme. Reconhecer alarme é ação humana e segue
expediente: se a distribuição por hora do carimbo cru concentra no horário
comercial, o carimbo é local; se concentra deslocada pelo seu offset, é UTC.

A **duração** até o restabelecimento está certa nos dois modos, por ser
diferença entre dois carimbos deslocados igualmente. O que muda é só a hora
exibida.

---

## Passo 6: colocar os nomes dos alimentadores

Opcional. Sem este passo, cada equipamento aparece só com o código, por exemplo
`RL-01`. Nada quebra.

O nome do alimentador não existe na API de alarmes nem no `dicionario_tags.csv`.
Ele só existe no projeto de HMI do seu RTAC.

1. Descubra o nome do seu projeto de HMI:

   ```
   GET /api/v1/hmi/projects
   ```

2. Baixe o projeto:

   ```
   GET /api/v1/hmi/projects/<NOME_QUE_APARECEU>
   ```

   A resposta é um JSON. O campo `Contents` traz o XML do HMI comprimido em
   LZMA *alone* e codificado em base64. Descompacte e procure os
   `DiagramTitle`. Eles vêm no formato `RL-01 (0000) - NOME DO ALIMENTADOR`.

3. Monte o arquivo:

   ```powershell
   Copy-Item nomes_equipamento.exemplo.json nomes_equipamento.json
   notepad nomes_equipamento.json
   ```

   A chave é o código como ele aparece **no começo** do campo `Category` do
   alarme. Se o `Category` é `RL-01 RELIGADOR`, a chave é `RL-01`. O valor é o
   nome que você quer ver no painel.

4. Reinicie o painel (`Ctrl+C` e rode de novo).

Equipamento que não estiver no arquivo continua aparecendo só com o código.
Chaves de interligação, bancos de capacitor e os disjuntores da subestação
normalmente não têm nome no HMI, então esse é o comportamento esperado para
eles.

Se você já usa a pasta de produção descrita em "Colocar em produção", copie o
arquivo pronto para lá também. Cada pasta lê o seu.

---

## Passo 6.1: escolher o que entra no painel

Opcional. Sem este passo, o painel mostra todo o histórico e todos os
religadores, disjuntores e chaves.

Dois recortes comuns:

* **Ano inicial.** Se o RTAC já ficou sem sincronismo de relógio, o histórico
  pode ter eventos com data impossível, como o ano 2000.
* **Equipamentos fora.** Banco de capacitor abre por operação, não por falta.
  Disjuntor também é manobra: se o seu RTAC não registra como alarme a atuação
  da proteção, não há como separar a abertura por falta da abertura manual.

```powershell
Copy-Item painel_config.exemplo.json painel_config.json
notepad painel_config.json
```

`ano_inicial` descarta os anos anteriores. `fora_do_painel` é uma expressão
regular sobre o `Category` do alarme: o que casar fica de fora. O exemplo tira
`BC-01`, `BC-02` e qualquer disjuntor.

O arquivo é lido a cada acesso: editou, F5, sem reiniciar.

---

## Passo 7: colocar a marca da sua distribuidora

Opcional. Duas coisas independentes:

**Logo.** Salve um arquivo `logo.png` na mesma pasta de onde você roda o
painel, ou seja, a pasta `indicadores` rodando pelo Python, e a pasta de
produção rodando pelo executável. Ele é embutido na página, então a página
continua funcionando sem buscar nada na internet. Sem esse arquivo, o painel
sobe sem logo e sem ícone de aba, e o resto funciona igual.

**Título da aba.** Adicione uma linha no seu `.env`:

```
PAINEL_TITULO=Aberturas por equipamento
```

**Cores.** Ficam no bloco `:root` dentro de `painel.html`. Troque os
tokens `--brand`, `--brand-mid`, `--brand-deep` e `--lime` pelas cores da sua
marca. Não mexa nas `--series-1`, `--series-2` e `--series-3` sem revalidar
contraste. O motivo está na seção "Por que o código é assim", no fim.

---

## Passo 8: abrir o painel para outras máquinas

Opcional, e leia o aviso antes.

> **Aviso.** O painel **não tem autenticação**. Quem alcançar a porta vê o
> inventário da subestação e o histórico completo de interrupções. Quem limita
> quem chega é a regra de firewall deste passo, e mais nada.

O código já vem com `BIND_HOST = "0.0.0.0"`, que atende em todas as placas.
Mesmo assim, é comum o painel continuar inacessível de fora. O sintoma é sempre
o mesmo: sobe normal, responde em `localhost`, e recusa conexão de outra
máquina.

Duas causas, nessa ordem de frequência:

1. Existe regra de **bloqueio** de entrada para `python.exe` no perfil ativo.
2. A placa está classificada como **Public**, que é o perfil onde essas regras
   de bloqueio costumam viver.

Descubra o seu caso antes de criar qualquer regra:

```powershell
Get-NetConnectionProfile
Get-NetIPAddress -AddressFamily IPv4
Get-NetFirewallRule -Action Block -Enabled True -Direction Inbound |
  Where-Object DisplayName -match 'python|Painel'
```

A primeira linha mostra qual placa está em qual perfil. A segunda mostra os
endereços e as sub-redes locais. A terceira lista as regras de bloqueio que
podem estar derrubando o acesso.

Com essas informações, crie a regra restrita à sub-rede da operação. Substitua
`10.0.0.0/24` pela sua sub-rede e `Private` pelo perfil que apareceu:

```powershell
New-NetFirewallRule -DisplayName "Painel Aberturas 8422" -Direction Inbound `
  -Action Allow -Protocol TCP -LocalPort 8422 `
  -RemoteAddress 10.0.0.0/24 -Profile Private
```

Não libere para qualquer origem. A regra restrita é a única coisa separando o
painel do resto da rede.

Se quiser o caminho inverso, ou seja, deixar o painel só nesta máquina, troque
no `historico_aberturas.py`:

```python
BIND_HOST = "127.0.0.1"
```

---

## Colocar em produção

Os passos anteriores rodam o painel pelo Python, a partir do código. Para
deixar rodando de verdade, o caminho é gerar um executável e montar uma pasta
de produção separada.

### 1. Gerar o executável

O `.spec` fica na **raiz do projeto**, um nível acima desta pasta. Rode de lá:

```powershell
py -m PyInstaller PainelAberturas.spec --noconfirm
```

O executável sai em `dist\PainelAberturas.exe`.

### 2. Montar a pasta de produção

Crie `C:\PainelAberturas` e deixe dentro dela o executável junto dos arquivos
da sua instalação:

```
C:\PainelAberturas\
    PainelAberturas.exe
    painel.ps1                 (instalar, parar, iniciar, atualizar)
    .env
    painel.html                (a página; copie da pasta indicadores)
    nomes_equipamento.json     (se você fez o Passo 6)
    painel_config.json         (se você fez o Passo 6.1)
    logo.png                   (se você fez o Passo 7)
    cache.json                 (criado sozinho, último dado lido do RTAC)
    painel_indicadores.log     (criado sozinho, veja o passo 3)
```

Essa pasta é autocontida. Ela não depende do código, nem do Python instalado,
nem de nada que esteja na pasta do projeto. Mover a pasta inteira para outra
máquina é o suficiente para o painel rodar lá.

**Por que na raiz do disco e não no seu Desktop.** A tarefa agendada do passo 3
roda como SYSTEM, no boot, sem ninguém logado. Uma pasta dentro do perfil de
usuário some se o perfil for recriado, vai junto se o Desktop estiver
redirecionado para o OneDrive, e é fácil de apagar sem querer numa faxina da
área de trabalho. No nível da máquina nada disso acontece.

**Por que os arquivos ficam do lado de fora do executável.** Quando congelado
pelo PyInstaller, o programa é extraído numa pasta temporária que some a cada
execução. Se os arquivos fossem lidos de dentro dele, trocar a senha ou o
cadastro exigiria recompilar tudo.

### 3. Deixar rodando sozinho

O script `painel.ps1`, nesta mesma pasta do repositório, registra o painel
como tarefa agendada. Ele sobe no boot, sem janela, sem ninguém logado, e
reinicia sozinho se cair. Copie o `painel.ps1` para a pasta de produção, junto
do executável, abra o PowerShell **como administrador** nessa pasta e rode:

```powershell
.\painel.ps1 instalar
```

O script usa a pasta onde ele está, se o executável estiver lá. Senão usa
`C:\PainelAberturas`. Para outra pasta, aponte:

```powershell
.\painel.ps1 instalar -Pasta "D:\Paineis\PainelAberturas"
```

Antes de registrar, o script confere se o executável e o `.env` estão lá, e
avisa em vez de registrar uma tarefa que só iria falhar no boot.

**Ele também restringe o acesso à pasta**, e isso é obrigatório. Qualquer pasta
criada na raiz de `C:` nasce com leitura liberada para `BUILTIN\Usuários`, ou
seja, qualquer conta local consegue abrir o `.env` e ler a senha do RTAC em
texto puro. Dentro do perfil de usuário isso não acontecia, então a permissão
tem que ser refeita à mão. O script deixa apenas SYSTEM, que é quem roda a
tarefa, e Administradores.

Se você precisa editar o `.env` sem elevação, informe a sua conta:

```powershell
.\painel.ps1 instalar -Mantenedor "DOMINIO\seu.usuario"
```

Para conferir como ficou:

```powershell
icacls C:\PainelAberturas
```

`BUILTIN\Usuários` não pode aparecer na lista.

Para controlar depois, sempre como administrador:

```powershell
.\painel.ps1 status        # estado da tarefa, porta e fim do log
.\painel.ps1 parar         # derruba o painel, fica fora do ar
.\painel.ps1 iniciar       # sobe de novo
.\painel.ps1 reiniciar     # parar e iniciar, cerca de 1 segundo fora do ar
.\painel.ps1 atualizar     # troca o exe pelo PainelAberturas.exe.novo e reinicia
.\painel.ps1 desinstalar   # para e remove a tarefa, os arquivos ficam
```

Rodando como tarefa agendada não existe janela de console, então o log é o
único lugar onde o detalhe de um erro da API aparece. Ele fica em
`painel_indicadores.log`, dentro da pasta de produção.

---

## Corrigir sem derrubar o serviço

A página, o logo e o cadastro de nomes são lidos do disco **a cada acesso**.
Corrigir qualquer um deles é editar o arquivo na pasta de produção e apertar
F5 no navegador. O painel continua no ar o tempo todo.

| O que corrigir | Arquivo | Reinicia? |
|---|---|---|
| Tela, cards, gráficos, filtros, textos, cores | `painel.html` | não |
| Nome de equipamento | `nomes_equipamento.json` | não |
| Ano inicial, equipamentos fora do painel | `painel_config.json` | não |
| Logo | `logo.png` | não |
| Endereço, usuário ou senha do RTAC | `.env` | sim |
| Pareamento, coleta, servidor | `historico_aberturas.py`, gerar o `.exe` de novo | sim |

**Antes de editar, guarde uma cópia.** Se a página sair quebrada, copiar a
cópia de volta resolve no próximo F5. Um `painel.html` quebrado nunca derruba o
servidor, o erro fica só no navegador. Um `nomes_equipamento.json` inválido
também não: o painel mostra só os códigos e o log diz o motivo.

Sem `painel.html` na pasta, vale a cópia embutida no `.exe`, que é a versão do
dia do build.

**Quando precisa reiniciar**, a interrupção é de cerca de 1 segundo. O painel
grava o último dado lido do RTAC em `cache.json` e, ao subir, mostra esse dado
na hora, sem esperar a primeira leitura completa do RTAC.

Para trocar o executável, copie o novo para a pasta de produção com o nome
`PainelAberturas.exe.novo`. Isso pode ser feito com o painel rodando, porque o
exe em uso fica travado mas o `.novo` não. Depois, na máquina do painel:

```powershell
.\painel.ps1 atualizar
```

O exe anterior fica guardado como `PainelAberturas.exe.<data>.bak`.

Depois de mexer no `painel.html` da pasta de produção, traga a mudança de volta
para o `painel.html` do repositório. Senão o próximo build embute a versão
antiga e a correção some na primeira máquina sem o arquivo de fora.

---

## Problemas comuns

| O que acontece | Causa provável | O que fazer |
|---|---|---|
| `Faltando no .env: SEL_RTAC_HOST, ...` | o `.env` não existe ou está incompleto | refaça o Passo 3 |
| Toda requisição volta `401` | conta com papel `File Transfer`, que não tem `API_Login` | refaça o Passo 1 |
| Painel abre mas mostra erro de conexão | RTAC inalcançável desta máquina | rode o `Test-NetConnection` do item 2 de "Antes de começar" |
| Hora do evento não bate com a hora real, sempre pela mesma diferença | `PAINEL_CARIMBO_RTAC` no modo errado para o seu RTAC | Passo 5.1 |
| Equipamentos aparecem só com o código | `nomes_equipamento.json` não existe ou não tem aquele código | Passo 6 |
| Página sem logo e sem ícone de aba | não existe `logo.png` na pasta | Passo 7 |
| `localhost` funciona, outra máquina recusa | firewall ou perfil da placa | Passo 8 |
| `.exe` fecha sozinho reclamando do `.env` | os arquivos não foram copiados para junto do executável | veja "Colocar em produção" |
| Tarefa agendada registrada mas o painel não responde | erro na subida, e sem console não aparece em lugar nenhum | leia o `painel_indicadores.log` na pasta de produção |
| `Unable to find acceptable character detection dependency` | build do PyInstaller sem o `charset_normalizer` compilado | o `.spec` já resolve isso, use ele e não o modo `--onefile` na mão |

---

## Rodar as checagens

```powershell
py test_pareamento.py
```

São 8 checagens da lógica de pareamento entre abertura e fechamento. Todas
precisam passar. Rode depois de qualquer alteração nessa parte do código.

---

## Licença

MIT. Veja o arquivo [LICENSE](LICENSE).

Você pode usar, copiar, modificar e distribuir, inclusive comercialmente. A
única exigência é manter o aviso de copyright e o texto da licença junto com o
que você distribuir.

Modificar é esperado, não tolerado. O painel foi feito para ser adaptado por
instalação: cadastro de equipamentos, cores da marca, endereço de bind e regra
de firewall são todos pontos de ajuste documentados aqui.

As dependências não impõem nada além disso. `requests` é Apache-2.0, `urllib3`
são MIT, `python-dotenv` é BSD-3-Clause. O PyInstaller é
GPLv2 ou posterior, mas com exceção explícita para o bootloader, que é o que
permite distribuir o executável congelado sob a licença que você quiser.

---

## Por que o código é assim

Esta seção não tem passo a passo. Ela registra decisões que não são óbvias
lendo o código, para que ninguém as desfaça sem saber o que estava resolvendo.

**Pareamento de abertura e fechamento.** Uma abertura é o evento `Alarmed`
casado com o `Normalized` seguinte da mesma tag. `Acknowledged` não entra:
reconhecer um alarme gera um registro novo com a mesma `Message`, e usar a
`Message` contaria o reconhecimento como uma abertura nova. `Alarmed` repetido
enquanto o ponto já está aberto é ignorado, porque fisicamente o religador
precisa fechar para abrir de novo, então são o mesmo evento gravado duas vezes.
Sem esse tratamento, religador fechado aparecia como pendente de fechamento.

**Nome do alimentador não sai do `Category`.** O complemento do `Category` não
vira nome. `BC-02 CHAVE VÁCUO` viraria "BC-02 VÁCUO", como se existisse um
alimentador chamado Vácuo. Por isso o cadastro é um arquivo separado.

**Cores das séries de dados.** A cor `--lime` fica fora das séries de propósito,
e a regra vale para qualquer cor de marca que entre no lugar dela: contra o
verde da marca ela não alcança o piso de separação para visão normal, e contra
o laranja quebra no daltonismo deutan. Ela é cor de marca, para cabeçalho,
detalhe e status. As séries 1 a 3 passam o validador de daltonismo nos dois
modos.

**Nome do equipamento vai por `data-eq`, não por `onclick`.** Dentro de um
atributo `onclick` o nome vai escapado para HTML, e um equipamento com apóstrofo
ou `&` chegava ao handler como `O&#39;HIGGINS`. Nunca casava com a chave crua, a
linha não expandia, e não aparecia erro nenhum no console.

**Erro da API não vai para o cliente.** O `/data.json` manda só um booleano
dizendo que falhou. O `str(exc)` do `requests` carrega a URL completa, o que
entregaria o endereço do RTAC e a estrutura da API para qualquer visitante. O
detalhe fica no log do servidor, que é onde quem opera vai procurar.

**O `.env` é apontado explicitamente.** O `load_dotenv()` sem argumento resolve
o arquivo a partir do diretório atual, subindo. Rodando de outra pasta, ou como
serviço, onde o diretório atual é o `system32`, ele não acha nada, e o erro que
aparece é "Faltando no .env", que parece credencial errada e não caminho errado.

**O mock tem cadastro próprio.** Ele não herda o `nomes_equipamento.json` do
painel. Numa máquina sem esse arquivo, nenhum equipamento teria apelido e o caso
de renderização com nome sumiria do teste.

**O mock passa pela lógica real.** Ele gera 7 anos de histórico sintético com
semente fixa e manda pelo `_pair_open_close` de verdade, e não por um atalho que
devolve pares prontos. O pareamento é a parte com mais chance de errar, então
tem que estar no caminho do teste. Casos plantados de propósito: ano vazio no
meio da série, mês vazio, dia muito acima do topo da rampa de calor, duração de
vários dias, 29 de fevereiro, evento no primeiro e no último dia do mês,
pendência real de fechamento, `Alarmed` duplicado, equipamento sem cadastro,
equipamento sem palavra de classe no `Category`, e nome com apóstrofo e `&`.
