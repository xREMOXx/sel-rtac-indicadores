"""
Indicador de aberturas, com drill-down: ano -> mes -> equipamentos que
atuaram naquele mes (hora da abertura + duracao ate o fechamento seguinte).

So GET, sem sessao. Enumera os equipamentos (religador/disjuntor/chave) via
/api/v1/alarms com filtro de Category, depois busca o historico COMPLETO
(ABERTO e FECHADO, sem filtro) de cada um via
/api/v1/alarms/{TagName}/history -- precisa dos dois estados pra parear
cada abertura com o fechamento que veio depois e calcular a duracao.

Uso:
    python historico_aberturas.py
    abra http://localhost:8422 no navegador
"""

import base64
import html
import json
import logging
import re
import os
import pathlib
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import dotenv

import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("historico_aberturas")

# Onde procurar logo.png e nomes_equipamento.json. Congelado pelo PyInstaller,
# __file__ aponta pra pasta temporaria de extracao, que some a cada execucao --
# os arquivos de cada instalacao ficam ao lado do .exe, nao dentro dele.
_BASE = (pathlib.Path(sys.executable).parent if getattr(sys, "frozen", False)
         else pathlib.Path(__file__).resolve().parent)

# O load_dotenv() sem argumento do scraper resolve o .env a partir do
# diretorio ATUAL, subindo. Roda a partir de outra pasta (ou como servico, onde
# o diretorio atual e o system32) e ele nao acha nada: o load_config sai com
# "Faltando no .env" e parece credencial errada, nao caminho errado. Apontar o
# arquivo explicitamente tira a dependencia de onde o processo foi iniciado.
# Aqui ao lado tem prioridade sobre a raiz, que e o .env compartilhado com os
# outros scripts do projeto.
_ENV_CANDIDATOS = (_BASE / ".env", _BASE.parent / ".env")
for _env in _ENV_CANDIDATOS:
    if _env.is_file():
        dotenv.load_dotenv(_env)
        break

# ---------------------------------------------------------------------------
# Config e acesso a API. Autocontido de proposito: este painel nao importa nada
# de fora da pasta, entao quem clonar o repositorio consegue rodar sem precisar
# de outro projeto ao lado.
# ---------------------------------------------------------------------------

def load_config() -> dict:
    faltando = [k for k in ("SEL_RTAC_HOST", "SEL_RTAC_USER", "SEL_RTAC_PASSWORD")
                if not os.environ.get(k)]
    if faltando:
        log.error("Faltando no .env: %s", ", ".join(faltando))
        log.error("Procurei .env em: %s",
                  " | ".join(str(c) for c in _ENV_CANDIDATOS))
        sys.exit(1)
    scheme = os.environ.get("SEL_RTAC_SCHEME", "https")
    return {
        "base_url": f"{scheme}://{os.environ['SEL_RTAC_HOST']}",
        "verify_tls": os.environ.get("SEL_RTAC_VERIFY_TLS", "false").lower() == "true",
        "user": os.environ["SEL_RTAC_USER"],
        "password": os.environ["SEL_RTAC_PASSWORD"],
    }


def api_get(cfg: dict, path: str, params: dict | None = None) -> requests.Response:
    """GET autenticado na API do RTAC. O painel nunca faz outro verbo."""
    r = requests.get(
        cfg["base_url"] + path,
        params=params,
        auth=(cfg["user"], cfg["password"]),
        verify=cfg["verify_tls"],
        timeout=20,
    )
    r.raise_for_status()
    return r


PORT = 8422
POLL_SECONDS = 60  # dado historico nao muda rapido, sem motivo pra bater toda hora

# "0.0.0.0" publica em todas as interfaces -- decisao da operacao, para o painel
# ser aberto das outras maquinas. Nao ha autenticacao nenhuma nesse servidor:
# quem alcanca a porta ve o inventario da subestacao e o historico completo de
# interrupcoes. Quem limita o alcance e a regra de firewall, restrita a sub-rede
# da operacao -- sem ela, ou o Windows bloqueia tudo, ou libera pra rede inteira.
#
# Nao vale bindar o IP fixo da placa: quebra o acesso por localhost e morre no
# dia que o DHCP trocar o endereco.
#
# Voltar pra "127.0.0.1" restringe o painel a esta maquina.
BIND_HOST = "0.0.0.0"


