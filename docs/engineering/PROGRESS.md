# Progresso e retomada

## Concluído

- Origem 2.1 localizada e preservada, baseline local versionada e 87 testes originais aprovados.
- Repositório público criado com autorização explícita do usuário.
- CA 0.6.1 disponível por MCP/CLI; documentos reais não foram enviados ao servidor.
- Pesquisa primária de 16 referências e roteiro 2.2–3.0 reconciliado com o código.
- Catálogo, fila/checkpoint, hashes seletivos, confirmação de duplicatas e UI paginada implementados.
- Testes de retomada, colisão, escopos, preservação de metadados antigos, backup e limites adicionados.

## Verificações concluídas

- 108 testes aprovados no pacote novamente extraído do Git, incluindo OCR real neste computador, em 26,835 s. Nenhum teste ignorado nessa execução.
- Fixtures físicas com 1.000, 10.000 e 100.000 arquivos; ensaio separado com 1.000.000 de registros SQLite.
- Revisão visual da demonstração: inventário e confirmação de duplicatas funcionaram, sem executar lotes em acervo real.
- Em 100 mil arquivos, RAM da varredura de 123,5 para 30,9 MiB; primeira leitura mais lenta, de 21,789 para 41,814 s. Limites publicados em `BENCHMARKS.md`.
- CLI exercitada de ponta a ponta em fixture fictícia: indexação seletiva, busca, confirmação de duas cópias em um grupo e exportação JSON.
- Falhas descobertas na validação foram corrigidas: URI SQLite no Python 3.10 e finalização Tcl durante trabalho em segundo plano. Não se ocultou a execução que falhou.

## Publicação e CI

- Código publicado em [raniel-mattos/organizador-documental-mattos](https://github.com/raniel-mattos/organizador-documental-mattos), branch `principal`, com histórico público revisado e separado da baseline privada.
- [CI das correções](https://github.com/raniel-mattos/organizador-documental-mattos/actions/runs/46420577730) aprovada no Python 3.10 e 3.14, commit `a10af11`. Cada ambiente descobriu 108 testes; três testes reais de OCR foram explicitamente ignorados onde não havia Tesseract. Localmente os 108 passaram, incluindo OCR.
- A primeira execução de CI falhou no Python 3.10 e foi mantida como histórico. A causa e a correção estão na ADR-007. O pacote final é gerado a partir do Git e acompanhado de SHA-256.

## Pendente

- Demais itens abertos de `ROADMAP.md`, especialmente Drive API/OAuth, índice persistente de texto e homologação em rede/TB.
- Licença do código próprio: decisão do titular antes de distribuição comercial ou concessão ampla de direitos.

## Bloqueios

Nenhum bloqueio para o núcleo local. Integrações de conta não foram exercitadas e não devem ser descritas como homologadas. Custos, novos acessos e implantação continuam dependendo de autorização específica.

## Comandos de retomada

Depois de clonar o repositório público, execute na sua raiz:

```powershell
git switch principal
python -m unittest discover -v
python benchmarks/medir_catalogo.py --tamanhos 1000 10000 100000 --registros 1000000
python organizador_documental.py --demo-auto
```

Na cópia de desenvolvimento local original, a branch isolada continua sendo `feat/odm-2.2-seguranca-catalogo`. O histórico dessa importação é privado e não é o histórico enviado ao GitHub.

Esta unidade 2.2.0a1 está entregue. O roteiro completo 2.2–3.0 permanece em andamento: não foi declarado concluído.

Próxima unidade: Google Drive API Standard, começando por autenticação de menor privilégio e leitura paginada somente de metadados, com testes de contrato offline. Acesso a uma conta real só depois da autorização apropriada; ações de documentos continuam desligadas por padrão.
