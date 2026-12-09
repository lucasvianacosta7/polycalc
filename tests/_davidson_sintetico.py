"""Saídas SINTÉTICAS do Davidson do ORCA para os testes de ``andamento-tddft``.

Números inventados no formato das linhas do ORCA 6.1. Ficam como texto aqui, e não como arquivos ``.out``,
porque a auditoria de publicação barra arquivos de saída de cálculo no repositório; os testes gravam cada uma
em ``tmp_path`` quando precisam de um arquivo.
"""

from __future__ import annotations

SAIDAS: dict[str, str] = {}

SAIDAS["tda_reconstrucao.out"] = """\
Saída SINTÉTICA para testes do PolyCalc: números inventados, no formato do ORCA 6.1.

------------------------------------------------------------------------------
                        ORCA TD-DFT/TDA CALCULATION
------------------------------------------------------------------------------

Solver                         ... FN-2001
Tamm-Dancoff approximation     ... operative
Generation of triplets         ... off

------------------------
DAVIDSON-DIAGONALIZATION
------------------------

Dimension of the eigenvalue problem            ...  48213
Number of roots to be determined               ...     20
Maximum size of the expansion space            ...    200
Maximum number of iterations                   ...    100
Convergence tolerance for the residual         ...    2.500e-07
Convergence tolerance for the energies         ...    2.500e-07
Orthogonality tolerance                        ...    1.000e-14
Level Shift                                    ...    0.000e+00
Constructing the preconditioner                ... o.k.
Building the initial guess                     ... o.k.
Number of trial vectors determined             ...    200


                       ****Iteration    0****
   Time for iteration     :  TOTAL=213.7 TRAFO=1.4 RIJ=10.2 COSX=150.9 XC=48.3
   Size of expansion space: 60
   Lowest Energy          :     0.131204518832
   Maximum Energy change  :     0.221347865201 (vector 17)
   Maximum residual norm  :     0.012345678901

                       ****Iteration    1****
   Time for iteration     :  TOTAL=88.9 TRAFO=0.6 RIJ=4.1 COSX=66.0 XC=18.0
   Size of expansion space: 80
   Lowest Energy          :     0.118833904417
   Maximum Energy change  :     0.013218540776 (vector 3)
   Maximum residual norm  :     0.004128093316

                       ****Iteration    2****
   Time for iteration     :  TOTAL=86.2 TRAFO=0.5 RIJ=4.0 COSX=63.7 XC=17.9
   Size of expansion space: 100
   Lowest Energy          :     0.117962204183
   Maximum Energy change  :     0.002140087655 (vector 12)
   Maximum residual norm  :     0.001502264480

                       ****Iteration    3****
   Time for iteration     :  TOTAL=85.7 TRAFO=0.5 RIJ=4.0 COSX=63.4 XC=17.8
   Size of expansion space: 120
   Lowest Energy          :     0.117880517940
   Maximum Energy change  :     0.000813326190 (vector 12)
   Maximum residual norm  :     0.000417900214

                       ****Iteration    4****
   Time for iteration     :  TOTAL=84.9 TRAFO=0.5 RIJ=3.9 COSX=62.9 XC=17.6
   Size of expansion space: 140
   Lowest Energy          :     0.117879034572
   Maximum Energy change  :     0.000290871045 (vector 5)
   Maximum residual norm  :     0.000103355712

                       ****Iteration    5****
   Time for iteration     :  TOTAL=85.3 TRAFO=0.5 RIJ=4.0 COSX=63.1 XC=17.7
   Size of expansion space: 160
   Lowest Energy          :     0.117878990311
   Maximum Energy change  :     0.000141266003 (vector 5)
   Maximum residual norm  :     0.000041628907

                       ****Iteration    6****
   Time for iteration     :  TOTAL=84.6 TRAFO=0.5 RIJ=3.9 COSX=62.6 XC=17.6
   Size of expansion space: 180
   Lowest Energy          :     0.117878988870
   Maximum Energy change  :     0.000062093517 (vector 8)
   Maximum residual norm  :     0.000019874026

                       ****Iteration    7****
   Time for iteration     :  TOTAL=85.0 TRAFO=0.5 RIJ=4.0 COSX=62.9 XC=17.6
   Size of expansion space: 200
   Lowest Energy          :     0.117878988852
   Maximum Energy change  :     0.000030511284 (vector 8)
   Maximum residual norm  :     0.000009312475
   Rebuilding the expansion space

                       ****Iteration    8****
   Time for iteration     :  TOTAL=151.8 TRAFO=0.9 RIJ=7.2 COSX=112.3 XC=31.4
   Size of expansion space: 40
   Lowest Energy          :     0.117878988851
   Maximum Energy change  :     0.000011077349 (vector 8)
   Maximum residual norm  :     0.000002640918

                       ****Iteration    9****
   Time for iteration     :  TOTAL=87.4 TRAFO=0.5 RIJ=4.1 COSX=64.6 XC=18.2
   Size of expansion space: 60
   Lowest Energy          :     0.117878988851
   Maximum Energy change  :     0.000004281005 (vector 14)
   Maximum residual norm  :     0.000000951733

                       ****Iteration   10****
   Time for iteration     :  TOTAL=86.1 TRAFO=0.5 RIJ=4.0 COSX=63.8 XC=17.8
   Size of expansion space: 79
   Lowest Energy          :     0.117878988851
   Maximum Energy change  :     0.000001094726 (vector 14)
   Maximum residual norm  :     0.000000283340

                       ****Iteration   11****
   Time for iteration     :  TOTAL=70.3 TRAFO=0.4 RIJ=3.2 COSX=52.0 XC=14.7
   Size of expansion space: 18
   Lowest Energy          :     0.117878988851
   Maximum Energy change  :     0.000000211958 (vector 14)
   Maximum residual norm  :     0.000000094407

      *** CONVERGENCE OF RESIDUAL NORM REACHED ***

Storing the converged CI vectors               ... calc.cis1

                 *** DAVIDSON DONE ***

Total time for solving the CIS problem:  1219.683sec


Timings for individual modules:

Sum of individual times          ...     1975.208 sec (=  32.920 min)
Startup calculation              ...       11.208 sec (=   0.187 min)   0.6 %
SCF iterations                   ...      733.915 sec (=  12.232 min)  37.2 %
Property integrals               ...        0.912 sec (=   0.015 min)   0.0 %
Property calculations            ...        0.602 sec (=   0.010 min)   0.0 %
CIS module                       ...     1228.571 sec (=  20.476 min)  62.2 %
                             ****ORCA TERMINATED NORMALLY****
TOTAL RUN TIME: 0 days 0 hours 32 minutes 56 seconds 31 msec
"""

