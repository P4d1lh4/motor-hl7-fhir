"""API admin: lista a DLQ, mostra o histórico de falhas, reprocessa e expõe métricas.

Autenticação: `Authorization: Bearer <MOTOR_ADMIN_TOKEN>`. Só /saude dispensa o token.
Respostas no envelope {"dados": ..., "erro": ..., "meta": ...}.
"""

import logging
import secrets
import unicodedata
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field, StrictInt, field_validator, model_validator

from motor.admin.consultas import JANELA_PADRAO_SEGUNDOS, MAXIMO_POR_LOTE, Consultas
from motor.mllp.cabecalho import TIPOS_ACEITOS

TAMANHO_MINIMO_DO_TOKEN = 32
LIMITE_PADRAO = 50
LIMITE_MAXIMO = 200
JANELA_MAXIMA_SEGUNDOS = 24 * 60 * 60

log = logging.getLogger("motor.admin")
_portador = HTTPBearer(auto_error=False)


class PedidoDeReprocessamento(BaseModel):
    motivo: str = Field(min_length=3, max_length=200, description="Por que reprocessar; vai para a auditoria.")

    @field_validator("motivo")
    @classmethod
    def _sem_caractere_de_controle(cls, motivo: str) -> str:
        # O text do Postgres não aceita U+0000; os outros de controle não têm por que estar num motivo.
        if any(unicodedata.category(c) == "Cc" for c in motivo):
            raise ValueError("motivo com caractere de controle")
        return motivo


class PedidoDeLote(PedidoDeReprocessamento):
    # StrictInt: true, 1.0 e "1" não podem virar o id 1 e tirar uma mensagem da DLQ.
    ids: list[StrictInt] | None = Field(default=None, min_length=1, max_length=MAXIMO_POR_LOTE)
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
            await app.state.consultas.exigir_esquema_atual()
            yield

    # Sem /docs nem /openapi.json: o esquema das rotas não fica aberto sem token.
    app = FastAPI(title="motor-hl7-fhir admin", lifespan=ciclo, docs_url=None, redoc_url=None, openapi_url=None)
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

    @app.middleware("http")
    async def registrar_acesso(request: Request, seguinte):
        # No lugar do log de acesso do Uvicorn, que grava a URL com a query: só método, rota
        # (o modelo, como /dlq/{id_}/falhas) e status.
        def registrar(status: int) -> None:
            rota = getattr(request.scope.get("route"), "path", "<sem rota>")
            log.info("acesso", extra={"rota": f"{request.method} {rota}", "status": status})

        try:
            resposta = await seguinte(request)
        except Exception:
            registrar(500)
            raise
        registrar(resposta.status_code)
        return resposta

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
            problema = await banco.diagnosticar_esquema()
            aplicada = await banco.versao_do_esquema()
        except Exception as erro:
            log.error("banco inacessível", extra={"erro": type(erro).__name__})
            raise HTTPException(status_code=503, detail="banco inacessível") from erro
        if problema:
            raise HTTPException(status_code=503, detail=problema)
        return envelope({"status": "ok", "esquema": aplicada})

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
        voltaram = await banco.reprocessar(pedido.motivo, ids=[id_])
        if not voltaram and status == "dlq" and await banco.tem_mais_nova(id_):
            raise HTTPException(
                status_code=409,
                detail="o paciente tem mensagem mais nova aplicada ou na fila; reprocessar gravaria dado velho",
            )
        if not voltaram:
            raise HTTPException(status_code=409, detail=f"mensagem não está na DLQ (status {status})")
        log.info("reprocessamento pedido", extra={"status": "reprocessar"})
        return envelope({"reprocessadas": voltaram})

    @app.post("/dlq/reprocessar")
    async def reprocessar_lote(pedido: PedidoDeLote, _: Protegido, banco: Banco) -> dict:
        voltaram = await banco.reprocessar(pedido.motivo, ids=pedido.ids, tipo=pedido.tipo)
        log.info("reprocessamento em lote pedido", extra={"tipo": pedido.tipo, "status": f"{len(voltaram)} voltaram"})
        meta = {"pedidas": len(pedido.ids), "ignoradas": len(pedido.ids) - len(voltaram)} if pedido.ids else {}
        return envelope({"reprocessadas": voltaram}, meta)

    @app.get("/metricas")
    async def metricas(
        _: Protegido,
        banco: Banco,
        janela_segundos: Annotated[int, Query(ge=1, le=JANELA_MAXIMA_SEGUNDOS)] = JANELA_PADRAO_SEGUNDOS,
    ) -> dict:
        return envelope(asdict(await banco.metricas(janela_segundos)))

    return app
