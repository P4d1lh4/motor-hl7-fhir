"""API admin: lista a DLQ, mostra o histórico de falhas, reprocessa e expõe métricas.

Autenticação: `Authorization: Bearer <MOTOR_ADMIN_TOKEN>`. Só /saude dispensa o token.
Respostas no envelope {"dados": ..., "erro": ..., "meta": ...}.
"""

import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field, model_validator

from motor.admin.consultas import MAXIMO_POR_LOTE, Consultas
from motor.mllp.cabecalho import TIPOS_ACEITOS

TAMANHO_MINIMO_DO_TOKEN = 32
LIMITE_PADRAO = 50
LIMITE_MAXIMO = 200

log = logging.getLogger("motor.admin")
_portador = HTTPBearer(auto_error=False)


class PedidoDeReprocessamento(BaseModel):
    motivo: str = Field(min_length=3, max_length=200, description="Por que reprocessar; vai para a auditoria.")


class PedidoDeLote(PedidoDeReprocessamento):
    ids: list[int] | None = Field(default=None, min_length=1, max_length=MAXIMO_POR_LOTE)
    tipo: str | None = Field(default=None, description="Por exemplo ADT^A03: todas da DLQ desse tipo.")

    @model_validator(mode="after")
    def _um_criterio(self) -> "PedidoDeLote":
        if (self.ids is None) == (self.tipo is None):
            raise ValueError("informe ids ou tipo, um dos dois")
        if self.tipo is not None and self.tipo not in TIPOS_ACEITOS:
            raise ValueError("tipo de mensagem desconhecido")
        return self


def envelope(dados: Any, meta: dict | None = None) -> dict:
    return {"dados": dados, "erro": None, "meta": meta or {}}


def criar_app(token: str, url_banco: str | None = None, pool: AsyncConnectionPool | None = None) -> FastAPI:
    """Com `pool`, usa o pool dado (testes); senão abre um a partir de `url_banco`."""
    if len(token) < TAMANHO_MINIMO_DO_TOKEN:
        raise ValueError(f"MOTOR_ADMIN_TOKEN precisa de pelo menos {TAMANHO_MINIMO_DO_TOKEN} caracteres")
    if pool is None and url_banco is None:
        raise ValueError("informe url_banco ou pool")

    @asynccontextmanager
    async def ciclo(app: FastAPI) -> AsyncIterator[None]:
        if pool is not None:
            app.state.consultas = Consultas(pool)
            yield
            return
        async with AsyncConnectionPool(url_banco, min_size=1, max_size=5, open=False) as proprio:
            app.state.consultas = Consultas(proprio)
            yield

    app = FastAPI(title="motor-hl7-fhir admin", lifespan=ciclo, docs_url=None, redoc_url=None)
    if pool is not None:
        app.state.consultas = Consultas(pool)

    def autenticar(
        credenciais: Annotated[HTTPAuthorizationCredentials | None, Depends(_portador)],
    ) -> None:
        recebido = credenciais.credentials if credenciais else ""
        if not secrets.compare_digest(recebido.encode(), token.encode()):
            raise HTTPException(status_code=401, detail="token ausente ou inválido",
                                headers={"WWW-Authenticate": "Bearer"})

    def consultas(request: Request) -> Consultas:
        return request.app.state.consultas

    Protegido = Annotated[None, Depends(autenticar)]
    Banco = Annotated[Consultas, Depends(consultas)]

    @app.exception_handler(HTTPException)
    async def _http(_: Request, erro: HTTPException) -> JSONResponse:
        return JSONResponse({"dados": None, "erro": erro.detail, "meta": {}}, erro.status_code, erro.headers)

    @app.exception_handler(RequestValidationError)
    async def _validacao(_: Request, erro: RequestValidationError) -> JSONResponse:
        # Só onde e o quê; o valor enviado não volta na resposta.
        detalhes = [{"campo": ".".join(str(p) for p in e["loc"]), "problema": e["msg"]} for e in erro.errors()]
        return JSONResponse({"dados": None, "erro": "pedido inválido", "meta": {"detalhes": detalhes}}, 422)

    @app.get("/saude")
    async def saude(banco: Banco) -> dict:
        try:
            await banco.saude()
        except Exception as erro:
            log.error("banco inacessível", extra={"erro": type(erro).__name__})
            raise HTTPException(status_code=503, detail="banco inacessível") from erro
        return envelope({"status": "ok"})

    @app.get("/dlq")
    async def listar(
        _: Protegido,
        banco: Banco,
        limite: Annotated[int, Query(ge=1, le=LIMITE_MAXIMO)] = LIMITE_PADRAO,
        apos_id: Annotated[int, Query(ge=0)] = 0,
        tipo: str | None = None,
    ) -> dict:
        itens = await banco.listar_dlq(limite, apos_id, tipo)
        proximo = itens[-1].id if len(itens) == limite else None
        return envelope([asdict(i) for i in itens], {"limite": limite, "proximo_apos_id": proximo})

    @app.get("/dlq/{id_}/falhas")
    async def falhas(id_: int, _: Protegido, banco: Banco) -> dict:
        if await banco.status(id_) is None:
            raise HTTPException(status_code=404, detail="mensagem não encontrada")
        return envelope([asdict(f) for f in await banco.falhas(id_)])

    @app.post("/dlq/{id_}/reprocessar")
    async def reprocessar(id_: int, pedido: PedidoDeReprocessamento, _: Protegido, banco: Banco) -> dict:
        status = await banco.status(id_)
        if status is None:
            raise HTTPException(status_code=404, detail="mensagem não encontrada")
        voltaram = await banco.reprocessar([id_], pedido.motivo)
        if not voltaram:
            raise HTTPException(status_code=409, detail=f"mensagem não está na DLQ (status {status})")
        log.info("reprocessamento pedido", extra={"status": "reprocessar"})
        return envelope({"reprocessadas": voltaram})

    @app.post("/dlq/reprocessar")
    async def reprocessar_lote(pedido: PedidoDeLote, _: Protegido, banco: Banco) -> dict:
        ids = pedido.ids if pedido.ids is not None else await banco.ids_na_dlq_por_tipo(pedido.tipo or "")
        voltaram = await banco.reprocessar(ids, pedido.motivo)
        log.info("reprocessamento em lote pedido", extra={"tipo": pedido.tipo, "status": f"{len(voltaram)} voltaram"})
        return envelope({"reprocessadas": voltaram}, {"pedidas": len(ids), "ignoradas": len(ids) - len(voltaram)})

    @app.get("/metricas")
    async def metricas(_: Protegido, banco: Banco) -> dict:
        return envelope(asdict(await banco.metricas()))

    return app
