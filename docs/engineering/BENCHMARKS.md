# Medições reproduzíveis

## Resultado em 30/11/2026

Windows x64, Python 3.14.6 e SQLite 3.50.4. Uma execução por cenário. A tabela considera a etapa de varredura, sem somar a abertura da interface ao tempo ou ao pico de RAM dessa etapa.

| Arquivos fictícios físicos | Anterior: tempo / RAM | Novo: tempo / RAM | Atualização sem mudanças: tempo / RAM |
|---|---|---|---|
| 1.000 | 0,152 s / 27,3 MiB | 0,749 s / 30,6 MiB | 0,358 s / 31,0 MiB |
| 10.000 | 1,376 s / 37,5 MiB | 7,258 s / 31,0 MiB | 2,162 s / 30,8 MiB |
| 100.000 | 21,789 s / 123,5 MiB | 41,814 s / 30,9 MiB | 22,148 s / 36,1 MiB |

Com 100 mil arquivos, o pico de RAM da varredura diminuiu aproximadamente **75%**, mas a primeira leitura ficou aproximadamente **92% mais lenta**. Persistência, abertura de metadados e gravações duráveis têm custo. Não há evidência para anunciar uma aceleração geral da varredura. O lote foi refinado de 256 para 1.024 itens: a repetição de 100 mil arquivos caiu de 63,872 s no ensaio anterior para 22,148 s, porém condições de cache e atividade do sistema impedem atribuir toda a diferença ao ajuste.

A consulta da primeira página de 500 linhas levou 3,59 ms no catálogo de 100 mil arquivos, e a interface com esse catálogo reabriu em 145 ms no ensaio. O pico do processo após abrir a interface foi 52,2 MiB; não é o mesmo número do pico da etapa de varredura. A tabela nunca exibiu mais de 500 linhas.

No ensaio **separado de um milhão de registros**, sem um milhão de arquivos físicos, o banco ocupou 443,5 MiB. A inserção levou 34,589 s, com pico de 37,8 MiB na etapa; a primeira página levou 3,89 ms. Uma busca de substring que percorreu esse banco levou 4,241 s. Essa diferença evidencia o limite atual da busca sem índice de texto.

As medições de 1.000 e 10.000 itens foram repetidas após separar tempo de UI e varredura no medidor. Os números estruturados finais estão em `medicoes.json`. A alta variabilidade do tempo de parede, comparada ao tempo de CPU, recomenda novas repetições controladas antes de definir metas comerciais.

Os números finais desta execução são registrados em `medicoes.json`. Cada cenário roda em um processo novo para separar o pico de memória. CPU usa tempo de processo; RAM usa PeakWorkingSetSize no Windows. Tamanho de banco é medido no arquivo SQLite, após as transações.

O cenário `anterior` chama o inventário 2.1 mantido como função de compatibilidade. `novo` executa o catálogo persistente e `repetido` reenumera os metadados sem alterações. Tempo e RAM da etapa de varredura são separados da abertura da interface. Consultas, escrita de cache, testes de UI e aquecimento do cache do sistema precisam ser considerados ao interpretar os dados.

```powershell
python benchmarks/medir_catalogo.py --tamanhos 1000 10000 100000 --registros 1000000
```

As fixtures são criadas exclusivamente em `work/benchmark_<sessao>/`. Os tamanhos 1.000, 10.000 e 100.000 representam arquivos físicos fictícios. O cenário de 1.000.000 é separado e representa somente registros de metadados no SQLite; não comprova leitura de um milhão de arquivos, desempenho em TB ou rede. As fixtures ficam preservadas para repetição local e não entram no Git.

A carga usa documentos minúsculos e armazenamento local; não representa PDFs grandes, pastas de rede ou placeholders cloud. A segunda execução se beneficia do cache do sistema operacional. São ensaios pontuais, sem intervalo estatístico nem garantia universal de desempenho.

Cancelamento, retomada, falha de permissão, arquivo offline, colisão de hash, mudança com tamanho/data preservados e backup/versão de esquema são verificados separadamente por testes de regressão. O aplicativo não tem uma métrica inventada de perda zero em dados reais: os testes de integridade se limitam às fixtures.
