import re
import asyncio
import random
import socket
import time
import html as html_lib
import aiohttp
from typing import List, Dict, Any, Optional, AsyncGenerator

PADRAO_PLACA = re.compile(r'^[A-Z]{3}[0-9][A-Z0-9][0-9]{2}$')

def extrair_placas(texto: str) -> Dict[str, List[str]]:
    """
    Extrai e valida placas a partir de texto (quebras de linha, espaços, vírgulas).
    Retorna {'validas': [...], 'invalidas': [...]}
    """
    if not texto:
        return {"validas": [], "invalidas": []}

    itens = []
    for linha in texto.split('\n'):
        linha = linha.strip()
        if not linha:
            continue
        alfa_linha = re.sub(r'[^a-zA-Z0-9]', '', linha)
        if len(alfa_linha) == 7:
            itens.append(linha)
        else:
            partes = [p.strip() for p in re.split(r'[,;\s]+', linha) if p.strip()]
            if partes:
                itens.extend(partes)
            else:
                itens.append(linha)

    validas = []
    invalidas = []

    for item in itens:
        placa_limpa = re.sub(r'[^a-zA-Z0-9]', '', item).upper()
        if PADRAO_PLACA.match(placa_limpa):
            if placa_limpa not in validas:
                validas.append(placa_limpa)
        else:
            if item not in invalidas:
                invalidas.append(item)

    return {"validas": validas, "invalidas": invalidas}


