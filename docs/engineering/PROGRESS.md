# Progresso e retomada

## Concluído

- Origem 2.1 localizada e preservada, baseline local versionada e 87 testes originais aprovados.
- Repositório público criado com autorização explícita do usuário.
- CA 0.6.1 disponível por MCP/CLI; documentos reais não foram enviados ao servidor.
- Pesquisa primária de 16 referências e roteiro 2.2–3.0 reconciliado com o código.
- Catálogo, fila/checkpoint, hashes seletivos, confirmação de duplicatas e UI paginada implementados.
- Testes de retomada, colisão, escopos, preservação de metadados antigos, backup e limites adicionados.

## Verificações concluídas

- 104 testes aprovados na regressão local, incluindo OCR real neste computador; última execução integral: 40,067 s. Nenhum teste ignorado nessa execução.
- Fixtures físicas com 1.000, 10.000 e 100.000 arquivos; ensaio separado com 1.000.000 de registros SQLite.
- Revisão visual da demonstração: inventário e confirmação de duplicatas funcionaram, sem executar lotes em acervo real.
- Em 100 mil arquivos, RAM da varredura de 123,5 para 30,9 MiB; primeira leitura mais lenta, de 21,789 para 41,814 s. Limites publicados em `BENCHMARKS.md`.

## Em verificação

- Empacotamento, revisão final do histórico público e execução da CI após publicação.

## Pendente

- Demais itens abertos de `ROADMAP.md`, especialmente Drive API/OAuth, índice persistente de texto e homologação em rede/TB.
- Licença do código próprio: decisão do titular antes de distribuição comercial ou concessão ampla de direitos.

## Bloqueios

Nenhum bloqueio para o núcleo local. Integrações de conta não foram exercitadas e não devem ser descritas como homologadas. Custos, novos acessos e implantação continuam dependendo de autorização específica.

## Comandos de retomada

Na raiz do repositório de desenvolvimento:

```powershell
git switch feat/odm-2.2-seguranca-catalogo
python -m unittest discover -v
python benchmarks/medir_catalogo.py --tamanhos 1000 10000 100000 --registros 1000000
python organizador_documental.py --demo-auto
```

Próxima unidade: endurecer o catálogo com os resultados da revisão e iniciar o contrato de autenticação/leitura somente de metadados da API oficial do Drive, mantendo as ações de documentos desligadas por padrão.
