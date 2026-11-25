"""Executor de migrações: python -m motor.migrar [--linha-de-base NOME]

Aplica, em ordem, os arquivos de motor/migracoes que ainda não estão em schema_migracoes.
Cada arquivo roda na sua transação, junto com o registro, e um advisory lock impede dois
executores ao mesmo tempo. Regra: arquivo aplicado não se edita; mudança nova é arquivo novo.

--linha-de-base NOME: para um banco criado antes deste executor. Marca como aplicadas as
migrações até NOME, sem rodá-las.
"""

import argparse
import os
import sys
from importlib import resources

import psycopg

TRAVA = 4_242_001  # id do advisory lock; qualquer número fixo, só precisa ser o mesmo em todo lugar

_CRIAR_REGISTRO = """
CREATE TABLE IF NOT EXISTS schema_migracoes (
    nome        text PRIMARY KEY,
    aplicada_em timestamptz NOT NULL DEFAULT now()
)
"""


class BancoSemLinhaDeBase(RuntimeError):
    """O banco tem tabelas do projeto, mas nenhum registro de migração."""


def migracoes() -> list[tuple[str, str]]:
    pasta = resources.files("motor") / "migracoes"
    arquivos = sorted(a for a in pasta.iterdir() if a.name.endswith(".sql"))
    return [(a.name.removesuffix(".sql"), a.read_text(encoding="utf-8")) for a in arquivos]


def versao_esperada() -> str:
    return migracoes()[-1][0]


def versao_aplicada(conexao: psycopg.Connection) -> str | None:
    existe = conexao.execute("SELECT to_regclass('schema_migracoes') IS NOT NULL").fetchone()[0]
    if not existe:
        return None
    return conexao.execute("SELECT max(nome) FROM schema_migracoes").fetchone()[0]


def aplicar(url: str, linha_de_base: str | None = None) -> list[str]:
    """Devolve os nomes das migrações aplicadas agora."""
    todas = migracoes()
    nomes = [nome for nome, _ in todas]
    if linha_de_base is not None and linha_de_base not in nomes:
        raise ValueError(f"linha de base desconhecida: {linha_de_base}")
    with psycopg.connect(url, autocommit=True) as conexao:
        conexao.execute("SELECT pg_advisory_lock(%s)", (TRAVA,))
        try:
            return _aplicar_com_trava(conexao, todas, linha_de_base)
        finally:
            conexao.execute("SELECT pg_advisory_unlock(%s)", (TRAVA,))


def _aplicar_com_trava(conexao: psycopg.Connection, todas: list[tuple[str, str]], linha_de_base: str | None) -> list[str]:
    tem_registro = versao_aplicada(conexao) is not None
    tem_inbox = conexao.execute("SELECT to_regclass('inbox') IS NOT NULL").fetchone()[0]
    conexao.execute(_CRIAR_REGISTRO)
    if linha_de_base is not None:
        with conexao.transaction():
            for nome, _ in todas:
                conexao.execute("INSERT INTO schema_migracoes (nome) VALUES (%s) ON CONFLICT DO NOTHING", (nome,))
                if nome == linha_de_base:
                    break
    elif tem_inbox and not tem_registro:
        raise BancoSemLinhaDeBase(
            "o banco já tem a tabela inbox mas nenhum registro de migração; rode com "
            "--linha-de-base <última migração que este banco já tem>"
        )
    aplicadas = {linha[0] for linha in conexao.execute("SELECT nome FROM schema_migracoes")}
    feitas = []
    for nome, sql in todas:
        if nome in aplicadas:
            continue
        with conexao.transaction():
            conexao.execute(sql)
            conexao.execute("INSERT INTO schema_migracoes (nome) VALUES (%s)", (nome,))
        feitas.append(nome)
    return feitas


def exigir_versao(conexao: psycopg.Connection) -> None:
    """Para listener, worker e admin: não sobem com o esquema atrasado."""
    aplicada, esperada = versao_aplicada(conexao), versao_esperada()
    if aplicada != esperada:
        raise RuntimeError(f"esquema na versão {aplicada}, o código espera {esperada}: rode python -m motor.migrar")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--linha-de-base", metavar="NOME")
    argumentos = parser.parse_args()
    url = os.environ.get("MOTOR_DATABASE_URL")
    if not url:
        sys.exit("defina MOTOR_DATABASE_URL")
    try:
        feitas = aplicar(url, argumentos.linha_de_base)
    except (BancoSemLinhaDeBase, ValueError) as erro:
        sys.exit(str(erro))
    print(f"migrações aplicadas agora: {', '.join(feitas) or 'nenhuma'}; versão {versao_esperada()}")


if __name__ == "__main__":
    main()
