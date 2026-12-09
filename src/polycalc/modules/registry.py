"""Catálogo de módulos computacionais e suas dependências.

Cada módulo declara:

- ``mode``: como o PolyCalc o executa na v1
    * ``compute``  — calculado pela própria aplicação (RDKit, Mordred);
    * ``import``   — a aplicação importa e interpreta saídas já calculadas
                     (xTB, sTDA, DFT, TD-DFT), com rastreabilidade completa;
    * ``planned``  — previsto, ainda não implementado (ML).
- ``requires``: dependências científicas reais, dos fluxos de cálculo usuais
  (ex.: sTDA e TD-DFT usam geometrias otimizadas por xTB ou DFT).
- ``outputs``: propriedades produzidas, com unidade.

A execução de xTB/sTDA/ORCA (geração de entradas e envio local ou ao cluster)
fica no pipeline (``polycalc.pipeline``, ver docs/PIPELINE.md); este registro só
descreve os módulos.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass(frozen=True)
class OutputSpec:
    key: str
    unit: str | None
    label: str


@dataclass(frozen=True)
class ModuleSpec:
    id: str
    name: str
    level: str  # "descritores" | "semiempírico" | "estados excitados" | "DFT" | "futuro"
    mode: str  # "compute" | "import" | "planned"
    summary: str
    explanation: str
    requires: tuple[str, ...] = ()
    requires_note: str = ""
    feature_prefix: str = ""
    outputs: tuple[OutputSpec, ...] = ()
    expected_files: tuple[str, ...] = ()
    reference: str = ""
    caveats: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["requires"] = list(self.requires)
        return data


_XTB_OUT = (
    OutputSpec("HOMO_eV", "eV", "HOMO"),
    OutputSpec("LUMO_eV", "eV", "LUMO"),
    OutputSpec("HOMO_minus_1_eV", "eV", "HOMO−1"),
    OutputSpec("LUMO_plus_1_eV", "eV", "LUMO+1"),
    OutputSpec("dipole_Debye", "Debye", "Momento de dipolo total"),
    *(OutputSpec(f"Q{c}_raw", "a.u.", f"Quadrupolo Q{c} (bruto)") for c in ("xx", "xy", "xz", "yy", "yz", "zz")),
    OutputSpec("IP_eV", "eV", "Potencial de ionização vertical (ΔSCC)"),
    OutputSpec("EA_eV", "eV", "Afinidade eletrônica vertical (ΔSCC)"),
    OutputSpec("fundamental_gap_eV", "eV", "Gap fundamental (IP − EA)"),
    OutputSpec("electronegativity_eV", "eV", "Eletronegatividade χ"),
    OutputSpec("chemical_hardness_eV", "eV", "Dureza química η"),
    OutputSpec("electrophilicity_eV", "eV", "Eletrofilicidade ω"),
    OutputSpec("total_energy_Eh", "Eh", "Energia total"),
    OutputSpec("hl_gap_eV", "eV", "Gap HOMO−LUMO"),
    OutputSpec("fermi_level_eV", "eV", "Nível de Fermi"),
    OutputSpec("max_chain_length_A", "Å", "Comprimento máximo da cadeia"),
)

_SPECTRUM_OUT = (
    OutputSpec("n_states", None, "Número de estados"),
    OutputSpec("lowest_excitation_eV", "eV", "Menor excitação"),
    OutputSpec("lowest_excitation_nm", "nm", "Menor excitação (λ)"),
    OutputSpec("first_allowed_energy_eV", "eV", "1ª transição com f ≥ limiar"),
    OutputSpec("first_allowed_wavelength_nm", "nm", "1ª transição com f ≥ limiar (λ)"),
    OutputSpec("first_allowed_f", None, "Força de oscilador da 1ª transição permitida"),
    OutputSpec("strongest_energy_eV_in_window", "eV", "Transição mais intensa na janela 250–1200 nm"),
    OutputSpec("strongest_wavelength_nm_in_window", "nm", "Transição mais intensa na janela 250–1200 nm (λ)"),
    OutputSpec("strongest_f_in_window", None, "f da transição mais intensa na janela 250–1200 nm"),
)

SCF_GROUND_LABEL = "Energia SCF do estado fundamental (sem as correções somadas após o SCF: dispersão, gCP, SRB)"
# Duas energias, nunca um rótulo só: num TD-DFT a final pode trazer a excitação da raiz seguida.
_TDDFT_ENERGY_OUT = (
    OutputSpec("final_energy_Eh", "Eh",
               "Energia final (FINAL SINGLE POINT ENERGY; pode incluir a excitação da raiz seguida e correções além do SCF)"),
    OutputSpec("scf_ground_energy_Eh", "Eh", SCF_GROUND_LABEL),
)

MODULES: dict[str, ModuleSpec] = {
    m.id: m
    for m in [
        ModuleSpec(
            id="rdkit",
            name="Descritores RDKit",
            level="descritores",
            mode="compute",
            summary="≈217 descritores 2D do RDKit (Descriptors._descList).",
            explanation=(
                "Descritores calculados diretamente a partir da estrutura 2D (topologia, contagens, "
                "propriedades físico-químicas estimadas). Rápidos e sem geometria 3D."
            ),
            feature_prefix="rdk_",
            reference="notebook de origem — bloco 'RDK + Mordred'",
        ),
        ModuleSpec(
            id="mordred",
            name="Descritores Mordred",
            level="descritores",
            mode="compute",
            summary="≈1613 descritores Mordred 2D (ignore_3D=True).",
            explanation=(
                "Conjunto amplo de descritores 2D. Alguns não se aplicam a certas estruturas e ficam "
                "ausentes — o motivo de cada ausência é registrado e nada é removido sem sua escolha."
            ),
            feature_prefix="mordred_",
            reference="notebook de origem — bloco 'RDK + Mordred'",
            caveats=("Pode ser lento para oligômeros grandes (N ≥ 3).",),
        ),
        ModuleSpec(
            id="ff",
            name="Pré-otimização (campo de força)",
            level="geometria",
            mode="compute",
            summary="Geometria 3D (ETKDGv3) + UFF/MMFF94/MMFF94s (RDKit) ou GAFF (Open Babel).",
            explanation="Gera a geometria de partida com todos os H explícitos; executada pelo pipeline.",
            feature_prefix="ff",
            reference="PolyCalc (sem notebook de referência; lacuna L1 da auditoria)",
        ),
        ModuleSpec(
            id="xtb",
            name="GFN2-xTB",
            level="semiempírico",
            mode="import",
            summary="Otimização GFN2-xTB + IP/EA verticais (--vipea).",
            explanation=(
                "Método semiempírico rápido para geometria e propriedades eletrônicas (orbitais de fronteira, "
                "dipolo, quadrupolo, IP/EA). O pipeline roda o xtb (pacote, este computador ou o computador de cálculo) e o PolyCalc "
                "também importa saídas já calculadas."
            ),
            feature_prefix="xtb",
            outputs=_XTB_OUT,
            expected_files=("<nome>_<N>/GFN-XTB2/<nome>_<N>.out", "<nome>_<N>/GFN-XTB2/<nome>_<N>_props.out",
                            "<nome>_<N>/GFN-XTB2/xtbopt.xyz (opcional)"),
            reference="notebooks de origem do xTB",
            caveats=(
                "Com --etemp 300 alguns oligômeros apresentam ocupação fracionária HOMO/LUMO; o PolyCalc sinaliza.",
            ),
        ),
        ModuleSpec(
            id="stda",
            name="sTDA (xtb4stda + stda)",
            level="estados excitados",
            mode="import",
            summary="Espectro de excitações sTDA (DATXY do *_spectrum.dat).",
            explanation=(
                "Aproximação simplificada de Tamm–Dancoff para muitos estados excitados a baixo custo. "
                "Usa geometria otimizada (xTB ou DFT)."
            ),
            requires=("xtb|dft",),
            requires_note="Requer geometria otimizada (prefixo xtbopt_ ou dftopt_ nas pastas de resultado).",
            feature_prefix="stda",
            outputs=_SPECTRUM_OUT,
            expected_files=("xtbopt_<nome>_<N>/*spectrum.dat", "xtbopt_<nome>_<N>/*stda.out (opcional)"),
            reference="notebook de origem do TD-DFT — bloco 02",
            caveats=("A força de oscilador f ≥ 0,01 é um limiar operacional configurável.",),
        ),
        ModuleSpec(
            id="dftb",
            name="DFTB+",
            level="semiempírico",
            mode="compute",
            summary="Tight-binding DFTB+ (molécula ou célula periódica), executado pelo pipeline.",
            explanation="Energia total, nível de Fermi e bordas HOMO/LUMO (band.out).",
            requires=("xtb|ff",),
            feature_prefix="dftb",
            reference="PolyCalc (parser novo, sem notebook de origem)",
        ),
        ModuleSpec(
            id="dft",
            name="DFT (ORCA)",
            level="DFT",
            mode="import",
            summary="Energia final, HOMO/LUMO/gap, tempo e convergência de saídas ORCA.",
            explanation=(
                "Teoria do Funcional da Densidade. Funcional, base e critérios vêm do arquivo de entrada "
                "e são registrados automaticamente a partir do eco da entrada na saída do ORCA."
            ),
            requires=("xtb",),
            requires_note="No fluxo usual, a geometria de partida vem do xTB (xtbopt_*).",
            feature_prefix="dft",
            outputs=(
                OutputSpec("final_energy_Eh", "Eh",
                           "Energia final (FINAL SINGLE POINT ENERGY; pode incluir correções além do SCF, como a dispersão)"),
                OutputSpec("scf_ground_energy_Eh", "Eh", SCF_GROUND_LABEL),
                OutputSpec("HOMO_eV", "eV", "HOMO"),
                OutputSpec("LUMO_eV", "eV", "LUMO"),
                OutputSpec("gap_eV", "eV", "Gap HOMO−LUMO"),
                OutputSpec("walltime_min", "min", "Tempo total"),
            ),
            expected_files=("<pasta>/*.out (saída ORCA)",),
            reference="notebook de origem do ORCA",
            caveats=("Sem protocolo DFT padrão: método e base são escolha do usuário.",),
        ),
        ModuleSpec(
            id="tddft",
            name="TD-DFT (ORCA)",
            level="estados excitados",
            mode="import",
            summary="Tabela de absorção (dipolo elétrico, fosc(D2)) de saídas ORCA TD-DFT.",
            explanation=(
                "DFT dependente do tempo para estados excitados e resposta óptica. Usa a tabela em gauge de "
                "comprimento, sem misturar com a de velocidade."
            ),
            requires=("dft|xtb",),
            requires_note="Geometria otimizada por DFT (dftopt_) ou xTB (xtbopt_).",
            feature_prefix="tddft",
            outputs=_SPECTRUM_OUT + _TDDFT_ENERGY_OUT,
            expected_files=("dftopt_<nome>_<N>/*tddft.out",),
            reference="notebook de origem do TD-DFT — bloco 03",
        ),
        ModuleSpec(
            id="md",
            name="Dinâmica molecular",
            level="semiempírico",
            mode="compute",
            summary="Dinâmica de uma cadeia com o xtb (GFN-FF ou GFN-xTB), executada pelo pipeline.",
            explanation=(
                "Trajetória de uma cadeia isolada, em vácuo ou solvente implícito: número de quadros, tempo simulado "
                "e energia ao longo da trajetória. Várias cadeias em caixa (dinâmica clássica) ficam para depois."
            ),
            requires=("xtb|ff",),
            feature_prefix="md",
            reference="PolyCalc (protocolo novo, sem notebook de origem)",
        ),
        ModuleSpec(
            id="scan",
            name="Varredura torsional do dímero",
            level="semiempírico",
            mode="compute",
            summary="Perfil de energia do diedro entre as unidades do dímero (xtb $constrain/$scan), executado pelo pipeline.",
            explanation=(
                "Decide, por tipo de ligação entre anéis, se a partida das cadeias é anti ou syn (tabela de ligações), "
                "em vez de supor anti em toda ligação. Contatos S···O, S···F e S···N podem favorecer syn."
            ),
            requires=("ff",),
            feature_prefix="scan",
            reference="Diretrizes da rodada de 30/11/2026 (estágio 2b)",
        ),
        ModuleSpec(
            id="ml",
            name="Modelos de ML",
            level="futuro",
            mode="planned",
            summary="Previsão de propriedades optoeletrônicas — fora da v1.",
            explanation=(
                "Dependerá dos modelos treinados, do pré-processamento e das propriedades-alvo. Previsões serão "
                "sempre marcadas como previsões de ML, nunca como cálculo ou experimento."
            ),
        ),
    ]
}


def get_module(module_id: str) -> ModuleSpec:
    try:
        return MODULES[module_id]
    except KeyError as exc:
        raise KeyError(f"Módulo desconhecido: {module_id}") from exc


def list_modules() -> list[dict]:
    return [m.to_dict() for m in MODULES.values()]
