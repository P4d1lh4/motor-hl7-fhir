"""Autoridade emissora (HD.1 do CX.4 ou do PL.4) → URI base dos identificadores (ADR 0009).

O guia só põe o CX.4 em Identifier.system quando a autoridade está no registro de
identificadores do HL7; as autoridades locais de um hospital não estão. Sem system, o PUT
condicional confundiria pacientes de autoridades diferentes. Por isso cada autoridade local
precisa de um URI configurado aqui; uma autoridade desconhecida manda a mensagem para a DLQ.
"""

from collections.abc import Mapping
from types import MappingProxyType

from motor.mapeamento import ErroDeMapeamento, Identificador

# Só autoridades sintéticas. O domínio .example é reservado (RFC 2606) e não resolve.
# Cada autoridade tem o seu URI: duas autoridades com o mesmo URI misturariam pacientes
# diferentes que recebessem o mesmo número. Apelido só quando for o mesmo emissor.
AUTORIDADES: Mapping[str, str] = MappingProxyType(
    {
        "HOSP_TESTE": "http://hospital-sintetico.example/hosp-teste/fhir/sid",
        "HOSP": "http://hospital-sintetico.example/hosp/fhir/sid",
    }
)


def identificador(
    autoridade: str, tipo: str, valor: str, autoridades: Mapping[str, str] = AUTORIDADES
) -> Identificador:
    """`tipo` é o código da tabela 0203 (MR, VN...) ou "location"."""
    base = autoridades.get(autoridade)
    if base is None:
        raise ErroDeMapeamento("autoridade emissora sem URI configurado (CX.4 ou PL.4)")
    if not valor:
        raise ErroDeMapeamento("identificador vazio")
    return Identificador(system=f"{base}/{tipo.lower()}", value=valor)
