# Instalar e atualizar o PolyCalc por versões assinadas (macOS e Linux)

O instalador traz só a **camada runtime** (Python, RDKit, Mordred, xTB, git, ssh-keygen). O **código** do PolyCalc
vem do repositório, por **tag anotada e assinada** pela chave SSH de quem mantém o programa. O computador só aceita
uma versão se a assinatura conferir com a chave pública gravada nele. Não é preciso conta, chave de acesso nem senha
para buscar o código: o repositório é público e a confiança vem da assinatura.

Windows não é suportado nesta versão.

## 1. Quem mantém o programa (uma vez)

### 1.1 Chave de assinatura, com senha

Crie uma chave SSH **só para assinar versões**, separada da chave de acesso ao GitHub, com senha forte:

```bash
ssh-keygen -t ed25519 -C "polycalc-assinatura" -f ~/.ssh/polycalc_signing_ed25519
```

No clone do repositório, configure o git para assinar tags com ela:

```bash
git config gpg.format ssh
git config user.signingkey ~/.ssh/polycalc_signing_ed25519.pub
```

Opcional: cadastre a chave pública no GitHub como **Signing Key** (Settings → SSH and GPG keys) para a tag aparecer
como verificada na página. O PolyCalc não depende disso: ele confere a assinatura com o arquivo local do passo 2.3.

### 1.2 Auditoria antes de cada envio

```bash
python installer/audit_release.py --private-rules /caminho/fora/do/git/regras.json --install-hook
python installer/audit_release.py --private-rules /caminho/fora/do/git/regras.json --tree
```

O hook bloqueia o envio de pacotes de padrões, snapshots `*_golden.json`, arquivos de dados ou resultados,
chaves e segredos. Sem o arquivo de regras privadas, `--tree`, `--pre-push` e `--install-hook` se recusam a rodar.

### 1.3 Publicar uma versão

```bash
git tag -s v1.0.1 -m "PolyCalc v1.0.1"
git verify-tag v1.0.1
git push origin v1.0.1
```

A tag precisa ser **anotada e assinada**, no formato `vMAJOR.MINOR.PATCH`. Uma tag publicada nunca é movida nem
apagada: para corrigir, publique a próxima versão.

## 2. Cada computador que usa o PolyCalc (uma vez)

1. Use uma conta do sistema dedicada ao PolyCalc, sem permissão de administrador.
2. Gere o instalador runtime **no mesmo sistema** (Linux x86_64 ou macOS), com o conda instalado. O runtime leva
   `lab_git.py` e o supervisor, que decidem o que é confiável: gere-o **só a partir de uma tag verificada**. Com a
   chave pública de quem mantém o programa (impressão digital já conferida, passo 3):

   ```bash
   git clone https://github.com/<dono>/polycalc.git && cd polycalc
   printf 'polycalc-assinatura namespaces="git" %s\n' "$(cat polycalc_signing_ed25519.pub)" > /tmp/allowed_signers
   git -c gpg.format=ssh -c gpg.minTrustLevel=fully -c gpg.ssh.allowedSignersFile=/tmp/allowed_signers verify-tag v1.0.1
   git checkout --detach v1.0.1
   conda install -n base -c conda-forge constructor
   bash installer/build.sh
   ```

   Se o `verify-tag` não disser `Good "git" signature` com o nome `polycalc-assinatura`, pare. Depois instale, sem
   senha de administrador nem internet:

   ```bash
   bash installer/dist/PolyCalc-<versão>-<sistema>.sh -b -p ~/PolyCalc/runtime
   ```

3. Grave a chave **pública** de assinatura de quem mantém o programa, fora do repositório e com permissão 600:

   ```bash
   mkdir -p ~/PolyCalc/trust && chmod 700 ~/PolyCalc/trust
   printf 'polycalc-assinatura namespaces="git" %s\n' "$(cat polycalc_signing_ed25519.pub)" > ~/PolyCalc/trust/allowed_signers
   chmod 600 ~/PolyCalc/trust/allowed_signers
   ```

   Confira a impressão digital (`ssh-keygen -lf polycalc_signing_ed25519.pub`) com quem mantém o programa por um
   canal confiável antes de gravar.

