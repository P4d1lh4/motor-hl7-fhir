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


# O que cada migração deixa no banco. Serve para a linha de base não registrar uma migração
# cujos objetos não existem, e para a prontidão acusar um banco que diz ter algo que não tem.
# Toda migração nova ganha uma linha aqui (um teste confere).
VERIFICACOES: tuple[tuple[str, str], ...] = (
    ("001_inbox", "SELECT to_regclass('inbox') IS NOT NULL AND to_regclass('inbox_falha') IS NOT NULL"),
    ("002_reprocessamento", "SELECT to_regclass('inbox_reprocessamento') IS NOT NULL"),
    (
        "003_ficha_de_posse",
        (
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns"
            " WHERE table_name = 'inbox' AND column_name = 'posse')"
        ),
    ),
    (
        "004_indice_da_fila",
        (
            # Índice válido na inbox, em id, só das pendentes: um objeto qualquer com o mesmo
            # nome (tabela, ou índice em outra tabela) não conta.
            "SELECT EXISTS (SELECT 1 FROM pg_index x"
            " JOIN pg_class i ON i.oid = x.indexrelid"
            " WHERE i.relname = 'inbox_pendente_id' AND x.indrelid = to_regclass('inbox')"
            " AND x.indisvalid AND x.indnatts = 1"
            " AND pg_get_indexdef(x.indexrelid, 1, true) = 'id'"
            " AND pg_get_expr(x.indpred, x.indrelid) = '(status = ''pendente''::inbox_status)')"
        ),
    ),
)


class BancoSemLinhaDeBase(RuntimeError):
    """O banco tem tabelas do projeto, mas nenhum registro de migração."""


class LinhaDeBaseInvalida(RuntimeError):
    """A linha de base declara uma migração cujos objetos não estão no banco."""


def descrever_problema(aplicadas: set[str], sem_objetos: list[str]) -> str | None:
    """None se o banco registra exatamente as migrações do código e tem os objetos de todas."""
    esperadas = {nome for nome, _ in migracoes()}
    if aplicadas != esperadas:
        faltam = sorted(esperadas - aplicadas)
        sobram = sorted(aplicadas - esperadas)
        return f"esquema diferente do código (faltam {faltam}, desconhecidas {sobram})"
    if sem_objetos:
        return f"migrações registradas sem os objetos no banco: {sem_objetos}"
    return None


def _sem_objetos(conexao: psycopg.Connection, nomes: list[str]) -> list[str]:
    consultas = dict(VERIFICACOES)
    return [nome for nome in nomes if not conexao.execute(consultas[nome]).fetchone()[0]]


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
        ate = [nome for nome, _ in todas][: [nome for nome, _ in todas].index(linha_de_base) + 1]
        if faltando := _sem_objetos(conexao, ate):
            raise LinhaDeBaseInvalida(f"a linha de base declara migrações sem os objetos no banco: {faltando}")
        with conexao.transaction():
            for nome in ate:
                conexao.execute("INSERT INTO schema_migracoes (nome) VALUES (%s) ON CONFLICT DO NOTHING", (nome,))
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
    """Para listener, worker e admin: não sobem com o esquema diferente do código."""
    aplicadas: set[str] = set()
    if versao_aplicada(conexao) is not None:
        aplicadas = {n for (n,) in conexao.execute("SELECT nome FROM schema_migracoes")}
    problema = descrever_problema(aplicadas, _sem_objetos(conexao, [n for n, _ in VERIFICACOES]))
    if problema:
        raise RuntimeError(f"{problema}: rode python -m motor.migrar")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--linha-de-base", metavar="NOME")
    argumentos = parser.parse_args()
    url = os.environ.get("MOTOR_DATABASE_URL")
    if not url:
        sys.exit("defina MOTOR_DATABASE_URL")
    try:
        feitas = aplicar(url, argumentos.linha_de_base)
    except (BancoSemLinhaDeBase, LinhaDeBaseInvalida, ValueError) as erro:
        sys.exit(str(erro))
    print(f"migrações aplicadas agora: {', '.join(feitas) or 'nenhuma'}; versão {versao_esperada()}")


if __name__ == "__main__":
    main()
