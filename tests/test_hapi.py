import httpx
import pytest
from conftest import rodar

from motor.hapi import ErroPermanente, ErroTransitorio, Hapi
from motor.mapeamento import Identificador

ID = Identificador("http://exemplo.example/sid/vn", "ATD1")


def com_servidor(responder, acao):
    async def principal():
        hapi = Hapi.para("http://fhir.teste/fhir", httpx.MockTransport(responder))
        try:
            return await acao(hapi)
        finally:
            await hapi.fechar()

    return rodar(principal)


def test_busca_pede_para_nao_usar_o_cache_de_buscas_do_servidor() -> None:
    vistas: list[httpx.Request] = []

    def responder(requisicao: httpx.Request) -> httpx.Response:
        vistas.append(requisicao)
        return httpx.Response(200, json={"resourceType": "Bundle", "entry": []})

    assert com_servidor(responder, lambda h: h.buscar("Encounter", ID)) is None
    [requisicao] = vistas
    assert requisicao.headers["Cache-Control"] == "no-cache"
    assert requisicao.url.params["identifier"] == "http://exemplo.example/sid/vn|ATD1"


def test_busca_com_dois_resultados_e_erro_permanente() -> None:
    def responder(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"entry": [{"resource": {}}, {"resource": {}}]})

    with pytest.raises(ErroPermanente):
        com_servidor(responder, lambda h: h.buscar("Encounter", ID))


@pytest.mark.parametrize(("status", "erro"), [(500, ErroTransitorio), (503, ErroTransitorio),
                                              (412, ErroTransitorio), (409, ErroTransitorio),
                                              (400, ErroPermanente), (422, ErroPermanente)])
def test_classifica_as_falhas_do_servidor(status: int, erro: type[Exception]) -> None:
    def responder(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"issue": [{"diagnostics": "x"}]})

    with pytest.raises(erro):
        com_servidor(responder, lambda h: h.transacao({}))


def test_servidor_inacessivel_e_transitorio() -> None:
    def responder(requisicao: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("recusada", request=requisicao)

    with pytest.raises(ErroTransitorio):
        com_servidor(responder, lambda h: h.transacao({}))
