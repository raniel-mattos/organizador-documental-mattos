# Estado real do ODM

Verificação em 30/11/2026. Esta evolução parte de uma cópia local funcional da versão 2.1, em Python e Tkinter. A origem não tinha repositório Git, branches, issues ou releases próprias identificáveis. A busca pública por nome não encontrou um remoto atribuível ao ODM. Nenhum repositório de terceiros com nome semelhante foi tratado como origem.

A cópia 2.1 foi preservada. O desenvolvimento ocorre numa cópia isolada, na branch `feat/odm-2.2-seguranca-catalogo`. A baseline passou nos 87 testes incluídos, em 18,503 segundos, neste computador. Esse tempo é uma medição única, não uma comparação de desempenho entre versões.

O pacote original já continha cadastro por cliente/setor, inventário em memória, busca por metadados e conteúdo, PDF/OCR local, simulação, autorização de transferências, bloqueios, histórico durável e desfazer por compensação. Não seria correto apresentar essas funções como novidades da 2.2.

## Integração Craft Anything

CLI e servidor MCP 0.6.1 disponíveis, com assinatura Windows válida. A CLI informa 323 ferramentas no total; a conexão MCP oferece inicialmente o conjunto essencial e permite habilitar os demais. O modo ativo é Clean room. A integração foi usada para verificar sessão, catálogo de ferramentas e acompanhar o plano. As questões sobre o ODM foram resolvidas diretamente pelo código-fonte, evitando investigação redundante. Nenhum documento de cliente ou credencial foi fornecido ao Craft Anything.

## Separação dos dados

O novo SQLite é um catálogo reconstruível, separado dos documentos, do cadastro JSON e dos históricos v2. Ele não autoriza movimentos e não substitui a simulação. O aplicativo não migra nem reescreve históricos antigos. Fontes sincronizadas do projeto ChatGPT permanecem somente para leitura.

O repositório público recebe apenas código, documentação revisada, dependências com seus avisos e fixtures fictícias. Notas internas, relatórios de operações reais, configuração pessoal e o histórico Git privado da importação não são publicados.
