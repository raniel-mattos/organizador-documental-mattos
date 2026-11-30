# Como contribuir

Descreva o problema em português, com o comportamento esperado e o que aconteceu. Use somente exemplos fictícios. Não envie documentos de clientes, cadastros, históricos reais, tokens, certificados ou caminhos que identifiquem pessoas.

Antes de alterar o código, leia `docs/engineering/STATE.md`, `ADR.md` e `PROGRESS.md`. Faça mudanças pequenas numa branch própria e execute `python -m unittest discover -v`. Uma mudança de segurança precisa de um teste que demonstre o risco e a correção.

Movimentos exigem simulação e confirmação. Não acrescente exclusão automática, sobrescrita, desativação de verificações, coleta de telemetria ou serviços pagos por padrão. Meça desempenho em fixtures e descreva o ambiente e os limites da medição.

Use mensagens de commit em português, por exemplo `fix: preservar catálogo quando o setor está offline`. Não inclua resultados de testes com dados pessoais. Bibliotecas de terceiros precisam de origem, licença compatível e justificativa de manutenção.

O licenciamento do código próprio ainda será definido pelo titular; não envie código com obrigações incompatíveis nem conceda direitos sobre material de terceiros.
