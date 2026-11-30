# Histórico de alterações

## 2.2.0a1 — 30/11/2026

Versão de desenvolvimento, ainda sem homologação para produção.

- Catálogo SQLite local, consultas paginadas e reabertura sem varrer os documentos.
- Fila persistente e checkpoint em lotes, com retomada de leituras interrompidas.
- Estado parcial explícito e preservação de entradas anteriores quando há falhas.
- SHA-256 seletivo e cache conservador; confirmação de duplicatas byte a byte no mesmo escopo.
- Interface limitada a 500 linhas por página, pausa de leitura e prévia de conteúdo com limite explícito.
- Exportação JSON/CSV em fluxo, neutralização de fórmulas CSV e proteção adicional de destinos de relatório.
- CLI em português para inventariar, consultar e exportar sem alterar documentos.
- Testes de retomada, colisão, isolamento, backup, permissões, cache e paginação.
- Documentação pública em português e roteiro de evolução 2.2–3.0.

## 2.1 — Base preservada

PDF/Office/OCR local, simulação e aprovação de lotes, histórico v2, desfazer e reforços de integridade já estavam disponíveis. Não são apresentados como recursos novos da 2.2.
