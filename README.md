# Simulador FAT32: alocação encadeada de clusters (FreeDOS)

Trabalho prático de Sistemas Operacionais: IFRS Campus Rio Grande, Tecnologia em Análise e Desenvolvimento de Sistemas.
Integrantes: Adriel e Camaro.

## Sistema operacional e mecanismo

- **Sistema operacional:** FreeDOS 1.4 (abril de 2025), kernel 2043, build com suporte a FAT32 (opção `WITHFAT32`).
- **Mecanismo simulado:** alocação encadeada de clusters por meio da tabela FAT (File Allocation Table) no sistema de arquivos FAT32.

## Objetivo

Mostrar, passo a passo, como o FreeDOS guarda arquivos em um volume FAT32:

- como os clusters de um arquivo são encadeados na FAT;
- como clusters livres são encontrados e liberados;
- como surgem a fragmentação externa (cadeias espalhadas) e a interna (sobra no último cluster);
- o que acontece quando o espaço acaba.

## Linguagem e dependências

- Python 3.8 ou superior.
- Nenhuma biblioteca externa: usa só a biblioteca padrão.

## Instalação e execução

Clone o repositório e entre na pasta:

```
git clone <url-do-repositorio>
cd fat32sim
```

Modo interativo (o programa pergunta os parâmetros):

```
python fat32_sim.py
```

Com parâmetros na linha de comando:

```
python fat32_sim.py -c 16 -t 4096
```

Executando um cenário pronto:

```
python fat32_sim.py -c 16 -t 4096 -s cenarios/cenario1_normal.txt
```

No Linux ou macOS, use `python3` no lugar de `python`.

## Parâmetros de entrada

| Parâmetro | Opção | Valores aceitos | Padrão |
|---|---|---|---|
| Quantidade de clusters | `-c` | 4 a 4096 | 16 |
| Tamanho do cluster | `-t` | 512, 1024, 2048, 4096, 8192, 16384 ou 32768 bytes | 4096 |
| Arquivo de cenário | `-s` | caminho de um `.txt` com comandos | nenhum |

### Comandos

| Comando | O que faz |
|---|---|
| `criar <nome> <bytes>` | cria um arquivo e aloca os clusters necessários |
| `excluir <nome>` | exclui o arquivo e libera sua cadeia de clusters |
| `aumentar <nome> <bytes>` | acrescenta bytes ao final de um arquivo |
| `cadeia <nome>` | mostra a cadeia de clusters do arquivo |
| `dir [todos]` | lista o diretório (`todos` inclui as entradas excluídas, marcadas com 0xE5) |
| `mapa` | mapa visual de ocupação dos clusters |
| `fat [ini] [fim]` | mostra a tabela FAT inteira ou um intervalo |
| `info` | dados do FSInfo, desperdício e fragmentação |
| `defeituoso <cluster>` | marca um cluster livre como defeituoso |
| `passos on` / `passos off` | liga ou desliga a explicação passo a passo |
| `executar <arquivo>` | executa os comandos de um arquivo de cenário |
| `novo` | recomeça com outros parâmetros |
| `ajuda` | lista os comandos |
| `sair` | encerra |

Os nomes de arquivo seguem o formato **8.3**: até 8 caracteres, ponto e até 3 de extensão (ex.: `RELAT.PDF`).

## Estruturas de dados

| Estrutura | No simulador | Equivalente real |
|---|---|---|
| Tabela FAT | lista `fat[]`, uma entrada por cluster | região FAT do volume |
| Entrada de diretório | classe `EntradaDiretorio` (nome, cluster inicial, tamanho, excluída) | entrada de 32 bytes (`DIR_Name`, `DIR_FstClusHI/LO`, `DIR_FileSize`) |
| Diretório raiz | lista `diretorio[]` que ocupa uma cadeia a partir do cluster 2 | cadeia iniciada em `BPB_RootClus` |
| Dica de próximo livre | `dica_livre` | `FSI_Nxt_Free` no FSInfo / `dpb_xcluster` no FreeDOS |
| Contador de livres | `qtd_livres` | `FSI_Free_Count` no FSInfo / `dpb_xnfreeclst` no FreeDOS |

Valores possíveis em uma entrada da FAT:

| Valor | Significado |
|---|---|
| `0x00000000` | cluster livre |
| `2` a `0x0FFFFFEF` | número do próximo cluster do arquivo |
| `0x0FFFFFF7` | cluster defeituoso |
| `0x0FFFFFF8` ou maior | fim da cadeia (EOC); o simulador grava `0x0FFFFFFF`, como o FreeDOS |