class AcheCarService:
    BASE_URL = "https://www.keplaca.com/placa"
    ACHECAR_FALLBACK_URL = "https://www.achecar.com.br/api/free-lookup"
    # User-Agents realistas (mantemos o mesmo UA dentro de uma sessão/lote para simular navegação real)
    USER_AGENTS = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0"
    ]

    # Cache em memória para evitar requisições repetidas ao site externo (TTL: 24h)
    _cache_placas: Dict[str, Dict[str, Any]] = {}
    _CACHE_TTL_SEGUNDOS = 86400
    _CACHE_MAX_ITENS = 500
    # Fila global (1 requisição por vez) e controle de intervalo mínimo entre usuários simultâneos
    _consulta_lock = asyncio.Semaphore(1)
    _ultima_requisicao_ts: float = 0.0
    _INTERVALO_FILA_MIN: float = 13.0
    _INTERVALO_FILA_MAX: float = 22.0

    @classmethod
    def _criar_sessao(cls) -> aiohttp.ClientSession:
        """Cria ClientSession IPv4 com suporte a cookies de sessão."""
        connector = aiohttp.TCPConnector(
            family=socket.AF_INET,
            enable_cleanup_closed=True
        )
        return aiohttp.ClientSession(connector=connector)

    @classmethod
    def _obter_cache(cls, placa: str) -> Optional[Dict[str, Any]]:
        item = cls._cache_placas.get(placa)
        if not item:
            return None
        if (time.time() - item["ts"]) > cls._CACHE_TTL_SEGUNDOS:
            cls._cache_placas.pop(placa, None)
            return None
        dados = dict(item["dados"])
        dados["cache"] = True
        return dados

    @classmethod
    def _salvar_cache(cls, placa: str, dados: Dict[str, Any]) -> None:
        if len(cls._cache_placas) >= cls._CACHE_MAX_ITENS:
            # Remove o item mais antigo
            mais_antigo = min(cls._cache_placas.items(), key=lambda kv: kv[1]["ts"])[0]
            cls._cache_placas.pop(mais_antigo, None)
        cls._cache_placas[placa] = {"ts": time.time(), "dados": dict(dados)}

    @classmethod
    def _extrair_dados_keplaca(cls, raw_html: str, placa: str, tentativa: int) -> Optional[Dict[str, Any]]:
        """Extrai os dados da tabela HTML do KePlaca."""
        if not raw_html:
            return None

        campos: Dict[str, str] = {}
        rows = re.findall(r'<tr[^>]*>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>\s*</tr>', raw_html, re.S | re.I)
        for k_raw, v_raw in rows:
            k_clean = html_lib.unescape(re.sub(r'<[^>]+>', '', k_raw)).strip().rstrip(':').lower()
            v_clean = html_lib.unescape(re.sub(r'<[^>]+>', '', v_raw)).strip()
            if k_clean and v_clean and k_clean not in campos:
                campos[k_clean] = v_clean

        marca = campos.get("marca")
        modelo = campos.get("modelo")
        if not marca and not modelo:
            return None

        ano_fab = campos.get("ano", "N/A")
        ano_mod = campos.get("ano modelo") or ano_fab
        tipo_veiculo = campos.get("segmento") or campos.get("especie veiculo") or "N/A"

        return {
            "placa": placa,
            "sucesso": True,
            "status_code": 200,
            "tentativas": tentativa,
            "origem": "keplaca",
            "marca": marca or "Desconhecida",
            "modelo": modelo or "",
            "ano_fabricacao": ano_fab,
            "ano_modelo": ano_mod,
            "cor": campos.get("cor", "N/A"),
            "tipo_veiculo": tipo_veiculo,
            "combustivel": campos.get("combustível") or campos.get("combustivel") or "N/A",
            "municipio": campos.get("município") or campos.get("municipio") or "N/A",
            "uf": campos.get("uf", "N/A"),
            "dados_completos": campos
        }

    @classmethod
    async def _consultar_via_proxy(
        cls,
        placa_limpa: str,
        session: aiohttp.ClientSession,
        proxy_url: str,
        proxy_secret: str
    ) -> Dict[str, Any]:
        """Encaminha a consulta de placa para o proxy local rodando no PC da empresa."""
        url = f"{proxy_url.rstrip('/')}/placa/{placa_limpa}"
        headers = {
            "Accept": "application/json",
            "ngrok-skip-browser-warning": "true"
        }
        if proxy_secret:
            headers["x-proxy-key"] = proxy_secret

        try:
            async with session.get(
                url,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=45, connect=5, sock_read=40)
            ) as resp:
                if resp.status == 200:
                    dados = await resp.json()
                    if dados.get("sucesso"):
                        cls._salvar_cache(placa_limpa, dados)
                    return dados
                elif resp.status in (401, 403):
                    return {
                        "placa": placa_limpa,
                        "sucesso": False,
                        "status_code": resp.status,
                        "tentativas": 1,
                        "erro": "Chave de acesso do proxy local inválida (PLACA_PROXY_SECRET)."
                    }
                elif resp.status in (502, 503, 530):
                    return {
                        "placa": placa_limpa,
                        "sucesso": False,
                        "status_code": 503,
                        "tentativas": 1,
                        "erro": "Proxy local de placas offline no momento. Verifique se o PC servidor está ligado."
                    }
                else:
                    return {
                        "placa": placa_limpa,
                        "sucesso": False,
                        "status_code": resp.status,
                        "tentativas": 1,
                        "erro": f"Erro no proxy local (HTTP {resp.status})."
                    }
        except (asyncio.TimeoutError, aiohttp.ServerTimeoutError):
            return {
                "placa": placa_limpa,
                "sucesso": False,
                "status_code": 408,
                "tentativas": 1,
                "erro": "Tempo esgotado ao conectar no proxy local de placas (PC offline ou túnel fechado)."
            }
        except Exception as e:
            return {
                "placa": placa_limpa,
                "sucesso": False,
                "status_code": 503,
                "tentativas": 1,
                "erro": f"Proxy local de placas inacessível: {str(e)}"
            }

    @classmethod
    async def consultar_placa_stream(
        cls,
        placa: str,
        session: aiohttp.ClientSession,
        max_tentativas: int = 2,
        user_agent: Optional[str] = None,
        usar_proxy: bool = True
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Consulta os dados do veículo na base pública KePlaca para uma placa,
        com cache, cadência humana e retentativa automática em caso de timeout.
        """
        placa_limpa = re.sub(r'[^a-zA-Z0-9]', '', placa).upper()
        if not PADRAO_PLACA.match(placa_limpa):
            yield {
                "tipo": "resultado",
                "resultado": {
                    "placa": placa_limpa,
                    "sucesso": False,
                    "status_code": 400,
                    "tentativas": 1,
                    "erro": "Formato de placa inválido. Use ABC1D23 ou ABC1234."
                }
            }
            return

        # 1. Verifica cache em memória antes de fazer qualquer requisição externa
        em_cache = cls._obter_cache(placa_limpa)
        if em_cache:
            yield {"tipo": "resultado", "resultado": em_cache}
            return

        # 2. Se houver proxy local configurado (ex: na Vercel apontando para o PC via Cloudflare Tunnel), usa o proxy
        if usar_proxy:
            from app.config import PLACA_PROXY_URL, PLACA_PROXY_SECRET
            if PLACA_PROXY_URL:
                res_proxy = await cls._consultar_via_proxy(placa_limpa, session, PLACA_PROXY_URL, PLACA_PROXY_SECRET)
                yield {"tipo": "resultado", "resultado": res_proxy}
                return

        ua = user_agent or random.choice(cls.USER_AGENTS)
        tentativa = 0
        ultimo_resultado = None

        while tentativa < max_tentativas:
            tentativa += 1
            headers = {
                "User-Agent": ua,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
                "Referer": "https://www.keplaca.com/",
                "Upgrade-Insecure-Requests": "1",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "same-origin"
            }
            params = {"placa-fipe": placa_limpa}

            precisa_retentar = False
            motivo_retentativa = ""
            espera_retry = 1.0

            try:
                async with cls._consulta_lock:
                    # Respeita o intervalo global entre qualquer consulta externa (inclusive de usuários simultâneos)
                    if cls._ultima_requisicao_ts > 0:
                        decorrido = time.monotonic() - cls._ultima_requisicao_ts
                        intervalo_alvo = random.uniform(cls._INTERVALO_FILA_MIN, cls._INTERVALO_FILA_MAX)
                        if decorrido < intervalo_alvo:
                            await asyncio.sleep(intervalo_alvo - decorrido)

                    try:
                        req_ctx = session.get(
                            cls.BASE_URL,
                            params=params,
                            headers=headers,
                            timeout=aiohttp.ClientTimeout(total=10, connect=4, sock_read=8)
                        )
                        async with req_ctx as response:
                            status = response.status
                            if status == 200:
                                raw_html = await response.text()
                                dados = cls._extrair_dados_keplaca(raw_html, placa_limpa, tentativa)
                                if dados:
                                    cls._salvar_cache(placa_limpa, dados)
                                    yield {"tipo": "resultado", "resultado": dados}
                                    return
                                ultimo_resultado = {
                                    "placa": placa_limpa,
                                    "sucesso": False,
                                    "status_code": 404,
                                    "tentativas": tentativa,
                                    "erro": "Placa não encontrada na base pública."
                                }
                                yield {"tipo": "resultado", "resultado": ultimo_resultado}
                                return
                            elif status == 403:
                                ultimo_resultado = {
                                    "placa": placa_limpa,
                                    "sucesso": False,
                                    "status_code": 403,
                                    "tentativas": tentativa,
                                    "erro": "Acesso temporariamente bloqueado pela base pública (HTTP 403). Aguarde alguns minutos."
                                }
                                yield {"tipo": "resultado", "resultado": ultimo_resultado}
                                return
                            elif status == 429:
                                retry_after = response.headers.get("Retry-After")
                                try:
                                    espera_429 = max(20, min(60, int(float(retry_after)))) if retry_after else 35
                                except (ValueError, TypeError):
                                    espera_429 = 35
                                ultimo_resultado = {
                                    "placa": placa_limpa,
                                    "sucesso": False,
                                    "status_code": 429,
                                    "retry_after": espera_429,
                                    "tentativas": tentativa,
                                    "erro": f"Limite de velocidade (HTTP 429). Aguardando {espera_429}s para retomar."
                                }
                                yield {"tipo": "resultado", "resultado": ultimo_resultado}
                                return
                            elif status == 404:
                                ultimo_resultado = {
                                    "placa": placa_limpa,
                                    "sucesso": False,
                                    "status_code": 404,
                                    "tentativas": tentativa,
                                    "erro": "Placa não encontrada na base pública."
                                }
                                yield {"tipo": "resultado", "resultado": ultimo_resultado}
                                return
                            elif status in (500, 502, 503, 504):
                                precisa_retentar = True
                                motivo_retentativa = f"Servidor público instável (HTTP {status})"
                                ultimo_resultado = {
                                    "placa": placa_limpa,
                                    "sucesso": False,
                                    "status_code": status,
                                    "tentativas": tentativa,
                                    "erro": f"Erro na base pública (Código de resposta: {status})."
                                }
                            else:
                                ultimo_resultado = {
                                    "placa": placa_limpa,
                                    "sucesso": False,
                                    "status_code": status,
                                    "tentativas": tentativa,
                                    "erro": f"Erro na base pública (Código de resposta: {status})."
                                }
                                yield {"tipo": "resultado", "resultado": ultimo_resultado}
                                return
                    finally:
                        cls._ultima_requisicao_ts = time.monotonic()

            except (asyncio.TimeoutError, aiohttp.ServerTimeoutError) as e:
                precisa_retentar = True
                motivo_retentativa = "Tempo de espera esgotado (Timeout)"
                ultimo_resultado = {
                    "placa": placa_limpa,
                    "sucesso": False,
                    "status_code": 408,
                    "tentativas": tentativa,
                    "erro": f"Tempo de espera esgotado (Timeout) após {tentativa} tentativa(s)."
                }
            except (aiohttp.ClientError, ConnectionError) as e:
                precisa_retentar = True
                motivo_retentativa = f"Falha de conexão ({str(e)})"
                ultimo_resultado = {
                    "placa": placa_limpa,
                    "sucesso": False,
                    "status_code": 500,
                    "tentativas": tentativa,
                    "erro": f"Falha de conexão: {str(e)}"
                }
            except Exception as e:
                precisa_retentar = True
                motivo_retentativa = f"Erro inesperado ({str(e)})"
                ultimo_resultado = {
                    "placa": placa_limpa,
                    "sucesso": False,
                    "status_code": 500,
                    "tentativas": tentativa,
                    "erro": f"Falha: {str(e)}"
                }

            if precisa_retentar:
                if tentativa < max_tentativas:
                    # Notifica evento de retry em tempo real
                    yield {
                        "tipo": "tentativa",
                        "placa": placa_limpa,
                        "tentativa": tentativa + 1,
                        "max_tentativas": max_tentativas,
                        "mensagem": f"{motivo_retentativa} na placa {placa_limpa}. Tentando novamente ({tentativa + 1} de {max_tentativas})..."
                    }
                    # Pausa antes de retentar (1.0s para timeout/5xx, ou cooldown do Retry-After para HTTP 429)
                    await asyncio.sleep(espera_retry)
                else:
                    # Esgotou todas as tentativas
                    yield {"tipo": "resultado", "resultado": ultimo_resultado}
                    return

    @classmethod
    async def consultar_placa(
        cls,
        placa: str,
        session: Optional[aiohttp.ClientSession] = None,
        max_tentativas: int = 2,
        user_agent: Optional[str] = None,
        usar_proxy: bool = True
    ) -> Dict[str, Any]:
        """
        Consulta os dados do veículo na base pública KePlaca para uma placa,
        com retentativa automática em caso de timeout.
        """
        close_session = False
        if session is None:
            session = cls._criar_sessao()
            close_session = True

        try:
            ultimo = None
            async for evt in cls.consultar_placa_stream(placa, session=session, max_tentativas=max_tentativas, user_agent=user_agent, usar_proxy=usar_proxy):
                if evt.get("tipo") == "resultado":
                    ultimo = evt.get("resultado")
            return ultimo or {
                "placa": placa,
                "sucesso": False,
                "status_code": 408,
                "erro": "Falha na consulta após tentativas."
            }
        finally:
            if close_session:
                await session.close()

    @classmethod
    async def consultar_em_massa(
        cls,
        placas: List[str],
        max_tentativas: int = 2
    ) -> Dict[str, Any]:
        """
        Consulta uma lista de placas com intervalo suave e retentativa automática em timeouts.
        """
        resultados = []
        bloqueado = False
        session_ua = random.choice(cls.USER_AGENTS)

        async with cls._criar_sessao() as session:
            for idx, placa in enumerate(placas):
                res = await cls.consultar_placa(placa, session=session, max_tentativas=max_tentativas, user_agent=session_ua)
                resultados.append(res)

                if res.get("status_code") in (403, 429):
                    bloqueado = True
                    break

                # Intervalo suave humano apenas quando houve requisição externa (não cacheada)
                if idx < len(placas) - 1 and not res.get("cache"):
                    delay = random.uniform(3.5, 6.0)
                    await asyncio.sleep(delay)

        return {
            "total_consultadas": len(resultados),
            "total_solicitadas": len(placas),
            "bloqueio_detectado": bloqueado,
            "intervalo_obrigatorio": True,
            "resultados": resultados
        }

    @classmethod
    async def consultar_em_massa_stream(
        cls,
        placas: List[str],
        max_tentativas: int = 2
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Gerador assíncrono para streaming de progresso em tempo real (Server-Sent Events).
        Garante intervalo suave obrigatório e informa percentual, status e retentativas placa a placa.
        """
        total = len(placas)
        yield {
            "tipo": "inicio",
            "total": total,
            "mensagem": f"Iniciando consulta suave e segura de {total} placa(s)..."
        }

        resultados = []
        bloqueado = False
        session_ua = random.choice(cls.USER_AGENTS)

        async with cls._criar_sessao() as session:
            for idx, placa in enumerate(placas):
                numero_atual = idx + 1
                percentual = round((numero_atual / total) * 100, 1)

                # Notifica que está consultando a placa atual
                yield {
                    "tipo": "consultando",
                    "atual": numero_atual,
                    "total": total,
                    "percentual": percentual,
                    "placa": placa,
                    "mensagem": f"Consultando placa {placa} ({numero_atual} de {total})..."
                }

                res = None
                async for evt in cls.consultar_placa_stream(placa, session=session, max_tentativas=max_tentativas, user_agent=session_ua):
                    if evt.get("tipo") == "tentativa":
                        # Notifica o usuário na tela que ocorreu timeout e que a placa está sendo retentada
                        yield {
                            "tipo": "tentativa",
                            "atual": numero_atual,
                            "total": total,
                            "percentual": percentual,
                            "placa": placa,
                            "tentativa": evt.get("tentativa"),
                            "max_tentativas": evt.get("max_tentativas"),
                            "mensagem": evt.get("mensagem")
                        }
                    elif evt.get("tipo") == "resultado":
                        res = evt.get("resultado")

                if not res:
                    res = {
                        "placa": placa,
                        "sucesso": False,
                        "status_code": 408,
                        "erro": "Tempo de espera esgotado ao consultar base pública."
                    }

                if res.get("status_code") == 429:
                    espera = int(res.get("retry_after") or 35)
                    yield {
                        "tipo": "rate_limit",
                        "atual": numero_atual,
                        "total": total,
                        "percentual": round(((numero_atual - 1) / total) * 100, 1),
                        "placa": placa,
                        "espera": espera,
                        "mensagem": f"Limite temporário (HTTP 429) na placa {placa}. Aguardando {espera}s para continuar..."
                    }
                    return

                resultados.append(res)

                # Notifica o resultado final obtido desta placa específica
                yield {
                    "tipo": "progresso",
                    "atual": numero_atual,
                    "total": total,
                    "percentual": percentual,
                    "placa": placa,
                    "resultado": res
                }

                if res.get("status_code") == 403:
                    bloqueado = True
                    yield {
                        "tipo": "alerta",
                        "mensagem": "Aviso: A API pública retornou restrição de acesso (HTTP 403). Consulta interrompida para sua proteção."
                    }
                    break

                # Intervalo suave humano com feedback visual (pula se veio do cache)
                if idx < len(placas) - 1 and not res.get("cache"):
                    delay = round(random.uniform(cls._INTERVALO_FILA_MIN, cls._INTERVALO_FILA_MAX), 1)
                    yield {
                        "tipo": "pausa",
                        "segundos": delay,
                        "atual": numero_atual,
                        "total": total,
                        "percentual": percentual,
                        "mensagem": f"Aguardando intervalo seguro anti-bloqueio ({delay}s)..."
                    }
                    await asyncio.sleep(delay)

                    # A cada 5 consultas, alterna User-Agent para o próximo bloco
                    if numero_atual % 5 == 0:
                        session_ua = random.choice(cls.USER_AGENTS)

        yield {
            "tipo": "concluido",
            "total_consultadas": len(resultados),
            "total_solicitadas": total,
            "bloqueio_detectado": bloqueado,
            "mensagem": f"Consulta concluída! {len(resultados)} de {total} placa(s) processadas."
        }
