# Roteiro de evolução

Este roteiro preserva o pedido original e reconcilia o que já existia na 2.1. Itens sem marcação são trabalho futuro, não funções anunciadas como prontas. As versões representam etapas de validação; não são datas de lançamento.

## 2.2 — Base para acervos grandes

- [x] Catálogo persistente local e separado dos documentos.
- [x] Atualização de metadados com invalidação de hashes alterados.
- [x] Fila em disco, checkpoint por lote e retomada após interrupção.
- [x] Paginação de metadados e renderização limitada da interface.
- [x] Exportação JSON/CSV em fluxo e processamento em lotes.
- [x] SHA-256 seletivo, cache e paralelismo limitado.
- [x] Duplicatas exatas confirmadas por bytes, sem exclusão.
- [x] Progresso de itens e taxa; pausa cooperativa de leitura.
- [x] Preservar Unicode, caminhos longos e rejeição de redirecionamentos.
- [x] ETA aproximado na fase de hash, com total conhecido; não inventar percentual durante descoberta.
- [ ] Comparação em disco de inventários, relatórios completos de pendências e índice de texto persistente.
- [ ] Monitoramento incremental NTFS/USN, com reconciliação após lacunas de eventos.
- [ ] Google Drive API Standard: OAuth de menor privilégio, metadados paginados, shared drives, changes, retries/backoff e cofre de credenciais.
- [ ] Homologação de conectores e ensaio de um milhão de arquivos físicos/TB; registros sintéticos não substituem esse teste.

## 2.3 — Conectores e recuperação operacional

- [ ] OneDrive/SharePoint via Microsoft Graph; SMB/NAS; Linux/SSH/SFTP.
- [ ] Quarentena, reversão verificável e política para pastas protegidas configurável.
- [ ] Ampliar undo/redo sem enfraquecer o desfazer por lote existente.
- [ ] Isolamento por cliente/setor, RBAC e trilha de auditoria para ambiente compartilhado.
- [ ] Limpeza inteligente sempre com prévia e confirmação; conflitos de rede/offline e mudanças externas.

## 2.4 — Conteúdo e inteligência assistida

- [x] PDF/Office/OCR local básico já disponível desde 2.1.
- [ ] Índice de conteúdo persistente, extração/metadados e classificação assistida.
- [ ] Busca semântica/IA local opcional, similaridade, versões e regras aprendidas.
- [ ] Toda classificação que possa alterar organização exige confirmação humana. IA não determina sozinha o proprietário.

## 3.0 — Produto e governança

- [ ] Multitenancy, governança, administração e observabilidade.
- [ ] Licenciamento comercial, instalador assinado, atualizações e política de suporte.
- [ ] API/SDK/plugins, documentação comercial e gestão de permissões.
- [ ] Revisão de proteção de dados com responsabilidades de controlador/operador definidas para cada implantação.

## Ordem de dependências

Integridade e recuperação → catálogo e filas → consultas em disco → autenticação/conectores → conteúdo persistente → inteligência assistida → operação multiusuário e distribuição. O aplicativo local não foi reescrito como serviço sem uma necessidade demonstrada.
