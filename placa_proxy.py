# -*- coding: utf-8 -*-
"""
Microserviço local dedicado apenas à consulta de placas (KePlaca).
Roda no PC da empresa/usuário e é exposto de forma segura (ex: via Cloudflare Tunnel)
para que a aplicação hospedada na Vercel consulte placas pelo IP residencial/comercial.
"""

import hmac
from typing import Optional
from fastapi import FastAPI, Header, HTTPException
import uvicorn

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
    print(f"[Proxy Placas] Iniciando servidor local na porta {porta}...")
    uvicorn.run(app, host="127.0.0.1", port=porta, log_level="warning")
