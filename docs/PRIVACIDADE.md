# Privacidade no PC compartilhado do laboratório

O PolyCalc roda só no computador onde foi aberto: o servidor aceita pedidos apenas do próprio computador
(`127.0.0.1`) e da própria página (ADR-003). Ele só se conecta a serviços de fora quando você pede ou liga:
o cluster, a caixa de e-mail do vigia, a busca de atualização e a segunda opinião da IA (`docs/DIAGNOSTICO.md`).

## O que fica separado entre pesquisadores

- **Entrada com nome e senha.** A senha é guardada só como resumo (`scrypt`), nunca em texto.
- **Sessão expira** depois de 8 horas sem uso (`POLYCALC_SESSION_IDLE`) e termina ao clicar em *Sair* ou ao fechar
  o PolyCalc.
- **Senhas erradas:** depois de 5 seguidas com o mesmo nome, esse nome fica bloqueado por 5 minutos.
- **Projetos privados** só aparecem para o dono. Projetos do tipo *laboratório* aparecem para todos.
- **Senha do cluster** (ou a frase da chave SSH) fica só na memória, nunca em disco, e é apagada ao sair, quando a
  sessão expira ou ao fechar o PolyCalc.
- **Rascunho do pipeline** é guardado no navegador separado por pesquisador.

## O que **não** fica separado

Todos que usam a mesma conta do computador usam a mesma pasta de dados. Quem tem acesso a essa conta, ou ao disco,
consegue ler os arquivos diretamente, sem passar pela senha do PolyCalc:

- o banco (`polycalc.sqlite3`), com todos os projetos, inclusive os privados;
- as pastas `files/`, `pipelines/` e `exports/`;
- `credentials.json` (hosts, usuários e caminhos de chave dos perfis de cluster; sem senhas);
- os logs, que não guardam segredos, mas mostram nomes de arquivos e de cálculos.

O navegador da conta compartilhada também guarda o nome do último pesquisador que entrou, o tema escolhido e os
rascunhos do pipeline. As respostas da API não ficam no cache do navegador.

**Ou seja:** a separação entre pesquisadores vale dentro do PolyCalc. Para dados que outros não podem ver,
use uma conta própria no computador (cada conta com sua pasta de dados) ou guarde-os fora do PC compartilhado.

## Boas práticas

- Clique em *Sair* ao terminar, principalmente se desbloqueou um perfil de cluster.
- Não deixe o navegador salvar a sua senha do PolyCalc na conta compartilhada.
- Use uma chave SSH com frase-senha. Uma chave sem frase, guardada na conta compartilhada, fica usável por
  qualquer pessoa daquela conta.
- Faça backup da pasta de dados ([`docs/BACKUP.md`](BACKUP.md)) e guarde a cópia num lugar de acesso restrito: ela
  contém tudo, inclusive os projetos privados.
