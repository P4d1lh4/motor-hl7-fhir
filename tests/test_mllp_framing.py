"""Enquadramento MLLP: 0x0B <mensagem> 0x1C 0x0D, sobre um fluxo TCP que parte e junta pacotes."""

import random

import pytest

from motor.mllp.framing import (
    CR,
    EB,
    SB,
    decodificar,
    enquadrar,
)

MSG_A = b"MSH|^~\\&|HIS|H|MOTOR|H|20261125103000||ADT^A01^ADT_A01|A1|P|2.5.1\rPID|1||P1\r"
MSG_B = b"MSH|^~\\&|HIS|H|MOTOR|H|20261125103100||ADT^A03^ADT_A03|B2|P|2.5.1\rPID|1||P1\r"
MSG_C = b"MSH|^~\\&|LAB|H|MOTOR|H|20261125103200||ORU^R01^ORU_R01|C3|P|2.5.1\rOBX|1|NM\r"


def receber(pacotes: list[bytes]) -> tuple[list[bytes], bytes, int]:
    """Simula o servidor: junta cada pacote ao resto anterior e decodifica."""
    mensagens: list[bytes] = []
    resto = b""
    descartados = 0
    for pacote in pacotes:
        resultado = decodificar(resto + pacote)
        mensagens.extend(resultado.mensagens)
        resto = resultado.resto
        descartados += resultado.descartados
    return mensagens, resto, descartados


def test_enquadrar_poe_os_bytes_de_inicio_e_fim() -> None:
    assert enquadrar(MSG_A) == bytes([SB]) + MSG_A + bytes([EB, CR])


@pytest.mark.parametrize("byte_proibido", [SB, EB])
def test_enquadrar_recusa_mensagem_com_byte_de_controle(byte_proibido: int) -> None:
    with pytest.raises(ValueError):
        enquadrar(MSG_A + bytes([byte_proibido]))


def test_uma_mensagem_completa() -> None:
    resultado = decodificar(enquadrar(MSG_A))

    assert resultado.mensagens == (MSG_A,)
    assert resultado.resto == b""
    assert resultado.descartados == 0


def test_mensagem_partida_byte_a_byte() -> None:
    quadro = enquadrar(MSG_A)

    mensagens, resto, _ = receber([quadro[i : i + 1] for i in range(len(quadro))])

    assert mensagens == [MSG_A]
    assert resto == b""


def test_varias_mensagens_no_mesmo_pacote() -> None:
    mensagens, resto, _ = receber([enquadrar(MSG_A) + enquadrar(MSG_B) + enquadrar(MSG_C)])

    assert mensagens == [MSG_A, MSG_B, MSG_C]
    assert resto == b""


def test_pacote_com_uma_mensagem_e_o_comeco_da_proxima() -> None:
    quadro_b = enquadrar(MSG_B)

    resultado = decodificar(enquadrar(MSG_A) + quadro_b[:10])

    assert resultado.mensagens == (MSG_A,)
    assert resultado.resto == quadro_b[:10]


def test_fim_de_bloco_sem_o_cr_espera_o_proximo_pacote() -> None:
    quadro = enquadrar(MSG_A)

    mensagens, resto, _ = receber([quadro[:-1], quadro[-1:]])

    assert mensagens == [MSG_A]
    assert resto == b""


def test_partição_aleatoria_de_muitas_mensagens_preserva_todas_em_ordem() -> None:
    sorteio = random.Random(20261125)
    originais = [sorteio.choice([MSG_A, MSG_B, MSG_C]) for _ in range(200)]
    fluxo = b"".join(enquadrar(m) for m in originais)
    cortes = sorted(sorteio.sample(range(1, len(fluxo)), 300))
    pacotes = [fluxo[i:j] for i, j in zip([0, *cortes], [*cortes, len(fluxo)], strict=True)]

    mensagens, resto, descartados = receber(pacotes)

    assert mensagens == originais
    assert resto == b""
    assert descartados == 0


def test_bytes_antes_do_inicio_de_bloco_sao_descartados_e_contados() -> None:
    # Alguns remetentes mandam CR/LF entre quadros.
    resultado = decodificar(b"\r\n" + enquadrar(MSG_A) + b"\r\n")

    assert resultado.mensagens == (MSG_A,)
    assert resultado.resto == b""
    assert resultado.descartados == 4


def test_lixo_sem_inicio_de_bloco_nao_fica_no_resto() -> None:
    resultado = decodificar(b"lixo sem quadro")

    assert resultado.mensagens == ()
    assert resultado.resto == b""
    assert resultado.descartados == len(b"lixo sem quadro")


def test_conexao_que_cai_no_meio_deixa_mensagem_incompleta_no_resto() -> None:
    quadro = enquadrar(MSG_A)

    resultado = decodificar(quadro[: len(quadro) // 2])

    assert resultado.mensagens == ()
    assert resultado.resto == quadro[: len(quadro) // 2]


def test_fim_de_bloco_seguido_de_outro_byte_e_erro() -> None:
    resultado = decodificar(bytes([SB]) + MSG_A + bytes([EB]) + b"X")

    assert resultado.erro is not None
    assert resultado.mensagens == ()
    assert resultado.resto == b""


def test_novo_inicio_de_bloco_dentro_de_um_quadro_aberto_e_erro() -> None:
    assert decodificar(bytes([SB]) + MSG_A[:20] + enquadrar(MSG_B)).erro is not None


def test_mensagens_completas_antes_do_erro_sao_entregues() -> None:
    # O servidor trata (e confirma) as mensagens boas antes de fechar a conexão.
    resultado = decodificar(enquadrar(MSG_A) + enquadrar(MSG_B) + bytes([SB]) + b"ruim" + bytes([EB]) + b"X")

    assert resultado.mensagens == (MSG_A, MSG_B)
    assert resultado.erro is not None


def test_fluxo_valido_nao_tem_erro() -> None:
    assert decodificar(enquadrar(MSG_A) + enquadrar(MSG_B)[:5]).erro is None


def test_mensagem_acima_do_limite_e_erro_antes_de_chegar_ao_fim() -> None:
    # Sem limite, um remetente que nunca manda o fim de bloco esgota a memória.
    assert decodificar(bytes([SB]) + b"x" * 101, tamanho_maximo=100).erro is not None


def test_mensagem_no_limite_e_aceita() -> None:
    corpo = b"x" * 100

    assert decodificar(enquadrar(corpo), tamanho_maximo=100).mensagens == (corpo,)


def test_quadro_vazio_entrega_mensagem_vazia() -> None:
    # Rejeitar a mensagem (ACK AR) é papel da camada de cima, não do enquadramento.
    assert decodificar(bytes([SB, EB, CR])).mensagens == (b"",)
