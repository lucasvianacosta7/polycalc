# Instalador stand-alone do PolyCalc (macOS e Linux)

Um instalador por sistema traz a camada runtime que o PolyCalc usa, sem pedir conda, pip nem internet ao
pesquisador. Ele é gerado com o `constructor` do conda (receita em `installer/construct.yaml`). O código do PolyCalc
não vai no instalador: chega pelo repositório, por tag assinada (`polycalc setup`, ver
[`ATUALIZACAO-LAB.md`](ATUALIZACAO-LAB.md)).

## O que vai junto

| Componente | Linux | macOS | Observação |
|---|---|---|---|
| Python 3.11, RDKit 2025.09.3, Mordred, pandas, numpy | ✓ | ✓ | versões fixas (InChIKey e SMILES canônicos dependem da versão do RDKit) |
| Open Babel (campo de força GAFF) | ✓ | ✓ | conda-forge |
| Visualizador 2D e 3D das moléculas | ✓ | ✓ | dentro do próprio PolyCalc; o `.xyz` baixado abre no Avogadro |
| xTB 6.7.1 | ✓ | ✓ | conda-forge |
| DFTB+ | — | — | não convive com o xTB 6.7.1 no mesmo ambiente (versões incompatíveis da biblioteca tblite); a etapa é opcional e roda no cluster |
| sTDA (xtb4stda + stda) | opcional | — | não está no conda-forge; só há executável oficial para Linux (ver abaixo) |
| ORCA | — | — | **não pode ir junto**: licença acadêmica com cadastro individual |

O PolyCalc procura primeiro os programas que vieram no instalador (versão fixa: o mesmo cálculo dá o mesmo resultado
em qualquer máquina), depois o PATH. Um caminho escolhido em **Ambiente → Programas** sempre vale.

## ORCA

Cada usuário baixa o ORCA 6 em https://orcaforum.kofo.mpg.de (cadastro acadêmico) e informa o caminho do executável
em **Ambiente → Programas**. O PolyCalc confere se é o ORCA de química (a pasta precisa ter `orca_scf`).

## sTDA no Linux

Os executáveis `xtb4stda` e `stda` (grimme-lab/stda, LGPL) e os parâmetros `.param_stda1.xtb` e `.param_stda2.xtb`
podem ir dentro do instalador do Linux: copie os quatro arquivos para `installer/stda-bin/` antes do build. O
PolyCalc aponta o `XTB4STDAHOME` para eles sozinho.

## Gerar o instalador

Em cada sistema (Linux e macOS), com o conda instalado:

```bash
conda install -n base -c conda-forge constructor
```

```bash
bash installer/build.sh
```

O resultado fica em `installer/dist/` (fora do git): `PolyCalc-<versão>-<sistema>.sh`. Instale com
`bash PolyCalc-<versão>-<sistema>.sh -b -p ~/PolyCalc/runtime` (sem senha de administrador).

## Primeira conexão ao cluster

Num computador compartilhado, prefira não usar chave SSH: o PolyCalc pede a senha do cluster na hora de enviar e a guarda só na
memória enquanto o app estiver aberto. Uma vez por computador, confirme a chave do servidor pelo terminal:

```bash
ssh -p PORTA seu_usuario@endereco_do_cluster
```

Use a mesma porta e o mesmo endereço do perfil do cluster no PolyCalc.

Confira a impressão digital com quem administra o cluster, responda `yes` e saia (`exit`). A partir daí o PolyCalc
reconhece o servidor. Se a chave mudar um dia, ele recusa a conexão e não envia a senha: confirme com a
administração antes de mexer no `~/.ssh/known_hosts`.

Se o PolyCalc for fechado ou o computador reiniciar, a senha some e a consulta automática da fila para até você
digitá-la de novo (Ambiente → perfis → desbloquear).

## Situação (2026-11-30, versão 1.0.1)

| Sistema | Instalador | Testado |
|---|---|---|
| macOS (Apple Silicon) | `.sh` | ver o relatório da versão; o build do runtime com o layout `~/PolyCalc` ainda precisa de uma rodada completa |
| macOS (Intel) | — | precisa ser gerado num Mac Intel |
| Linux x86_64 | — | precisa ser gerado e testado num Linux |

No conda-forge, DFTB+ e xTB 6.7.1 pedem versões incompatíveis da biblioteca tblite; por isso o DFTB+ ficou de fora.
