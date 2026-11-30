# Referências e decisões de engenharia

Triagem de fontes primárias em 30/11/2026. A matriz registra funcionalidades observadas na documentação e decisões próprias do ODM. Não houve execução de binários de terceiros, cópia de código, telas, marcas ou documentos. Complexidade e impacto são avaliações de engenharia; não são métricas dos produtos.

Custos de implementação usam B/M/A para baixo, médio e alto esforço. Licenças identificam o projeto/edição consultado e não dispensam conferir os avisos de cada componente antes de uma integração futura. Nenhuma dessas ferramentas foi adicionada como dependência do ODM.

| Referência e evidência | Recurso aproveitável | Licença/condição observada | Custo / complexidade | Impacto / prioridade | Decisão para o ODM |
|---|---|---|---|---|---|
| [dupeGuru: processo de varredura](https://dupeguru.voltaicideas.net/help/en/scan.html) e [fonte](https://github.com/arsenetar/dupeguru) | Filtrar por tamanho antes de ler conteúdo | GPL-3.0 no repositório | B / B | Alto / P1 | Implementação independente de SHA-256 seletivo; não usar MD5 para confirmação |
| [Everything: documentação](https://www.voidtools.com/support/everything/) e [licença](https://www.voidtools.com/License.txt) | Catálogo persistente, busca rápida por nome e operação offline | Texto permissivo do componente Everything; terceiros têm avisos próprios | M / M | Alto / P1 | Separar consulta do acesso ao disco; integração MFT/USN fica futura |
| [TreeSize: produto e edições](https://www.jam-software.com/treesize) | Resumo de volume, filtros e relatórios compreensíveis | Proprietário; edição Free restrita a uso privado não comercial | M / M | Médio / P2 | Resumos próprios; não instalar edição paga nem reutilizar interface |
| [FreeFileSync: sincronização](https://freefilesync.org/manual.php?topic=synchronization-settings) e [condições atuais](https://freefilesync.org/faq.php) | Comparar estado anterior, conflitos e versionamento | Distribuição/uso comercial sujeitos aos termos atuais; Business exigida para uso comercial | A / A | Alto / P0 | Preservar prévia e reversão; não incorporar binário ou sincronização destrutiva |
| [Paperless-ngx](https://github.com/paperless-ngx/paperless-ngx) | Acervo pesquisável e processamento documental | GPL-3.0 | A / A | Alto / P3 | Aproveitar conceitos; OCR local já existe, classificação e busca semântica ficam na 2.4 |
| [DocFetcher](https://docfetcher.sourceforge.io/) | Indexar uma vez e atualizar; separar resultado e prévia | Eclipse Public License; edições Pro/Server têm condições próprias | M / M | Alto / P1 | Metadados persistentes agora; índice de texto é etapa posterior |
| [rclone](https://github.com/rclone/rclone) | Conectores separados e conferência de integridade | MIT | A / A | Alto / P1 | Definir contrato de conector; futura API oficial do Drive, sem custo contratado |
| [Syncthing](https://github.com/syncthing/syncthing) | Estado persistente e explicação de conflitos | MPL-2.0 | A / A | Alto / P0 | Diferenciar leitura parcial de conclusão; não propagar exclusões |
| [Czkawka](https://github.com/qarmin/czkawka) | Cache e modos explícitos de encontrar duplicatas | Núcleo/CLI/GTK MIT; mídia CC BY 4.0; Krokiet/Cedinia GPL-3.0-only, segundo README | M / M | Alto / P1 | Cache conservador; grupo de hash é candidato, não ordem de exclusão |
| [WinDirStat](https://github.com/windirstat/windirstat) | Leitura de metadados separada de hashing, cuidado com arquivos cloud | GPL-3.0-or-later no README atual | M / M | Alto / P1 | Hash desligado por padrão; avisar que ler conteúdo pode baixar placeholders |
| [fclones: algoritmo](https://github.com/pkolaczk/fclones#the-algorithm) | Estágios por tamanho/hash, cache e paralelismo controlado | MIT | M / M | Alto / P1 | Agrupar em SQL, limitar leitores e confirmar bytes; não copiar implementação |
| [restic](https://github.com/restic/restic) | Snapshots e recuperação verificável | BSD-2-Clause | A / A | Alto / P0 | Separar auditoria de backup; histórico não guarda cópias dos documentos |
| [Kopia](https://github.com/kopia/kopia) | Snapshots incrementais, CLI e interface | Apache-2.0 | A / A | Médio / P2 | CLI local para automação; backup criptografado não faz parte desta entrega |
| [Nextcloud](https://github.com/nextcloud/server) | Compartilhamento e governança | AGPL-3.0-or-later | A / A | Alto / P4 | RBAC e multitenancy exigem arquitetura e validação próprias na 3.0 |
| [TagSpaces](https://github.com/tagspaces/tagspaces) | Organização offline e metadados ao lado do arquivo | AGPL-3.0; edições comerciais separadas | M / M | Médio / P2 | Manter documentos inalterados; tags/metadados serão opt-in |
| [Double Commander](https://github.com/doublecmd/doublecmd) | Origem/destino claros em dois painéis | GPL-2.0 no repositório | M / M | Médio / P2 | Preservar prévia explícita de origem/destino sem reproduzir o produto |

## Decisões que já viraram código

1. Tamanho filtra candidatos antes do SHA-256, seguindo uma ideia documentada por dupeGuru e fclones. A implementação usa SQLite e leitores limitados. O resultado de hash nunca autoriza apagar arquivos.
2. A comparação byte a byte separa até colisões de hash injetadas nos testes. Os grupos são restritos ao mesmo escopo para não sugerir operações entre clientes.
3. A fila de diretórios fica em disco. Uma pasta incompleta é reenumerada na retomada, com gravações idempotentes. Falha de acesso ou cancelamento preserva registros anteriores.
4. A interface renderiza até 500 linhas por página. Busca por substring continua tendo custo proporcional ao número de registros; não existe promessa de busca instantânea por qualquer campo.

## Fontes de plataforma

- [SQLite: WAL](https://www.sqlite.org/wal.html): restrições de rede e durabilidade. A primeira versão adota journal de rollback e transações curtas, com um gravador; não pressupõe uma versão específica já corrigida de WAL.
- [Microsoft: FILE_BASIC_INFO](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_basic_info) e [GetFileInformationByHandleEx](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-getfileinformationbyhandleex): consultar ChangeTime no Windows. O `st_ctime` não foi tratado como substituto confiável dessa informação.
- [Google Drive: registro de alterações](https://developers.google.com/workspace/drive/api/guides/about-changes): tokens e escopo por usuário/shared drive. A futura integração precisa distinguir exclusão de perda de acesso.
- [Microsoft Graph: delta](https://learn.microsoft.com/en-us/graph/delta-query-overview): persistir paginação/delta e tratar expiração de tokens. Pesquisa de contrato, sem acesso a conta real.
