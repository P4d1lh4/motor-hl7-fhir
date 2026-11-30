"""Servidor FHIR falso para o worker (via httpx.MockTransport), com armazenamento em memória.

Resolve o que o worker usa do servidor de verdade:
- GET `<Tipo>?identifier=system|value`: busca pelo identificador;
- POST do Bundle de transação, aplicado inteiro ou nada:
  - PUT `<Tipo>?identifier=...` (condicional): cria na primeira vez, substitui nas seguintes;
  - PUT `<Tipo>/<id>` com If-Match: substitui só se a versão bate (senão, 412).
"""

import copy
import json
from urllib.parse import parse_qs

import httpx

from motor.mapeamento import Identificador


class ConflitoDeVersao(Exception):
    """If-Match não confere ou o PUT condicional achou mais de um recurso."""


class FhirFalso:
    def __init__(self, status_transacao: int = 200, encounter_atual: dict | None = None) -> None:
        self.status_transacao = status_transacao
        # Encounter fixo devolvido em qualquer busca de Encounter (testes de If-Match).
        self.encounter_atual = encounter_atual
        self.bundles: list[dict] = []
        self.recursos: dict[str, dict[str, dict]] = {}  # tipo -> id -> recurso
        self._proximo_id = 1

    def contar(self, tipo: str) -> int:
        return len(self.recursos.get(tipo, {}))

    def de_tipo(self, tipo: str) -> list[dict]:
        return list(self.recursos.get(tipo, {}).values())

    def __call__(self, requisicao: httpx.Request) -> httpx.Response:
        if requisicao.method == "GET":
            return self._buscar(requisicao)
        bundle = json.loads(requisicao.content)
        self.bundles.append(bundle)
        if self.status_transacao != 200:
            problema = {"issue": [{"diagnostics": "recusado: PAC0001 TESTE"}]}
            return httpx.Response(self.status_transacao, json=problema)
        try:
            self.recursos = self._aplicar(bundle)
        except ConflitoDeVersao as erro:
            return httpx.Response(412, json={"issue": [{"diagnostics": str(erro)}]})
        return httpx.Response(200, json={"resourceType": "Bundle", "type": "transaction-response"})

    def _buscar(self, requisicao: httpx.Request) -> httpx.Response:
        tipo = requisicao.url.path.rsplit("/", 1)[-1]
        if self.encounter_atual is not None and tipo == "Encounter":
            achados = [self.encounter_atual]
        else:
            token = requisicao.url.params.get("identifier", "")
            achados = _com_identificador(self.recursos.get(tipo, {}), token)
        entradas = [{"resource": r} for r in achados]
        return httpx.Response(200, json={"resourceType": "Bundle", "entry": entradas})

    def _aplicar(self, bundle: dict) -> dict[str, dict[str, dict]]:
        """Devolve o novo estado; não mexe no atual (a transação é tudo ou nada)."""
        recursos = copy.deepcopy(self.recursos)
        for entrada in bundle["entry"]:
            pedido = entrada["request"]
            assert pedido["method"] == "PUT", pedido
            caminho, _, consulta = pedido["url"].partition("?")
            do_tipo = recursos.setdefault(caminho.split("/")[0], {})
            id_, versao = self._destino(do_tipo, caminho, consulta, pedido.get("ifMatch"))
            do_tipo[id_] = {**entrada["resource"], "id": id_, "meta": {"versionId": str(versao)}}
        return recursos

    def _destino(self, do_tipo: dict, caminho: str, consulta: str, if_match: str | None) -> tuple[str, int]:
        if consulta:
            [token] = parse_qs(consulta)["identifier"]
            achados = _com_identificador(do_tipo, token)
            if len(achados) > 1:
                raise ConflitoDeVersao("PUT condicional com mais de um recurso")
            if achados:
                return achados[0]["id"], int(achados[0]["meta"]["versionId"]) + 1
            id_ = str(self._proximo_id)
            self._proximo_id += 1
            return id_, 1
        id_ = caminho.split("/")[1]
        atual = do_tipo.get(id_)
        if atual is None or if_match != f'W/"{atual["meta"]["versionId"]}"':
            raise ConflitoDeVersao("If-Match não confere")
        return id_, int(atual["meta"]["versionId"]) + 1


def _com_identificador(do_tipo: dict[str, dict], token: str) -> list[dict]:
    return [
        r for r in do_tipo.values()
        if any(Identificador.de(i).token() == token for i in r.get("identifier", []))
    ]