4. Baixe a versão mais nova (busca só tags `v*`, confere a assinatura e aponta `~/PolyCalc/current`):

   ```bash
   ~/PolyCalc/bin/polycalc setup https://github.com/<dono>/polycalc.git
   ```

   O endereço precisa ser `https://…` ou `git@host:…`; `http://`, `git://` e outros transportes são recusados.

## 3. Padrões de um grupo (opcional, fora do git)

O código traz só padrões neutros. Para usar os padrões do seu grupo, leve o arquivo JSON ao computador (pen drive
ou `scp`) e instale:

```bash
~/PolyCalc/bin/polycalc presets install /caminho/do/presets.json
```

Sem esse arquivo, o PolyCalc abre normalmente com padrões neutros.

### Escala de referência dos HOMO/LUMO experimentais (opcional)

HOMO e LUMO medidos por eletroquímica dependem do nível que cada fonte adotou para o par de referência contra o
vácuo. No CSV experimental (importado na aba **Cálculo × experimento** da Análise), cada linha pode trazer duas colunas
opcionais: `escala_referencia` (rótulo da escala da fonte) e `ref_vs_vacuo_eV` (nível do par de referência contra o
vácuo adotado pela fonte, em eV, negativo; o sinal pode ser hífen ou “−”). Uma referência que não é número
negativo é ignorada e listada no relatório da importação. Só o nome inteiro da coluna conta: uma coluna de
propriedade que cita a escala no nome (ex.: “HOMO (eV escala X)”) continua sendo a propriedade.

Sem mais nada, nenhum valor é convertido: as telas de comparação só avisam quando juntam escalas diferentes ou
valores sem escala. Para converter, o pacote de padrões pode ter uma escala-alvo:

```text
"experimental_target_scale": {"escala_referencia": "<rótulo>", "ref_vs_vacuo_eV": <número negativo>}
```

Com ela, cada HOMO/LUMO absoluto cuja fonte informou `ref_vs_vacuo_eV` passa para a escala-alvo por
`E_alvo = E_fonte + (ref_alvo − ref_fonte)`. Gaps (Eg) e diferenças LUMO − HOMO da mesma fonte não mudam, e uma
fonte sem referência nunca é convertida. O código não traz nenhum valor de escala: a escolha é do grupo.

## 4. Atualizar e voltar de versão no dia a dia

1. Marque quem mantém o programa neste computador (uma vez):

   ```bash
   ~/PolyCalc/bin/polycalc user maintainer "NOME"
   ```

2. Abra com `~/PolyCalc/bin/polycalc --open` (no Linux, também pelo atalho **PolyCalc** do menu).
3. Na tela **Ambiente → Atualizações**:
   - **Verificar** busca apenas `refs/tags/v*` e recusa tag sem assinatura confiável, tag leve, renomeada ou movida,
     histórico que não continua a versão ativa e versão que pede um runtime mais novo (`min_runtime`).
   - **Atualizar** prepara a versão em `~/PolyCalc/versions/vX.Y.Z/`, grava o pedido e reinicia pelo supervisor, com
     backup automático do banco SQLite. Se `/api/health` não responder saudável em 30 s, o supervisor volta o código
     e o banco.
   - **Voltar** retorna à versão anterior (pede confirmação explícita se o banco foi migrado pela versão atual e
     nunca avança para uma versão mais nova).

Nada é apagado: versões antigas, pedidos e backups ficam no disco.

## 5. Trocar a chave de assinatura (perda ou suspeita de vazamento)

1. Quem mantém o programa gera uma chave nova (passo 1.1) e avisa cada computador por um canal confiável, com a
   impressão digital nova.
2. Em cada computador, substitua a linha de `~/PolyCalc/trust/allowed_signers` pela chave nova (permissão 600). A
   partir daí, tags assinadas pela chave antiga são recusadas.
3. Se a chave antiga vazou, não confie em tags publicadas depois da data provável do vazamento: confira com quem
   mantém o programa qual é a última versão boa antes de atualizar.
4. Se a chave foi cadastrada no GitHub como Signing Key, remova a antiga lá.

## Clone para desenvolvimento

Num clone do git (sem o instalador), a tela de atualizações usa `git pull --ff-only` do ramo que o clone segue e
**não confere assinatura**: confia no GitHub. Use esse modo só para desenvolver; computadores de uso diário usam o
modo instalado, por tag assinada.