SAIDAS["rpa.out"] = """\
Saída SINTÉTICA para testes do PolyCalc: números inventados, no formato do ORCA 6.1.

------------------------------------------------------------------------------
                          ORCA TD-DFT CALCULATION
------------------------------------------------------------------------------

Solver                         ... FN-2001
Tamm-Dancoff approximation     ... deactivated
Generation of triplets         ... off

-------------------
RPA-DIAGONALIZATION
-------------------

Dimension of the (A+B)(A-B) eigenvalue problem ...   6417
Number of roots to be determined               ...      8
Maximum size of the expansion space            ...    300
Convergence tolerance for the residual         ...    2.500e-07
Convergence tolerance for the energies         ...    2.500e-07
Orthogonality tolerance                        ...    1.000e-14
Constructing the preconditioner                ... o.k.
Building the initial guess                     ... o.k.
Number of trial vectors determined             ...    300


                       ****Iteration    0****
   Time for iteration     :  TOTAL=14.6 TRAFO=0.1 RIJ=0.9 COSX=8.1 XC=5.5
   Size of expansion space: 24
   Lowest Energy          :     0.164802917366
   Maximum Energy change  :     0.230915304287 (vector 7)
   Maximum residual norm  :     0.038760421853

                       ****Iteration    1****
   Time for iteration     :  TOTAL=5.2 TRAFO=0.0 RIJ=0.4 COSX=3.1 XC=1.7
   Size of expansion space: 32
   Lowest Energy          :     0.150911884270
   Maximum Energy change  :     0.014870663241 (vector 0)
   Maximum residual norm  :     0.022914488053

                       ****Iteration    2****
   Time for iteration     :  TOTAL=5.1 TRAFO=0.1 RIJ=0.4 COSX=3.0 XC=1.6
   Size of expansion space: 40
   Lowest Energy          :     0.150210317545
   Maximum Energy change  :     0.009804512689 (vector 5)
   Maximum residual norm  :     0.001180672914

                       ****Iteration    3****
   Time for iteration     :  TOTAL=5.0 TRAFO=0.0 RIJ=0.4 COSX=3.0 XC=1.6
   Size of expansion space: 48
   Lowest Energy          :     0.150098466021
   Maximum Energy change  :     0.001225907413 (vector 5)
   Maximum residual norm  :     0.000402188350

                       ****Iteration    4****
   Time for iteration     :  TOTAL=6.7 TRAFO=0.1 RIJ=0.5 COSX=4.0 XC=2.1
   Size of expansion space: 56
   Lowest Energy          :     0.150097021188
   Maximum Energy change  :     0.000087310465 (vector 5)
   Maximum residual norm  :     0.000030954102

                       ****Iteration    5****
   Time for iteration     :  TOTAL=6.6 TRAFO=0.0 RIJ=0.5 COSX=4.0 XC=2.1
   Size of expansion space: 64
   Lowest Energy          :     0.150097017731
   Maximum Energy change  :     0.000009418226 (vector 5)
   Maximum residual norm  :     0.000004577310

                       ****Iteration    6****
   Time for iteration     :  TOTAL=6.5 TRAFO=0.1 RIJ=0.5 COSX=3.9 XC=2.0
   Size of expansion space: 72
   Lowest Energy          :     0.150097017702
   Maximum Energy change  :     0.000001082219 (vector 5)
   Maximum residual norm  :     0.000000468875

                       ****Iteration    7****
   Time for iteration     :  TOTAL=6.5 TRAFO=0.0 RIJ=0.5 COSX=3.9 XC=2.1
   Size of expansion space: 80
   Lowest Energy          :     0.150097017701
   Maximum Energy change  :     0.000000209814 (vector 5)

         *** CONVERGENCE OF ENERGIES REACHED ***

Storing the converged CI vectors               ... calc.cis1

                 *** DAVIDSON DONE ***

Total time for solving the RPA problem:    56.790sec

"""

