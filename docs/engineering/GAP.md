# Lacunas e prioridades

## O que a análise do código mostrou

| Prioridade | Situação anterior | Tratamento nesta unidade | Limite restante |
|---|---|---|---|
| P0 | Movimentos já exigiam simulação, hashes, autorização e histórico | Preservados e cobertos pela regressão; proteção adicional de pastas do sistema/instalação | Não há isolamento contra um processo hostil que modifique caminhos simultaneamente |
| P0 | Inventário com erro podia ser confundido com uma visão completa | Estado parcial explícito e retenção de entradas antigas; só limpar cache ausente após leitura íntegra | Um inventário não é um snapshot atômico de todo o sistema de arquivos |
| P0 | SHA-256 agrupava conteúdo sem confirmação independente | Confirmar bytes, inclusive sob colisão simulada; sem exclusão automática | Confirmação vale para a leitura; operação futura precisa revalidar |
| P0 | Exportador CSV copiava todas as linhas para uma lista | Exportação em fluxo, neutralização de fórmulas e publicação do arquivo ao concluir | Comparar dois inventários JSON pela função antiga ainda carrega ambos na memória |
| P1 | `inventory` montava uma lista e a UI inseria todos os itens no Treeview | Catálogo SQLite, fila persistente, lotes e páginas de 500 linhas | O inventário antigo permanece como API de compatibilidade, sem promessa de escala |
| P1 | Fechar/reabrir perdia o inventário | Reabertura do catálogo sem percorrer o acervo | Não há monitor USN/MFT; atualizar ainda enumera metadados |
| P1 | Hash opcional lia todos os arquivos | Modo seletivo, cache por identidade/alteração e até oito leitores | Alterações de metadados podem provocar novo hash mesmo sem alteração do conteúdo |
| P1 | Somente Drive para computador, sem API | Contrato de conector local separado e pesquisa da API oficial | OAuth/Drive API Standard ainda pendente; nenhum acesso de conta foi solicitado |
| P2 | Busca por conteúdo podia produzir listas/avisos sem limite | Prévia limitada e cancelável, com aviso de cobertura parcial | Índice persistente do texto e páginas de resultados de conteúdo ficam pendentes |
| P2 | Cancelamento não disponível | Pausa cooperativa de leitura e retomada de inventário | Uma leitura bloqueada pelo sistema/provedor pode demorar para retornar |
| P3 | OCR local já implementado na 2.1 | Preservado, com testes reais nas fixtures | Sem classificação, similaridade, inferência de proprietário ou IA local nesta unidade |
| P4 | Sem repositório público e documentação de evolução | Repositório público, documentação PT-BR e revisão antes da publicação | Licença do código próprio e distribuição comercial ainda precisam de decisão do titular |

## Integridade e isolamento

O SQLite é cache de observação. O núcleo transacional continua calculando suas próprias identidades e conferindo o lote sob bloqueio. Cache, resultado de busca e indicação de duplicata não servem como aprovação. Não foi adicionado copy/delete entre volumes, exclusão recursiva de documentos, limpeza automática ou sincronização de exclusões.
