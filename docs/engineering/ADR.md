# Decisões de arquitetura

## ADR-001 — Evoluir a stack existente

**Decisão:** manter Python/Tkinter, núcleo de operações e formato v2 dos históricos. Novas camadas ficam em `odm/storage.py`, `odm/indexer.py`, `odm/connectors.py` e `odm/worker.py`.

**Motivo:** o código existente já resolve simulação e reversão com testes. Uma reescrita traria risco sem evidência de benefício. **Consequência:** funções antigas de compatibilidade ainda têm limites de memória; a UI passa a usar o catálogo para metadados.

## ADR-002 — Catálogo SQLite reconstruível

**Decisão:** cache local, fora dos escopos, com esquema versionado e um gravador por arquivo. Transações curtas, `synchronous=FULL`, journal de rollback e cache SQLite limitado. IDs NTFS grandes são guardados como texto JSON, sem truncamento para inteiro SQLite.

**Motivo:** biblioteca padrão, operação offline e consultas em disco. Journal de rollback reduz dependência de versões/particularidades de WAL. **Consequência:** há mais I/O que numa lista em RAM; tempo de primeira leitura pode piorar. O ganho precisa ser medido em memória, reabertura, UX e recuperação, não presumido.

**Migração e retorno:** `user_version=1` só é criado em arquivo novo ou catálogo reconhecido. Esquema desconhecido é recusado. O backup usa a API SQLite. Para voltar à 2.1, feche o ODM e use a pasta 2.1 preservada; ela ignora `catalogo.sqlite3`. Cadastro e históricos não são convertidos.

## ADR-003 — Checkpoint conservador

**Decisão:** fila persistente por diretório e gravação idempotente de lotes. Interrupção deixa a pasta atual pendente; a retomada a reenumera. Entradas ausentes só são removidas do cache depois de uma leitura completa sem erros do escopo.

**Consequência:** diretórios já concluídos não são um snapshot imutável. Mudanças externas durante a pausa podem exigir uma nova atualização completa. Arquivos nunca são apagados como consequência de ausência no catálogo.

## ADR-004 — Hash é candidato, confirmação é leitura

**Decisão:** filtrar por tamanho no mesmo escopo, armazenar SHA-256 e confirmar igualdade byte a byte. Cache usa identidade e marca de alteração; no Windows, consulta `ChangeTime` por API oficial. Hash/byte reading usa blocos de 1 MiB e até oito leitores.

**Motivo:** reduzir leitura desnecessária sem transformar hash em autorização destrutiva. **Consequência:** hardlinks também podem aparecer como caminhos iguais em conteúdo; não se promete espaço recuperável. Antes de qualquer operação, o núcleo original revalida o documento integralmente.

## ADR-005 — Interface limitada e cobertura explícita

**Decisão:** 500 linhas por página, seleção vinculada à página exibida e consultas de metadados no banco. Conteúdo/OCR mantém prévia limitada, cancelável e com aviso de parcialidade. Nada de ETA inventado quando o total ainda não é conhecido.

## ADR-006 — Publicação com histórico limpo

**Decisão:** criar repositório público independente da importação privada. Publicar somente uma lista revisada de código, fixtures fictícias, dependências e documentação em PT-BR. Preservar avisos de terceiros no idioma original por integridade jurídica/técnica. O código próprio não recebe uma licença de terceiros por suposição.

**Motivo:** autorização para publicar o software não torna públicos documentos de clientes, relatórios internos ou caminhos pessoais. A criação pública foi autorizada pelo usuário em 30/11/2026; não autoriza implantar o aplicativo em produção.

## ADR-007 — Compatibilidade de URI e ciclo de vida Tcl

**Evidência:** a CI no Python 3.10 recusou a autoridade `%3F` gerada a partir do prefixo estendido Win32. O pacote extraído também expôs uma finalização intermitente de objetos Tcl na thread errada.

**Decisão:** formar URIs SQLite a partir do caminho absoluto legível, preservando caminhos Win32 estendidos para as operações de arquivo. Na UI, aguardar a saída do worker antes de concluir o callback; controlar a coleta cíclica enquanto há workers e realizá-la periodicamente na thread principal. A contagem de referências continua liberando os registros comuns; a coleta cíclica não fica suspensa indefinidamente.

**Validação:** matriz Python 3.10/3.14, teste explícito de coleta/finalização na thread principal e nova extração do pacote. Fontes: [URIs SQLite](https://www.sqlite.org/uri.html), [modelo de threads do Tkinter](https://docs.python.org/3/library/tkinter.html#threading-model) e [controle de coleta Python](https://docs.python.org/3/library/gc.html).