SAIDAS["tda_tripletos.out"] = """\
Saída SINTÉTICA para testes do PolyCalc: números inventados, no formato do ORCA 6.1.

------------------------------------------------------------------------------
                        ORCA TD-DFT/TDA CALCULATION
------------------------------------------------------------------------------

Solver                         ... FN-2001
Tamm-Dancoff approximation     ... operative
Generation of triplets         ... on

------------------------
DAVIDSON-DIAGONALIZATION
------------------------

Dimension of the eigenvalue problem            ...  48213
Number of roots to be determined               ...     20
Maximum size of the expansion space            ...    200
Maximum number of iterations                   ...    100
Convergence tolerance for the residual         ...    2.500e-07
Convergence tolerance for the energies         ...    2.500e-07
Orthogonality tolerance                        ...    1.000e-14
Level Shift                                    ...    0.000e+00
Constructing the preconditioner                ... o.k.
Building the initial guess                     ... o.k.
Number of trial vectors determined             ...    200



                       ****Iteration    0****
   Time for iteration     :  TOTAL=96.0 TRAFO=0.2 RIJ=2.0 COSX=30.1 XC=6.0
   Size of expansion space: 60
   Lowest Energy          :     0.120000000000
   Maximum Energy change  :     0.090000000000 (vector 2)
   Maximum residual norm  :     0.010000000000

                       ****Iteration    1****
   Time for iteration     :  TOTAL=41.0 TRAFO=0.2 RIJ=2.0 COSX=30.1 XC=6.0
   Size of expansion space: 80
   Lowest Energy          :     0.120000000000
   Maximum Energy change  :     0.002000000000 (vector 2)
   Maximum residual norm  :     0.000100000000

                       ****Iteration    2****
   Time for iteration     :  TOTAL=40.6 TRAFO=0.2 RIJ=2.0 COSX=30.1 XC=6.0
   Size of expansion space: 100
   Lowest Energy          :     0.120000000000
   Maximum Energy change  :     0.000040000000 (vector 2)
   Maximum residual norm  :     0.000001000000

                       ****Iteration    3****
   Time for iteration     :  TOTAL=40.9 TRAFO=0.2 RIJ=2.0 COSX=30.1 XC=6.0
   Size of expansion space: 120
   Lowest Energy          :     0.120000000000
   Maximum Energy change  :     0.000000150000 (vector 2)
   Maximum residual norm  :     0.000000010000

      *** CONVERGENCE OF RESIDUAL NORM REACHED ***

Storing the converged CI vectors               ... calc.cis1

                 *** DAVIDSON DONE ***

Total time for solving the CIS problem:   219.100sec

------------------------------------
TD-DFT/TDA EXCITED STATES (SINGLETS)
------------------------------------

------------------------
DAVIDSON-DIAGONALIZATION
------------------------

Dimension of the eigenvalue problem            ...  48213
Number of roots to be determined               ...     20
Maximum size of the expansion space            ...    200
Maximum number of iterations                   ...    100
Convergence tolerance for the residual         ...    2.500e-07
Convergence tolerance for the energies         ...    2.500e-07
Orthogonality tolerance                        ...    1.000e-14
Level Shift                                    ...    0.000e+00
Constructing the preconditioner                ... o.k.
Building the initial guess                     ... o.k.
Number of trial vectors determined             ...    200



                       ****Iteration    0****
   Time for iteration     :  TOTAL=90.2 TRAFO=0.2 COSX=30.1 XC=6.0
   Size of expansion space: 60
   Lowest Energy          :     0.120000000000
   Maximum Energy change  :     0.090000000000 (vector 2)
   Maximum residual norm  :     0.010000000000

                       ****Iteration    1****
   Time for iteration     :  TOTAL=41.3 TRAFO=0.2 COSX=30.1 XC=6.0
   Size of expansion space: 80
   Lowest Energy          :     0.120000000000
   Maximum Energy change  :     0.002000000000 (vector 2)
   Maximum residual norm  :     0.000100000000

                       ****Iteration    2****
   Time for iteration     :  TOTAL=40.8 TRAFO=0.2 COSX=30.1 XC=6.0
   Size of expansion space: 100
   Lowest Energy          :     0.120000000000
   Maximum Energy change  :     0.000040000000 (vector 2)
   Maximum residual norm  :     0.000001000000

                       ****Iteration    3****
   Time for iteration     :  TOTAL=41.1 TRAFO=0.2 COSX=30.1 XC=6.0
   Size of expansion space: 120
   Lowest Energy          :     0.120000000000
   Maximum Energy change  :     0.000000150000 (vector 2)
   Maximum residual norm  :     0.000000010000

      *** CONVERGENCE OF RESIDUAL NORM REACHED ***

Storing the converged CI vectors               ... calc.cis3

                 *** DAVIDSON DONE ***

------------------------------------
TD-DFT/TDA EXCITED STATES (TRIPLETS)
------------------------------------
"""

