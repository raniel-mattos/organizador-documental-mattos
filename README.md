# Organizador Documental Mattos

[![Testes do ODM](https://github.com/raniel-mattos/organizador-documental-mattos/actions/workflows/testes.yml/badge.svg?branch=principal)](https://github.com/raniel-mattos/organizador-documental-mattos/actions/workflows/testes.yml)

Organize documentos por cliente e setor, confira cada alteração antes de executá-la e mantenha um histórico para desfazer lotes. O ODM é um aplicativo local para Windows, feito em Python, com interface em português.

**Versão de desenvolvimento: 2.2.0a1.** Esta etapa acrescenta um catálogo em disco, leitura retomável e consultas paginadas. A versão 2.1 foi preservada como referência. A 2.2 ainda não é uma release de produção nem uma garantia de desempenho em qualquer acervo.

## O que você pode fazer

- Cadastrar explicitamente uma pasta de setor de cada cliente. O programa não procura documentos sozinho em seus discos ou contas.
- Inventariar arquivos e pastas, consultar metadados salvos e pesquisar por nome, caminho, cliente, setor ou extensão.
- Reabrir o catálogo sem percorrer novamente todos os documentos; pausar a leitura e retomá-la depois.
- Consultar páginas de até 500 itens, em vez de carregar o acervo inteiro na tabela.
- Calcular SHA-256 apenas para candidatos de mesmo tamanho, ou escolher a leitura completa.
- Confirmar duplicatas por comparação byte a byte, dentro do mesmo escopo. Nenhuma duplicata é apagada automaticamente.
- Buscar conteúdo de PDF, DOCX, ODT e texto; usar OCR local em português para digitalizações, com Tesseract.
- Preparar movimentos, renomeações e criação de estrutura em lotes, simular, conferir a prévia e aprovar explicitamente.
- Consultar o histórico e desfazer lotes quando os arquivos ainda atendem às condições de integridade.
- Exportar inventários e resultados sem formar uma lista com todos os itens na memória.

## Comece pela demonstração

Requer **Windows x64 e Python 3.10 ou superior com Tkinter**. O pacote inclui o leitor PDF para Windows x64 e seus avisos de licença. OCR usa uma instalação separada de [Tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html); sem ele, a organização e a busca de texto nativo continuam disponíveis.

1. Baixe ou clone o repositório inteiro. Mantenha `vendor`, `ocr_data` e os módulos juntos.
2. Abra `iniciar_demonstracao.bat`. Cada abertura cria documentos **fictícios** e um estado separado.
3. Na demonstração, clique em **Inventariar selecionados/todos**. Experimente busca, paginação e simulação antes de cadastrar pastas de trabalho.
4. Para iniciar com seu cadastro normal, use `iniciar_organizador.bat`.

Também é possível iniciar pelo terminal:

```powershell
python organizador_documental.py --demo-auto
python organizador_documental.py
```

Não é necessário contratar serviços, informar uma chave de IA ou conectar a internet para o funcionamento local.

## Um fluxo seguro para o trabalho

**Cadastre → inventarie → prepare o lote → simule → confira → aprove → execute.**

Cadastre a pasta do setor, como a Procuradoria de um cliente. Evite a pasta geral que reúne todos os clientes. Um escopo não pode conter outro. A seleção de uma página do inventário vale apenas para os itens daquela página; para operações maiores, prepare e confira um lote explícito.

Uma simulação não altera documentos. Editar o lote invalida a aprovação. Transferências entre escopos exigem uma autorização adicional e mostram origem e destino. O programa não decide sozinho a qual cliente pertence um documento.

O desfazer usa o histórico, verifica o estado atual e bloqueia conflitos. Ele não substitui backup: o histórico não contém uma cópia dos documentos. O lote inteiro utiliza reversão por compensação; uma falha externa pode exigir recuperação manual. Movimentos entre volumes permanecem bloqueados.

## Inventário, pausas e duplicatas

O catálogo registra a última leitura, não uma fotografia instantânea de todo o disco. Atualize-o depois de mudanças externas. Se houver erro de acesso, unidade offline ou pausa, a interface informa que a leitura está parcial e mantém os registros anteriores. Somente uma varredura concluída sem erros remove do **catálogo** as entradas que desapareceram. Isso nunca exclui documentos.

Para retomar, mantenha os mesmos escopos e a mesma opção de hash e clique novamente em Inventariar. A pasta interrompida é reenumerada; as gravações são idempotentes. Se houve muitas mudanças externas durante a pausa, inicie uma nova leitura pela CLI com `--reiniciar`. Não reutilize o identificador de um escopo para outro cliente, setor ou caminho.

Hash está desligado por padrão. O modo seletivo evita ler arquivos de tamanho único no escopo. Ler conteúdo de um arquivo sob demanda pode provocar download pelo sincronizador. Cache não é prova suficiente para mover ou apagar: a confirmação de duplicatas lê os bytes, e o núcleo de operações faz sua própria revalidação.

## Onde o estado fica

O cadastro normal fica em `%LOCALAPPDATA%\OrganizadorDocumentalMattos\v2\`, junto de `escopos.json`, `pendencias.json`, `conteudo.json`, `historico` e do novo `catalogo.sqlite3`. O SQLite deve ficar em disco local, fora das pastas cadastradas. Para estado separado:

```powershell
python organizador_documental.py --data-dir "CAMINHO_DO_ESTADO"
```

O esquema v2 do histórico foi mantido. Para retornar à 2.1, feche o aplicativo e use a pasta 2.1 preservada; ela ignora o novo catálogo. Não mantenha duas versões alterando o mesmo acervo ao mesmo tempo. Antes de uma atualização de uso real, faça backup do estado e dos documentos pelos seus meios habituais.

## Linha de comando

A CLI desta etapa só inventaria, consulta e exporta. Não executa movimentos ou exclusões. Nos exemplos, `escopos.json` é um cadastro explícito com pastas autorizadas; o catálogo fica fora delas.

```powershell
python -m odm --cadastro escopos.json --catalogo estado/catalogo.sqlite3 indexar
python -m odm --cadastro escopos.json --catalogo estado/catalogo.sqlite3 indexar --hash seletivo
python -m odm --catalogo estado/catalogo.sqlite3 buscar "contrato" --campo nome --limite 100
python -m odm --cadastro escopos.json --catalogo estado/catalogo.sqlite3 duplicatas
python -m odm --catalogo estado/catalogo.sqlite3 resumo
python -m odm --catalogo estado/catalogo.sqlite3 exportar --saida inventario.json
```

`buscar` devolve a chave `apos`, usada em `--apos` para a próxima página. Código de saída 0 indica conclusão, 2 indica leitura parcial/pausada e 1 indica erro. Os identificadores técnicos do JSON permanecem estáveis para automação.

## Limites conhecidos

- A atualização ainda enumera metadados: não há monitor MFT/USN ou atualização automática em tempo real.
- Busca por substring pode percorrer o banco inteiro. A busca de conteúdo/OCR mostra até 1.000 correspondências por consulta e informa cobertura parcial; não há índice persistente de texto nesta etapa.
- Copiar árvore e comparar dois inventários pelo recurso antigo não são operações indicadas para milhões de itens; a árvore textual é bloqueada acima de 10.000 itens.
- O suporte atual ao Google Drive é pela pasta local do Drive para computador. **A API online, OneDrive, SharePoint, NAS e SFTP ainda não estão integrados.**
- Links e junções são rejeitados. Uma leitura bloqueada pelo sistema ou pela rede pode retardar a pausa.
- Não há classificação por IA, quarentena, RBAC ou uso multiusuário homologado. Não há promessa de conformidade legal automática.

Veja o [roteiro](docs/engineering/ROADMAP.md), as [lacunas](docs/engineering/GAP.md) e as [medições e seus limites](docs/engineering/BENCHMARKS.md).

## Testes e colaboração

Os testes usam fixtures fictícias e diretórios temporários. Nunca aponte testes ou benchmarks para documentos reais.

```powershell
python -m unittest discover -v
python benchmarks/medir_catalogo.py --tamanhos 1000 10000
```

Testes reais de OCR são explicitamente ignorados quando o Tesseract não está instalado; os demais continuam ativos. Antes de enviar uma sugestão ou relato, leia [como contribuir](CONTRIBUINDO.md) e [como relatar um problema de segurança](SEGURANCA.md).

## Código e componentes de terceiros

A publicação do código próprio e seu licenciamento comercial são assuntos separados. Consulte [LICENCIAMENTO.md](LICENCIAMENTO.md). Licenças e avisos de PDFium/pypdfium2 e do modelo português são preservados nas pastas correspondentes. As referências pesquisadas não foram incorporadas como dependências.
