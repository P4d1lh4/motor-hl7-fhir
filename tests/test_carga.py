"""Partes sem rede de scripts/carga.py: geração das mensagens, repartição e percentis."""

import importlib.util
import re
from datetime import datetime
from pathlib import Path

import pytest

from motor.mllp.cabecalho import TIPOS_ACEITOS, ler_mensagem
from motor.worker import MAPEADORES

CAMINHO = Path(__file__).parent.parent / "scripts" / "carga.py"
_spec = importlib.util.spec_from_file_location("carga", CAMINHO)
carga = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(carga)

BASE = datetime(2026, 12, 1, 8, 0, tzinfo=carga.FUSO)
GOLDEN_A01 = Path(__file__).parent / "golden" / "adt_a01" / "basico.hl7"


def test_gera_o_total_pedido_com_msh10_unicos_e_ciclo_por_paciente() -> None:
    envios = carga.gerar_mensagens(10, "ABC123", BASE)

    assert len(envios) == 10
    assert len({e.control_id for e in envios}) == 10
    assert all(len(e.control_id) <= 20 for e in envios)  # MSH-10 é ST de até 20 no v2.5.1
    assert [e.tipo for e in envios[:3]] == ["ADT^A01", "ORU^R01", "ADT^A03"]
    assert [e.paciente for e in envios] == [0, 0, 0, 1, 1, 1, 2, 2, 2, 3]


def test_lotes_diferentes_nao_repetem_msh10() -> None:
    um = {e.control_id for e in carga.gerar_mensagens(6, "AAAAAA", BASE)}
    outro = {e.control_id for e in carga.gerar_mensagens(6, "BBBBBB", BASE)}

    assert um.isdisjoint(outro)


@pytest.mark.parametrize("posicao", range(3), ids=["A01", "R01", "A03"])
def test_mensagem_gerada_passa_no_cabecalho_e_no_mapeamento(posicao: int) -> None:
    envio = carga.gerar_mensagens(3, "ABC123", BASE)[posicao]

    cabecalho, msg = ler_mensagem(envio.crua)

    assert cabecalho.tipo == envio.tipo
    assert cabecalho.tipo in TIPOS_ACEITOS
    assert cabecalho.remetente.control_id == envio.control_id
    assert cabecalho.chave_paciente is not None
    assert MAPEADORES[cabecalho.tipo](cabecalho, msg).recursos


def test_mesmo_paciente_tem_a_mesma_chave_e_eventos_em_ordem() -> None:
    lidas = [ler_mensagem(e.crua)[0] for e in carga.gerar_mensagens(6, "ABC123", BASE)]

    assert len({c.chave_paciente for c in lidas[:3]}) == 1
    assert lidas[0].chave_paciente != lidas[3].chave_paciente
    assert lidas[0].hora_evento < lidas[1].hora_evento < lidas[2].hora_evento


def test_pv1_tem_os_campos_nas_posicoes_do_golden() -> None:
    def campos(crua: bytes) -> list[str]:
        [pv1] = [s for s in crua.decode().split("\r") if s.startswith("PV1")]
        return pv1.split("|")

    gerado = campos(carga.gerar_mensagens(1, "ABC123", BASE)[0].crua)
    golden = campos(GOLDEN_A01.read_bytes())

    assert len(gerado) == len(golden)
    assert gerado[19].startswith("ATD") and gerado[44] == "20261201080000"


def test_sem_nada_parecido_com_cpf_ou_cns() -> None:
    texto = b"".join(e.crua for e in carga.gerar_mensagens(30, "ABC123", BASE)).decode()

    assert not re.search(r"\d{3}\.\d{3}\.\d{3}-\d{2}", texto)  # CPF formatado
    assert not re.search(r"(?<!\d)\d{11}(?!\d)|(?<!\d)\d{15}(?!\d)", texto)  # CPF ou CNS sem pontuação
    assert "^^^CPF" not in texto and "^^^CNS" not in texto


