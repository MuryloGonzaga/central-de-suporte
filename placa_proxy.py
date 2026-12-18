# -*- coding: utf-8 -*-
"""
Microserviço local dedicado apenas à consulta de placas (KePlaca).
Roda silenciosamente em segundo plano (compatível com pythonw.exe sem janela de CMD)
e é exposto via túnel seguro (Tailscale Funnel / Cloudflare Tunnel) para a Vercel.
"""

import hmac
import os
import sys
import tempfile
from typing import Optional
from fastapi import FastAPI, Header, HTTPException
import uvicorn

# Garante que o diretório raiz do projeto esteja no sys.path mesmo rodando via Task Scheduler
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
os.chdir(BASE_DIR)

# Quando executado com pythonw.exe (sem console), redireciona stdout/stderr para log temporário
if sys.stdout is None or sys.stderr is None:
    log_path = os.path.join(tempfile.gettempdir(), "central_suporte_placa_proxy.log")
    log_file = open(log_path, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log_file
    if sys.stderr is None:
        sys.stderr = log_file

from app.config import PLACA_PROXY_SECRET, get_env_flexible
from app.services.achecar_service import AcheCarService

app = FastAPI(title="Central de Suporte - Proxy de Placas", docs_url=None, redoc_url=None)


@app.get("/health")
async def health():
    return {"status": "online", "service": "placa-proxy"}


@app.get("/placa/{placa}")
async def consultar_placa_proxy(placa: str, x_proxy_key: Optional[str] = Header(default=None)):
    if PLACA_PROXY_SECRET:
        if not x_proxy_key or not hmac.compare_digest(x_proxy_key, PLACA_PROXY_SECRET):
            raise HTTPException(status_code=401, detail="Chave de proxy inválida.")

    return await AcheCarService.consultar_placa(placa, usar_proxy=False)


if __name__ == "__main__":
    porta = int(get_env_flexible("PLACA_PROXY_PORT", default="8001"))
    print(f"[Proxy Placas] Iniciando servidor em segundo plano na porta {porta}...")
    uvicorn.run(app, host="127.0.0.1", port=porta, log_config=None)
