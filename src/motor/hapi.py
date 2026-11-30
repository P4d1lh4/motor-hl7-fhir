"""Cliente do servidor FHIR: busca por identificador e Bundle de transação.

Classifica as falhas para o worker: transitória (tenta de novo) ou permanente (DLQ).
"""

from collections.abc import Mapping
from typing import Any

import httpx

from motor.mapeamento import Identificador

FHIR_JSON = "application/fhir+json"
TEMPO_LIMITE = httpx.Timeout(30.0)  # abaixo do prazo de posse da fila (2 min)

# 409/412: outra gravação mudou o recurso no meio (If-Match); 429: limite de taxa.
_TRANSITORIOS = {408, 409, 412, 429}


class ErroTransitorio(Exception):
    """Vale tentar de novo mais tarde."""


class ErroPermanente(Exception):
    """O servidor recusou o conteúdo; tentar de novo dá o mesmo resultado."""


class Hapi:
    def __init__(self, cliente: httpx.AsyncClient) -> None:
        self._cliente = cliente

    @classmethod
    def para(cls, url_base: str, transporte: httpx.AsyncBaseTransport | None = None) -> "Hapi":
        cliente = httpx.AsyncClient(
            base_url=url_base.rstrip("/") + "/",
            headers={"Accept": FHIR_JSON},
            timeout=TEMPO_LIMITE,
            transport=transporte,
        )
        return cls(cliente)

    async def fechar(self) -> None:
        await self._cliente.aclose()

    async def buscar(self, tipo: str, identificador: Identificador) -> Mapping[str, Any] | None:
        # Sem no-cache, o HAPI repete por um tempo o resultado de uma busca igual feita antes,
        # mesmo vazio: o Encounter recém-criado "não existiria", e o worker trocaria o merge
        # com If-Match por um PUT que apaga o que outro evento gravou (ADR 0002).
        # Sem no-store, o HAPI grava cada busca na tabela de cache dele; com uma busca por
        # recurso mesclável, a limpeza dessa tabela travava o servidor por mais de um minuto
        # na carga de 10 mil (ADR 0006).
        resposta = await self._enviar(
            "GET",
            tipo,
            params={"identifier": identificador.token()},
            headers={"Cache-Control": "no-cache, no-store"},
        )
        entradas = resposta.json().get("entry", [])
        if len(entradas) > 1:
            raise ErroPermanente(f"mais de um {tipo} com o mesmo identificador")
        return entradas[0]["resource"] if entradas else None

    async def transacao(self, bundle: Mapping[str, Any]) -> Mapping[str, Any]:
        resposta = await self._enviar("POST", "", json=bundle, headers={"Content-Type": FHIR_JSON})
        return resposta.json()

    async def _enviar(self, metodo: str, caminho: str, **kwargs: Any) -> httpx.Response:
        try:
            resposta = await self._cliente.request(metodo, caminho, **kwargs)
        except httpx.TransportError as erro:
            raise ErroTransitorio(f"sem resposta do servidor FHIR: {type(erro).__name__}") from erro
        if resposta.is_success:
            return resposta
        detalhe = f"HTTP {resposta.status_code}: {_diagnostico(resposta)}"
        if resposta.status_code in _TRANSITORIOS or resposta.status_code >= 500:
            raise ErroTransitorio(detalhe)
        raise ErroPermanente(detalhe)


def _diagnostico(resposta: httpx.Response) -> str:
    """Texto do OperationOutcome. Pode citar valores do recurso: vai só para o banco, nunca para o log."""
    try:
        corpo = resposta.json()
    except ValueError:
        return resposta.text[:500]
    problemas = corpo.get("issue") if isinstance(corpo, dict) else None
    if not isinstance(problemas, list):
        return resposta.text[:500]
    textos = [str(p.get("diagnostics") or p.get("code") or "") for p in problemas if isinstance(p, dict)]
    return "; ".join(t for t in textos if t) or resposta.text[:500]
