"""PolyCalc — Suíte de Modelagem Computacional de Polímeros.

O pacote é organizado em camadas:

- ``polycalc.chem``         núcleo químico (SMILES, unidade repetitiva, oligômeros, identidade)
- ``polycalc.descriptors``  descritores RDKit e Mordred
- ``polycalc.parsers``      leitura de saídas xTB, sTDA, ORCA (DFT) e TD-DFT
- ``polycalc.modules``      catálogo de módulos computacionais e dependências
- ``polycalc.runners``      execução de tarefas (local; futuros: servidor/cluster)
- ``polycalc.db``           modelo de dados com rastreabilidade
- ``polycalc.services``     regras de negócio usadas pela API e pela CLI
- ``polycalc.api``          API HTTP (FastAPI) + interface web
"""

__version__ = "1.0.1"
