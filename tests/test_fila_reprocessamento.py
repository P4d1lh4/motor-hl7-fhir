"""Revisão b2f1fe9: com attempts como ficha da posse, o reprocessamento (que zera attempts)
fazia a ficha de um worker antigo valer de novo."""

from datetime import timedelta

from conftest import rodar
from test_fila import com_fila, estado, inserir, vencer_posse

from motor.admin.consultas import Consultas
from motor.fila import Fila


def test_worker_antigo_nao_conclui_depois_de_dlq_e_reprocessamento(banco: str) -> None:
    inserir(banco, "M1", "P1")

    async def acao(fila: Fila):
        antigo = await fila.pegar()  # tentativa 1, que vai travar
        vencer_posse(banco)
        segundo = await fila.pegar()
        await fila.falhar(segundo, "mapeamento", permanente=True)  # vai para a DLQ
        await Consultas(fila._pool).reprocessar("teste", ids=[segundo.id])  # attempts volta a 0
        novo = await fila.pegar()  # tentativa 1 de novo, com outra ficha
        concluiu = await fila.concluir(antigo)
        confirmou = await fila.confirmar_posse(antigo, timedelta(0))
        return antigo, novo, concluiu, confirmou

    antigo, novo, concluiu, confirmou = rodar(lambda: com_fila(banco, acao))

    assert antigo.tentativa == novo.tentativa == 1
    assert antigo.ficha != novo.ficha
    assert (concluiu, confirmou) == (False, False)
    assert estado(banco, novo.id)[0] == "pendente"