SAIDAS["nao_convergiu.out"] = """\
Saída SINTÉTICA para testes do PolyCalc: números inventados, no formato do ORCA 6.1.

------------------------------------------------------------------------------
                        ORCA TD-DFT/TDA CALCULATION
------------------------------------------------------------------------------

Solver                         ... FN-2001
Tamm-Dancoff approximation     ... operative
Generation of triplets         ... off

------------------------
DAVIDSON-DIAGONALIZATION
------------------------

Dimension of the eigenvalue problem            ...  48213
Number of roots to be determined               ...     20
Maximum size of the expansion space            ...    200
Maximum number of iterations                   ...      1
Convergence tolerance for the residual         ...    2.500e-07
Convergence tolerance for the energies         ...    2.500e-07
Orthogonality tolerance                        ...    1.000e-14
Level Shift                                    ...    0.000e+00
Constructing the preconditioner                ... o.k.
Building the initial guess                     ... o.k.
Number of trial vectors determined             ...    200


                       ****Iteration    0****
   Time for iteration     :  TOTAL=118.7 TRAFO=1.1 RIJ=6.3 COSX=92.4 XC=18.9
   Size of expansion space: 60
   Lowest Energy          :     0.118833904417
   Maximum Energy change  :     0.196402518377 (vector 11)
   Maximum residual norm  :     0.010774289531
                 *** DAVIDSON DONE ***
[file orca_cis/cis_solve_cis.cpp, line 330, Process 0]: CIS/TDA-DFT did not converge! Maybe try raising the number of iterations or use SOLVER= BHP22.
[file orca_cis/cis_solve_cis.cpp, line 330, Process 3]: CIS/TDA-DFT did not converge! Maybe try raising the number of iterations or use SOLVER= BHP22.

ORCA finished by error termination in CIS
"""
