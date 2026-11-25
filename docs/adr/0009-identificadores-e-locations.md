# 0009. Identificadores e Locations: onde o projeto se afasta do guia

Status: aceito (2026-11-25)

## Identifier.system das autoridades locais
O mapa CX → Identifier (https://hl7.org/fhir/uv/v2mappings/ConceptMap-datatype-cx-to-identifier.html) só põe o CX.4 em `Identifier.system` quando a autoridade está no registro de identificadores do HL7. Caso contrário, o CX.4 vai para `Identifier.assigner` (uma Organization), e o identificador fica sem `system`.

As autoridades de um hospital não estão nesse registro. Sem `system`, o PUT condicional `Patient?identifier=PAC1` acharia o PAC1 de qualquer autoridade.

**Decisão:** cada autoridade local tem o seu próprio URI base, configurado em `motor.mapeamento.autoridades`. Duas autoridades com o mesmo URI misturariam pacientes diferentes que recebessem o mesmo número; apelido só quando for o mesmo emissor. O system é `<base>/<tipo>`, com o tipo da tabela 0203 (MR, VN) ou `location`. Autoridade sem URI configurado manda a mensagem para a DLQ, em vez de inventar um system. As autoridades do projeto são sintéticas, em `hospital-sintetico.example` (domínio reservado, RFC 2606).

**Sem CX.4** (comum no PV1-19), a autoridade é a instituição remetente, MSH-4. A chave de paciente da inbox usa a mesma regra, para as duas formas caírem na mesma fila (ADR 0003).

**Busca por identificador:** `\`, `|`, `$` e `,` dentro do system ou do valor são escapados como manda a busca do FHIR (R4, search.html#escaping), no GET e no PUT condicional. Sem isso, `PAC,0001` seria lido como "PAC ou 0001".

## Locations
O mapa PL → Location (https://hl7.org/fhir/uv/v2mappings/ConceptMap-datatype-pl-to-location.html) cria uma Location por componente presente, encadeada por `partOf` do mais detalhado para o menos (leito → quarto → ponto de cuidado → instituição), e o Encounter aponta para a mais detalhada. O projeto segue isso, com duas diferenças:
- **Identificador é o caminho** (`HOSP/UTI/01/A`), não o valor do componente: o quarto "01" de outra unidade é outro quarto. O guia mapeia cada componente pelo HD → Identifier, sem dizer como evitar essa colisão. Cada nível tem posição fixa (instituição/ponto de cuidado/quarto/leito), mesmo vazio, e cada valor é escapado: o leito 01 sem quarto (`HOSP/UTI//01`) não é o quarto 01 (`HOSP/UTI/01`), e uma `/` dentro de um valor vira `%2F`.
- **Location.name** recebe o valor do componente, para o painel de leitos ter o que mostrar. O guia não tem linha para `name`.
- O ponto de cuidado (PL.1) fica sem `physicalType`: o guia indica uma extensão ainda não definida ("extension??-poc").
- Prédio e andar (PL.7, PL.8) ainda não são lidos.

## Fora por enquanto
- XPN.7 → `HumanName.use`: a tabela 0200 → name-use não foi conferida.
- PID-2, PID-4, CX.2/CX.3 (dígito verificador), CX.7/CX.8 (validade).
