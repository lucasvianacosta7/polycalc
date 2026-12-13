"""Constantes físicas e fatores de conversão do PolyCalc: um só lugar, com a fonte declarada.

Todo o código importa daqui; não há cópia do valor em outro módulo (o teste ``test_constantes_unicas`` procura).
O JavaScript da interface não importa Python: ``web/assets/analysis.js`` tem o mesmo ``HC_EV_NM`` e o teste confere
que é o mesmo valor.

Fonte: CODATA 2018, valores recomendados das constantes físicas fundamentais (E. Tiesinga, P. J. Mohr,
D. B. Newell e B. N. Taylor, *Rev. Mod. Phys.* 93, 025010 (2021); https://physics.nist.gov/cuu/Constants/).
Desde a redefinição do SI de 2019, h, c, e, N_A e k_B são exatos; o raio de Bohr e a energia de Hartree são medidos.

| Constante | Valor | Origem |
|---|---|---|
| raio de Bohr a₀ | 0,529177210903 Å | CODATA 2018 (incerteza 8,0 × 10⁻¹¹ Å) |
| energia de Hartree E_h | 4,3597447222071 × 10⁻¹⁸ J | CODATA 2018 |
| h, c, e, N_A, k_B | exatos | SI de 2019 |
| caloria termoquímica | 4,184 J | exata, por definição |

Os fatores derivados (E_h em eV e em kcal/mol, eV em kcal/mol, hc em eV·nm, R em kcal/(mol·K)) são calculados abaixo a partir desses
valores, não digitados. A troca para o CODATA 2022 muda o raio de Bohr no 10º algarismo (0,529177210544 Å): menos de
10⁻⁸ Å numa coordenada de 50 Å, muito abaixo das 6 casas (10⁻⁶ Å) com que o ORCA imprime a geometria. Por isso uma
saída escrita com outra edição do CODATA casa com a mesma geometria (ver ``pipeline.geometry_match``).
"""

from __future__ import annotations

# Exatas (SI de 2019)
PLANCK_J_S = 6.62607015e-34
SPEED_OF_LIGHT_M_S = 299792458.0
ELEMENTARY_CHARGE_C = 1.602176634e-19
AVOGADRO_PER_MOL = 6.02214076e23
BOLTZMANN_J_K = 1.380649e-23
THERMOCHEMICAL_CALORIE_J = 4.184

# Medidas (CODATA 2018)
BOHR_RADIUS_ANGSTROM = 0.529177210903
HARTREE_J = 4.3597447222071e-18

# Derivadas
BOHR_TO_ANGSTROM = BOHR_RADIUS_ANGSTROM
ANGSTROM_TO_BOHR = 1.0 / BOHR_RADIUS_ANGSTROM
HARTREE_TO_EV = HARTREE_J / ELEMENTARY_CHARGE_C                                         # 27,211386245988 eV
HARTREE_TO_KCAL_MOL = HARTREE_J * AVOGADRO_PER_MOL / (1000.0 * THERMOCHEMICAL_CALORIE_J)  # 627,509474063 kcal/mol
EV_TO_KCAL_MOL = ELEMENTARY_CHARGE_C * AVOGADRO_PER_MOL / (1000.0 * THERMOCHEMICAL_CALORIE_J)  # 23,0605478306 kcal/mol
GAS_CONSTANT_KCAL_MOL_K = BOLTZMANN_J_K * AVOGADRO_PER_MOL / (1000.0 * THERMOCHEMICAL_CALORIE_J)  # 1,98720425864e-3
HC_EV_NM = PLANCK_J_S * SPEED_OF_LIGHT_M_S / ELEMENTARY_CHARGE_C * 1e9                  # 1239,84198433 eV·nm

SOURCE = "CODATA 2018 (Tiesinga et al., Rev. Mod. Phys. 93, 025010, 2021) e SI de 2019"