def test_gerar_exige_ao_menos_uma() -> None:
    with pytest.raises(ValueError):
        carga.gerar_mensagens(0, "ABC123", BASE)


def test_distribuir_mantem_o_paciente_na_mesma_conexao_e_em_ordem() -> None:
    envios = carga.gerar_mensagens(12, "ABC123", BASE)

    grupos = carga.distribuir(envios, 3)

    assert sum(len(g) for g in grupos) == 12
    for grupo in grupos:
        for paciente in {e.paciente for e in grupo}:
            do_paciente = [e.tipo for e in grupo if e.paciente == paciente]
            assert do_paciente == ["ADT^A01", "ORU^R01", "ADT^A03"]
    assert [{e.paciente for e in g} for g in grupos] == [{0, 3}, {1}, {2}]


def test_distribuir_nao_cria_conexao_vazia() -> None:
    assert len(carga.distribuir(carga.gerar_mensagens(3, "ABC123", BASE), 4)) == 1


@pytest.mark.parametrize(
    ("valores", "fracao", "esperado"),
    [
        ([100, 200, 300, 400], 0.5, 250),
        ([100, 200, 300, 400], 0.95, 385),  # o mesmo que percentile_cont(0.95)
        ([400, 100, 300, 200], 0.0, 100),
        ([400, 100, 300, 200], 1.0, 400),
        ([7], 0.95, 7),
        (list(range(1, 101)), 0.95, 95.05),
    ],
)
def test_percentil_interpola_como_o_postgres(valores: list[float], fracao: float, esperado: float) -> None:
    assert carga.percentil(valores, fracao) == pytest.approx(esperado)


def test_percentil_sem_valores_e_fracao_invalida() -> None:
    assert carga.percentil([], 0.5) is None
    with pytest.raises(ValueError):
        carga.percentil([1, 2], 1.5)


def test_codigo_do_ack() -> None:
    ack = b"MSH|^~\\&|MOTOR|H|X|H|20261130||ACK^A01^ACK|1|P|2.5.1\rMSA|AA|C0001\r"

    assert carga.codigo_do_ack(ack) == "AA"
    assert carga.codigo_do_ack(ack.replace(b"MSA|AA", b"MSA|AR")) == "AR"
    assert carga.codigo_do_ack(b"MSH|^~\\&\r") is None


def test_ler_token_do_env() -> None:
    texto = "POSTGRES_PASSWORD=x\n# comentario\nMOTOR_ADMIN_TOKEN='abc'\n"

    assert carga.ler_token(texto) == "abc"
    assert carga.ler_token("MOTOR_ADMIN_TOKEN=\n") is None
    assert carga.ler_token("OUTRO=1") is None


def _cliente_que_cai(quedas: int) -> tuple:
    import httpx

    chamadas = {"n": 0}

    def responder(req: httpx.Request) -> httpx.Response:
        chamadas["n"] += 1
        if chamadas["n"] <= quedas:
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.", request=req)
        return httpx.Response(200, json={"dados": {"pendentes": 0}})

    return httpx.Client(base_url="http://admin", transport=httpx.MockTransport(responder)), chamadas


def test_consulta_de_metricas_sobrevive_a_uma_conexao_derrubada(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(carga, "INTERVALO_DE_CONSULTA_SEGUNDOS", 0)
    cliente, chamadas = _cliente_que_cai(quedas=1)

    assert carga.consultar_metricas(cliente) == {"pendentes": 0}
    assert chamadas["n"] == 2


def test_consulta_de_metricas_desiste_depois_das_tentativas(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    monkeypatch.setattr(carga, "INTERVALO_DE_CONSULTA_SEGUNDOS", 0)
    cliente, chamadas = _cliente_que_cai(quedas=carga.TENTATIVAS_DE_CONSULTA)

    with pytest.raises(httpx.RemoteProtocolError):
        carga.consultar_metricas(cliente)
    assert chamadas["n"] == carga.TENTATIVAS_DE_CONSULTA