### Regras de funcionamento (iguais às do kernel do FreeDOS)

- **Busca de cluster livre** (`find_fat_free()` em `kernel/fatfs.c`): começa na dica e é circular. Se chegar ao último cluster, volta para o 2. Se der a volta completa sem achar nenhum, o disco está cheio.
- **Criar ou aumentar:** cada cluster novo recebe EOC, e o cluster anterior passa a apontar para ele.
- **Excluir:** o primeiro byte do nome vira `0xE5` (exibido como `σ`). Cada cluster da cadeia volta a 0, e a dica volta para o menor cluster liberado. Os dados não são apagados.
- **Atomicidade:** a quantidade de clusters livres é verificada **antes** de alterar a FAT, então nenhuma cadeia fica pela metade.
- **Diretório raiz:** cada cluster da raiz comporta `tamanho_do_cluster / 32` entradas. Quando enche, a raiz ganha mais um cluster. Entradas marcadas com 0xE5 são reaproveitadas.

## Exemplos de uso e resultados esperados

### Cenário 1: funcionamento normal (`cenarios/cenario1_normal.txt`)

```
python fat32_sim.py -c 16 -t 4096 -s cenarios/cenario1_normal.txt
```

Resultado esperado: FOTO.JPG em `3 → 4 → 5`, NOTAS.TXT em `6 → 7` e RELAT.PDF em `8 → 9 → 10 → 11`. Todos os arquivos ficam contíguos e sobram 6 clusters livres.

### Cenário 2: variação de parâmetros (`cenarios/cenario2_parametros.txt`)

Os mesmos 4 arquivos (30.300 bytes no total), gravados com tamanhos de cluster diferentes:

```
python fat32_sim.py -c 256 -t 512 -s cenarios/cenario2_parametros.txt
python fat32_sim.py -c 256 -t 4096 -s cenarios/cenario2_parametros.txt
python fat32_sim.py -c 256 -t 32768 -s cenarios/cenario2_parametros.txt
```

| Cluster | Espaço ocupado | Desperdício (fragmentação interna) |
|---|---|---|
| 512 B | 31.232 B | 932 B (3%) |
| 4 KB | 40.960 B | 10.660 B (26%) |
| 32 KB | 131.072 B | 100.772 B (77%) |

### Cenário 3: situação limite (`cenarios/cenario3_limite.txt`)

```
python fat32_sim.py -c 16 -t 4096 -s cenarios/cenario3_limite.txt
```

Resultado esperado:

- excluir NOTAS.TXT abre um buraco nos clusters 6 e 7;
- VIDEO.MP4 ocupa `6 → 7 → 12 → 13`, ficando fragmentado em 2 partes;
- JOGO.ZIP é recusado com "espaço insuficiente" (precisa de 8 clusters e só há 4 livres);
- o cenário também demonstra o tratamento de entradas inválidas (nome repetido, nome fora do 8.3, tamanho negativo, arquivo inexistente) e a marcação de um cluster defeituoso.

## Limitações e simplificações

- Só os **metadados** são simulados (FAT e diretório). O conteúdo dos arquivos não é gravado.
- Existe **um único diretório** (a raiz), sem subdiretórios.
- Setor de boot, setor FSInfo, cópia de boot e **segunda cópia da FAT** não são representados fisicamente. A dica e o contador de livres ficam em variáveis.
- Não há setores. A unidade mínima é o cluster.
- Nomes longos (LFN) não são suportados, assim como no kernel do FreeDOS sem o driver DOSLFN.
- Datas, horas e atributos das entradas de diretório são omitidos.
- O tamanho máximo do volume foi limitado a 4096 clusters para a visualização ficar legível. Um volume FAT32 real tem pelo menos 65.525 clusters, mas a lógica de alocação é a mesma.

## Referências

1. MAZIERO, C. A. *Sistemas Operacionais: Conceitos e Mecanismos*. Curitiba: UFPR, 2019. Cap. 24.
2. MICROSOFT. *Microsoft Extensible Firmware Initiative FAT32 File System Specification*, versão 1.03, 2000.
3. TANENBAUM, A. S.; BOS, H. *Sistemas Operacionais Modernos*. 4. ed. São Paulo: Pearson, 2016.
4. THE FREEDOS PROJECT. *FreeDOS 1.4*. Disponível em: https://www.freedos.org.
5. FREEDOS. Código-fonte do kernel (`kernel/fatfs.c`, `kernel/fattab.c`). Disponível em: https://github.com/FDOS/kernel.
6. OSDEV WIKI. *FAT*. Disponível em: https://wiki.osdev.org/FAT.