def _lan_ip() -> str:
    """IP da interface que sai pra rede. Nao abre conexao de verdade (UDP nao
    faz handshake); so faz o SO escolher a rota e revelar o IP de origem --
    socket.gethostbyname(hostname) devolve 127.0.0.1 em varias maquinas."""
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()

EQUIPMENT_FILTER = "Category=='*RELIGADOR*',Category=='*DISJUNTOR*',Category=='*CHAVE*'"

# Apelido operacional de cada equipamento. O Category do alarme e o Comment do
# dicionario de tags so repetem o codigo ("RL-01 RELIGADOR"); o nome do
# alimentador so existe no projeto de HMI, nos DiagramTitle do formato
# "RL-01 (0000) - NOME DO ALIMENTADOR". Extraido de
# GET /api/v1/hmi/projects/<SEU_PROJETO_HMI> (JSON com o XML do HMI em LZMA
# alone dentro do campo Contents, base64); GET /api/v1/hmi/projects lista os
# nomes de projeto disponiveis no seu RTAC.
#
# O cadastro e de cada instalacao, entao vive fora do codigo e nao e
# versionado: copie nomes_equipamento.exemplo.json pra nomes_equipamento.json e
# preencha. Chave = codigo como aparece no inicio do Category.
#
# Sem o arquivo, ou para um equipamento que nao esteja nele, o painel mostra so
# o codigo -- e o que ja acontece com os que nao tem nome no HMI (chaves de
# interligacao, bancos de capacitor e os disjuntores da subestacao), sem
# quebrar nada.
#
# Lido a cada /data.json (hot reload): editar o arquivo vale no proximo F5.
# JSON invalido (arquivo salvo pela metade, virgula sobrando) nao derruba nada:
# o painel mostra so os codigos e o log diz o motivo.
#
# painel_config.json segue a mesma regra: recorte proprio de cada instalacao
# (ano inicial, equipamentos fora do painel), lido a cada acesso. Sem ele o
# painel mostra tudo. Veja painel_config.exemplo.json.
def _carrega_json(nome: str) -> dict:
    try:
        return json.loads((_BASE / nome).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (ValueError, OSError) as exc:
        log.warning("%s ignorado: %s", nome, exc)
        return {}


state = {"anos": {}, "tags": {}, "fetched_at": None, "error": None}
state_lock = threading.Lock()

# Ultimo resultado do polling, gravado em disco. Ao subir, o painel le daqui e
# ja mostra os dados enquanto o primeiro poll do RTAC (uns 20s) nao termina --
# trocar o .exe vira uma interrupcao de ~1s em vez de painel vazio.
_CACHE = _BASE / "cache.json"


def _salva_cache(snapshot: dict) -> None:
    tmp = _CACHE.with_suffix(".tmp")
    tmp.write_text(json.dumps(snapshot), encoding="utf-8")
    os.replace(tmp, _CACHE)  # atomico: quem le nunca pega arquivo pela metade


def _carrega_cache() -> None:
    try:
        snap = json.loads(_CACHE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except (ValueError, OSError) as exc:
        log.warning("cache.json ignorado: %s", exc)
        return
    with state_lock:
        state.update(anos=snap["anos"], tags=snap["tags"], fetched_at=snap["fetched_at"])
    log.info("cache carregado (dados de %s)",
             time.strftime("%d/%m %H:%M", time.localtime(snap["fetched_at"] / 1000)))


def _paged_get(cfg, path, extra_filter=None):
    items = []
    offset = 0
    while True:
        params = {"offset": offset, "limit": 200}
        if extra_filter:
            params["filter"] = extra_filter
        r = api_get(cfg, path, params=params)
        page = r.json()
        items.extend(page)
        total = int(r.headers.get("Pagination-Total", len(items)))
        offset += len(page)
        if not page or offset >= total:
            break
    return items


_OFFSET_FALSO = re.compile(r"(?:Z|[+-]\d\d:?\d\d)$")

# Como interpretar o carimbo de tempo que a API do RTAC devolve.
#
#   local (padrao) -- o RTAC carimba a hora do relogio DELE, mas rotula o campo
#                     como "+00:00", ou seja, declara UTC sem ser. O rotulo e
#                     descartado e o carimbo vale como hora local.
#   utc            -- o RTAC carimba UTC de verdade. O rotulo e mantido e o
#                     navegador converte pro fuso de quem esta olhando.
#
# O padrao e "local" porque e o comportamento observado em campo, e porque
# errar pra esse lado e visivel na hora: o horario bate com o relogio da
# operacao. Com "utc" num RTAC que nao carimba UTC, todo evento aparece
# deslocado pelo offset do fuso e ninguem percebe de imediato.
#
# Como descobrir qual e o seu, sem chutar: pegue no historico de alarme os
# eventos "Acknowledged", que sao acao humana, e olhe a distribuicao por hora
# do carimbo cru. Se a concentracao cair no horario de expediente, o carimbo e
# local. Se cair deslocada pelo seu offset, e UTC de verdade.
CARIMBO_RTAC = os.getenv("PAINEL_CARIMBO_RTAC", "local").strip().lower()
if CARIMBO_RTAC not in ("local", "utc"):
    log.warning("PAINEL_CARIMBO_RTAC=%r nao e 'local' nem 'utc'; usando 'local'",
                CARIMBO_RTAC)
    CARIMBO_RTAC = "local"


def _hora_local(ts):
    """Normaliza o carimbo do RTAC conforme PAINEL_CARIMBO_RTAC.

    Com "local", tira o fuso declarado. Ele e falso: o RTAC escreve a hora do
    proprio relogio e rotula "+00:00". Quem confia no rotulo e converte pro
    fuso do navegador subtrai o offset inteiro -- num RTAC em UTC-3, um evento
    das 20:59 aparece na tela como 17:59.

    Duas evidencias que separam um caso do outro, colhidas do proprio dado:

      * uma abertura pareada com a ordem de falta de energia que a operacao
        abriu por causa dela, e com o "Acknowledged" do operador. Os tres
        relogios batem no carimbo cru quando o carimbo e local;
      * a distribuicao horaria dos "Acknowledged" da frota. Reconhecer alarme e
        acao humana e segue expediente: se o pico cai de manha no carimbo cru,
        o carimbo e local.

    Tirar o rotulo deixa o painel coerente consigo mesmo: o agrupamento por
    ano/mes/dia ja fatia a string crua, entao ja tratava o carimbo como local.
    Sem isso, um evento de 01:30 era contado no dia certo pelo calendario e
    exibido as 22:30 do dia anterior no detalhamento.

    A duracao nao muda em nenhum dos dois modos, porque e diferenca entre dois
    carimbos deslocados igualmente.

    O certo mesmo e acertar o relogio do RTAC pra carimbar UTC de verdade, ou
    declarar o offset correto, e entao usar "utc" aqui.
    """
    if not ts or CARIMBO_RTAC == "utc":
        return ts
    return _OFFSET_FALSO.sub("", ts)


def _pair_open_close(historico: list) -> list:
    """Ordena por timestamp e pareia cada transicao real de abertura com o
    fechamento seguinte do mesmo tag.

    O historico de alarme tem uma entrada por MUDANCA DE ESTADO DO REGISTRO,
    nao so por transicao fisica do ponto -- reconhecer (acknowledge) um
    alarme gera uma entrada nova com o mesmo Message ("ABERTO" continua
    "ABERTO" depois de reconhecido) e o mesmo EventId, so troca EventType
    pra "Acknowledged". Usar Message pra detectar abertura conta esse
    reconhecimento como uma abertura nova. EventType e o campo certo:
    "Alarmed" = o ponto realmente saiu do estado normal agora;
    "Normalized" = realmente voltou. Acknowledged/Unacknowledged/Comment sao
    so anotacoes sobre o MESMO evento e ficam de fora do pareamento.

    "Alarmed" repetido enquanto o ponto ja esta aberto e IGNORADO, nao abre um
    par novo. Fisicamente o religador precisa fechar pra poder abrir de novo,
    entao dois "Alarmed" seguidos sem "Normalized" no meio sao o mesmo evento
    registrado duas vezes, nao duas atuacoes. Caso visto em campo: um
    religador gravou Alarmed 01:58:18, Alarmed 01:58:20, Normalized 01:58:22,
    Normalized 01:58:23 -- um ciclo de religamento de 4s. Fechar o primeiro "Alarmed" como
    orfao inventava uma abertura a mais E uma pendencia de fechamento num
    religador que estava fechado. "Normalized" repetido ja era ignorado pelo
    mesmo motivo (o historico tem 124 Normalized pra 8 Alarmed nesse tag).

    So a ultima abertura sem nenhum "Normalized" depois dela fica com
    fechamento None -- essa sim e um ponto realmente aberto agora."""
    events = sorted(historico, key=lambda e: e["Timestamp"])
    pairs = []
    open_ts = None
    for ev in events:
        event_type = ev.get("EventType")
        if event_type == "Alarmed":
            if open_ts is None:
                open_ts = ev["Timestamp"]
        elif event_type == "Normalized" and open_ts is not None:
            pairs.append({"abertura": open_ts, "fechamento": ev["Timestamp"]})
            open_ts = None
    if open_ts is not None:
        pairs.append({"abertura": open_ts, "fechamento": None})
    return pairs


def poll_loop(cfg: dict) -> None:
    while True:
        try:
            equipment = _paged_get(cfg, "/api/v1/alarms", EQUIPMENT_FILTER)
            anos = {}
            tags = {}
            total_aberturas = 0
            for eq in equipment:
                tag = eq["TagName"]
                label = eq["Category"]
                tags[label] = tag
                historico = _paged_get(cfg, f"/api/v1/alarms/{tag}/history")
                for pair in _pair_open_close(historico):
                    total_aberturas += 1
                    ano = pair["abertura"][:4]
                    mes = pair["abertura"][:7]
                    duracao_seg = None
                    if pair["fechamento"]:
                        t0 = time.strptime(pair["abertura"][:19], "%Y-%m-%dT%H:%M:%S")
                        t1 = time.strptime(pair["fechamento"][:19], "%Y-%m-%dT%H:%M:%S")
                        duracao_seg = int(time.mktime(t1) - time.mktime(t0))
                    ano_node = anos.setdefault(ano, {"meses": {}})
                    mes_node = ano_node["meses"].setdefault(mes, {"equipamentos": {}})
                    eq_list = mes_node["equipamentos"].setdefault(label, [])
                    eq_list.append({
                        "abertura": _hora_local(pair["abertura"]),
                        "fechamento": _hora_local(pair["fechamento"]),
                        "duracao_seg": duracao_seg,
                    })
            agora = time.time() * 1000
            with state_lock:
                state["anos"] = anos
                state["tags"] = tags
                state["fetched_at"] = agora
                state["error"] = None
            try:
                _salva_cache({"anos": anos, "tags": tags, "fetched_at": agora})
            except OSError as exc:
                log.warning("nao gravou cache.json: %s", exc)
            log.info("%d equipamentos, %d aberturas no total", len(equipment), total_aberturas)
        except Exception as exc:
            with state_lock:
                state["error"] = str(exc)
            log.error("falha no polling: %s", exc)
        time.sleep(POLL_SECONDS)


# Titulo da aba e alt do logo. Cada instalacao poe o seu.
TITULO = os.getenv("PAINEL_TITULO", "Aberturas por equipamento")

# HOT RELOAD. painel.html, logo.png e nomes_equipamento.json sao lidos do disco
# a CADA requisicao: corrigir tela, logo ou cadastro e editar o arquivo ao lado
# do .exe e dar F5, sem derrubar o servico. Sao arquivos pequenos, o custo de
# ler a cada acesso e desprezivel.
#
# painel.html ao lado do .exe tem prioridade; sem ele vale a copia embutida no
# .exe (sys._MEIPASS), que e a versao do dia do build.
_BUNDLE = pathlib.Path(getattr(sys, "_MEIPASS", pathlib.Path(__file__).resolve().parent))


def _ler_pagina() -> str:
    for p in (_BASE / "painel.html", _BUNDLE / "painel.html"):
        if p.is_file():
            return p.read_text(encoding="utf-8")
    return "<h1>painel.html nao encontrado</h1>"


def montar_pagina() -> str:
    """Pagina com logo e titulo aplicados. Logo opcional, embutido como data
    URI (nada e buscado na internet a partir da rede do RTAC). Sem logo.png o
    <img>, o favicon e a barrinha que separa o logo do titulo somem juntos --
    barra solta, sem nada antes, fica pior que nada."""
    logo = _BASE / "logo.png"
    b64 = base64.b64encode(logo.read_bytes()).decode() if logo.is_file() else ""
    titulo = html.escape(TITULO, quote=True)
    logo_img = (f'<img class="logo" src="data:image/png;base64,{b64}" alt="{titulo}">'
                '\n        <div class="rule"></div>' if b64 else "")
    favicon = f'<link rel="icon" href="data:image/png;base64,{b64}">' if b64 else ""
    return (_ler_pagina().replace("__LOGO_IMG__", logo_img)
                         .replace("__FAVICON__", favicon)
                         .replace("__TITULO__", titulo)
                         .replace("__POLL_MS__", str(POLL_SECONDS * 1000)))


class Handler(BaseHTTPRequestHandler):
    # O padrao do BaseHTTPRequestHandler anuncia "BaseHTTP/0.6 Python/3.14.3",
    # que entrega a versao exata do interpretador pra quem so pediu a pagina.
    server_version = "painel-aberturas"
    sys_version = ""

    def log_message(self, format, *args):
        pass

    def _cabecalhos_de_seguranca(self):
        """CSP fecha o unico caminho teorico de XSS que sobraria: mesmo que um
        Category vindo do RTAC escapasse do esc(), nada pode ser buscado nem
        enviado pra fora. 'unsafe-inline' e obrigatorio porque a pagina e um
        arquivo so, com <style>, <script> e onclick embutidos; data: cobre o
        logo embutido; connect-src 'self' limita o fetch ao /data.json local."""
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; img-src data:; "
                         "connect-src 'self'; base-uri 'none'; form-action 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")

    def do_GET(self):
        if self.path == "/data.json":
            with state_lock:
                payload = json.dumps({
                    "anos": state["anos"],
                    "tags": state["tags"],
                    "nomes": _carrega_json("nomes_equipamento.json"),
                    "config": _carrega_json("painel_config.json"),
                    # So o SINAL de falha vai pro cliente, nunca o texto da
                    # excecao: str(exc) de um erro do requests carrega a URL
                    # inteira ("...for url: https://<ip do RTAC>/api/v1/..."),
                    # o que entregaria o endereco e a estrutura da API do RTAC
                    # a qualquer visitante. O detalhe fica no log local, que e
                    # onde quem opera o painel vai procurar.
                    "error": state["error"] is not None,
                    "fetched_at": state["fetched_at"],
                }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self._cabecalhos_de_seguranca()
            self.end_headers()
            self.wfile.write(payload)
        else:
            payload = montar_pagina().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self._cabecalhos_de_seguranca()
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)


def main() -> None:
    cfg = load_config()
    if not cfg["verify_tls"]:
        import urllib3
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    _carrega_cache()
    threading.Thread(target=poll_loop, args=(cfg,), daemon=True).start()

    server = ThreadingHTTPServer((BIND_HOST, PORT), Handler)
    log.info("servindo em http://localhost:%d (Ctrl+C pra parar)", PORT)
    if BIND_HOST == "0.0.0.0":
        log.info("acessivel na rede em http://%s:%d", _lan_ip(), PORT)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
