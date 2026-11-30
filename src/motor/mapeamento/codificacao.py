"""CWE → CodeableConcept (ConceptMap-datatype-cwe-to-codeableconcept) e o Coding.system pela
tabela HL7 0396 (nome do sistema de codificação).

O guia diz que o URI do CWE.3 "vem da tabela de vocabulário", mas não publica ConceptMap da 0396
(conferido em 2026-11-30 em coding_system_maps.html e artifacts.html). A lista abaixo é local, com a
origem de cada URI no ADR 0011:
- os códigos são os da CodeSystem v2-0396 do HL7 Terminology (C4 é o CPT-4; a 0396 não tem "CPT");
- os URIs são os da página de sistemas de terminologia do FHIR R4 (terminologies-systems.html) e,
  para a CID, da página "Using ICD-[x] with FHIR" (icd.html).
`HL7nnnn` é a própria tabela nnnn do v2 (CodeSystem v2-nnnn). `L` e `99zzz` são sistemas locais:
o URI é o da instituição remetente (MSH-4) mais `/codesystem/<nome>`. Nome fora disso: coding sem
system, como antes.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from urllib.parse import quote

from motor.mapeamento.campos import componente, sem_escapes

TABELA_0396: Mapping[str, str] = MappingProxyType(
    {
        "LN": "http://loinc.org",
        "SCT": "http://snomed.info/sct",
        "UCUM": "http://unitsofmeasure.org",
        "I10": "http://hl7.org/fhir/sid/icd-10",
        "I9C": "http://hl7.org/fhir/sid/icd-9-cm",
        "C4": "http://www.ama-assn.org/go/cpt",
    }
)
TABELA_HL7 = re.compile(r"HL7(\d{4})")
TABELA_LOCAL = re.compile(r"L|99[A-Za-z0-9]+")


@dataclass(frozen=True)
class Codificacao:
    """O que o CWE precisa saber da mensagem: o URI base dos sistemas locais (da autoridade do
    MSH-4, ou None se ela não tem URI configurado) e o decodificador dos escapes do v2."""

    base_local: str | None = None
    texto: Callable[[str], str] = sem_escapes

    def sistema(self, nome: str) -> str | None:
        if uri := TABELA_0396.get(nome):
            return uri
        if tabela := TABELA_HL7.fullmatch(nome):
            return f"http://terminology.hl7.org/CodeSystem/v2-{tabela.group(1)}"
        if TABELA_LOCAL.fullmatch(nome) and self.base_local:
            return f"{self.base_local}/codesystem/{quote(nome, safe='')}"
        return None

    def codeable_concept(self, cwe: list[str]) -> dict:
        """CWE.1-3 → coding[1], CWE.4-6 → coding[2], CWE.9 → text. Displays e text sem escapes."""
        codings = []
        for inicio in (1, 4):
            coding = {
                chave: valor
                for chave, valor in (
                    ("system", self.sistema(componente(cwe, inicio + 2))),
                    ("code", componente(cwe, inicio)),
                    ("display", self.texto(componente(cwe, inicio + 1))),
                )
                if valor
            }
            if "code" in coding:
                codings.append(coding)
        conceito: dict = {"coding": codings} if codings else {}
        if texto := self.texto(componente(cwe, 9)):
            conceito["text"] = texto
        return conceito
