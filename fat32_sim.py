#!/usr/bin/env python3
"""
Simulador de alocação encadeada de clusters via FAT32
Sistema operacional de referência: FreeDOS 1.4 (kernel 2043, build com FAT32)

A política de alocação segue o kernel do FreeDOS (kernel/fatfs.c, find_fat_free):
  - a busca por cluster livre começa na "dica" (dpb_xcluster / FSInfo.Nxt_Free)
    e é circular: ao passar do último cluster, volta para o cluster 2;
  - ao liberar clusters, a dica volta para o menor cluster liberado.

Uso:
  python fat32_sim.py                       (pergunta os parâmetros)
  python fat32_sim.py -c 16 -t 4096         (16 clusters de 4096 bytes)
  python fat32_sim.py -c 16 -t 4096 -s cenarios/cenario1_normal.txt
"""

import argparse
import math
import sys

# ----------------------------------------------------------------------------
# Constantes da especificação FAT32 (Microsoft FAT32 File System Spec. v1.03)
# ----------------------------------------------------------------------------
LIVRE = 0x00000000          # entrada livre
DEFEITUOSO = 0x0FFFFFF7     # cluster defeituoso (bad cluster)
EOC_MIN = 0x0FFFFFF8        # a partir deste valor = fim de cadeia
EOC = 0x0FFFFFFF            # valor gravado pelo FreeDOS como fim de cadeia
MASCARA_28 = 0x0FFFFFFF     # FAT32 usa só os 28 bits de baixo
MARCA_EXCLUIDO = "σ"   # 0xE5 no código de página 437 aparece como 'σ'
PRIMEIRO_CLUSTER = 2        # clusters 0 e 1 são reservados
CLUSTER_RAIZ = 2            # BPB_RootClus: diretório raiz começa no cluster 2
TAM_ENTRADA_DIR = 32        # cada entrada de diretório tem 32 bytes

TAMANHOS_VALIDOS = [512, 1024, 2048, 4096, 8192, 16384, 32768]
MIN_CLUSTERS, MAX_CLUSTERS = 4, 4096
TAMANHO_MAX_ARQUIVO = 0xFFFFFFFF  # 4 GB - 1 byte (campo de 32 bits)
CHARS_VALIDOS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!#$%&'()-@^_`{}~")


class ErroSimulacao(Exception):
    """Erro de regra da simulação (entrada inválida, disco cheio etc.)."""


# ----------------------------------------------------------------------------
# Estruturas de dados
# ----------------------------------------------------------------------------
class EntradaDiretorio:
    """Representa uma entrada de 32 bytes do diretório (simplificada)."""

    def __init__(self, nome, cluster_inicial, tamanho):
        self.nome = nome                    # nome 8.3, ex.: "RELAT.PDF"
        self.cluster_inicial = cluster_inicial  # DIR_FstClusHI + DIR_FstClusLO
        self.tamanho = tamanho              # DIR_FileSize (bytes)
        self.excluida = False               # 1º byte = 0xE5

    def nome_exibicao(self):
        return MARCA_EXCLUIDO + self.nome[1:] if self.excluida else self.nome


class VolumeFAT32:
    def __init__(self, total_clusters, tamanho_cluster, mostrar_passos=True):
        if not (MIN_CLUSTERS <= total_clusters <= MAX_CLUSTERS):
            raise ErroSimulacao(f"quantidade de clusters deve estar entre {MIN_CLUSTERS} e {MAX_CLUSTERS}")
        if tamanho_cluster not in TAMANHOS_VALIDOS:
            raise ErroSimulacao("tamanho do cluster deve ser potência de 2 entre 512 e 32768 bytes")

        self.total = total_clusters
        self.tam_cluster = tamanho_cluster
        self.ultimo = PRIMEIRO_CLUSTER + total_clusters - 1
        self.passos = mostrar_passos

        # Tabela FAT: índice = número do cluster. Entradas 0 e 1 reservadas.
        self.fat = [LIVRE] * (self.ultimo + 1)
        self.fat[0] = 0x0FFFFFF8  # descritor de mídia
        self.fat[1] = EOC

        # FSInfo (no FreeDOS fica espelhado na DPB: dpb_xcluster, dpb_xnfreeclst)
        self.dica_livre = PRIMEIRO_CLUSTER
        self.qtd_livres = total_clusters

        # Diretório raiz: começa ocupando o cluster 2
        self.diretorio = []
        self.fat[CLUSTER_RAIZ] = EOC
        self.qtd_livres -= 1
        self.dica_livre = CLUSTER_RAIZ + 1 if CLUSTER_RAIZ < self.ultimo else PRIMEIRO_CLUSTER

    # ------------------------------------------------------------------ util
    def log(self, msg):
        if self.passos:
            print("   · " + msg)

    @staticmethod
    def eh_fim(valor):
        return (valor & MASCARA_28) >= EOC_MIN

    def clusters_necessarios(self, tamanho):
        # Arquivo vazio não ocupa cluster (cluster inicial = 0), como na FAT real
        return math.ceil(tamanho / self.tam_cluster)

    def cadeia(self, inicio):
        """Percorre a FAT a partir de 'inicio' (equivale a next_cluster())."""
        if inicio == 0:
            return []
        resultado, atual, visitados = [], inicio, set()
        while True:
            if atual in visitados or not (PRIMEIRO_CLUSTER <= atual <= self.ultimo):
                raise ErroSimulacao(f"cadeia corrompida no cluster {atual}")
            visitados.add(atual)
            resultado.append(atual)
            valor = self.fat[atual]
            if self.eh_fim(valor):
                return resultado
            if valor in (LIVRE, DEFEITUOSO):
                raise ErroSimulacao(f"cadeia corrompida: cluster {atual} aponta para valor inválido")
            atual = valor

    def buscar(self, nome):
        for e in self.diretorio:
            if not e.excluida and e.nome == nome:
                return e
        return None

    # --------------------------------------------------------- validação 8.3
    @staticmethod
    def validar_nome(nome):
        nome = nome.upper()
        if nome.count(".") > 1:
            raise ErroSimulacao("nome inválido: use o formato 8.3 (ex.: RELAT.PDF)")
        base, _, ext = nome.partition(".")
        if not (1 <= len(base) <= 8) or len(ext) > 3:
            raise ErroSimulacao("nome inválido: até 8 caracteres no nome e 3 na extensão")
        if any(c not in CHARS_VALIDOS for c in base + ext):
            raise ErroSimulacao("nome inválido: caractere não permitido em nomes 8.3")
        return nome

    @staticmethod
    def validar_tamanho(tamanho, permitir_zero=True):
        if tamanho < 0 or (tamanho == 0 and not permitir_zero):
            raise ErroSimulacao("tamanho inválido")
        if tamanho > TAMANHO_MAX_ARQUIVO:
            raise ErroSimulacao("FAT32 não permite arquivos com 4 GB ou mais")

    # ---------------------------------------------- alocação (find_fat_free)
    def buscar_livre(self):
        """Busca circular a partir da dica, como find_fat_free() do FreeDOS."""
        idx = inicio = self.dica_livre
        examinados = []
        while True:
            if self.fat[idx] == LIVRE:
                if examinados:
                    self.log(f"busca a partir da dica {inicio}: ocupados {examinados} → livre em {idx}")
                else:
                    self.log(f"dica aponta para {idx}: está livre")
                self.dica_livre = idx
                return idx
            examinados.append(idx)
            idx = idx + 1 if idx < self.ultimo else PRIMEIRO_CLUSTER
            if idx == inicio:
                return None

    def alocar_cadeia(self, quantidade, anterior=None):
        """Aloca 'quantidade' clusters e liga ao cluster 'anterior' (se houver)."""
        novos = []
        for _ in range(quantidade):
            c = self.buscar_livre()
            if c is None:  # não deve acontecer: a quantidade foi verificada antes
                raise ErroSimulacao("disco cheio durante a alocação")
            self.fat[c] = EOC
            self.qtd_livres -= 1
            if anterior is not None:
                self.fat[anterior] = c
                self.log(f"FAT[{anterior}] ← {c} (liga o cluster anterior)   FAT[{c}] ← EOC")
            else:
                self.log(f"FAT[{c}] ← EOC (primeiro cluster)")
            anterior = c
            novos.append(c)
        return novos

    def garantir_espaco(self, necessarios):
        if necessarios > self.qtd_livres:
            raise ErroSimulacao(
                f"espaço insuficiente: precisa de {necessarios} cluster(s), livres: {self.qtd_livres}")

    # ------------------------------------------------------ diretório raiz
    def capacidade_raiz(self):
        return len(self.cadeia(CLUSTER_RAIZ)) * self.tam_cluster // TAM_ENTRADA_DIR

    def slot_diretorio(self, extra_clusters):
        """Devolve um índice de entrada livre; reaproveita entradas 0xE5.
        Se o diretório estiver cheio, a cadeia da raiz cresce 1 cluster."""
        for i, e in enumerate(self.diretorio):
            if e.excluida:
                self.log(f"reaproveitando a entrada de diretório {i} (marcada com 0xE5)")
                return i
        if len(self.diretorio) < self.capacidade_raiz():
            return len(self.diretorio)
        self.garantir_espaco(extra_clusters + 1)
        self.log("diretório raiz cheio: alocando mais um cluster para ele")
        ultimo_raiz = self.cadeia(CLUSTER_RAIZ)[-1]
        self.alocar_cadeia(1, anterior=ultimo_raiz)
        return len(self.diretorio)

    # ------------------------------------------------------------ operações
    def criar(self, nome, tamanho):
        nome = self.validar_nome(nome)
        self.validar_tamanho(tamanho)
        if self.buscar(nome):
            raise ErroSimulacao(f"já existe um arquivo chamado {nome}")
        n = self.clusters_necessarios(tamanho)
        self.log(f"{tamanho} B / {self.tam_cluster} B por cluster = {n} cluster(s)")
        self.garantir_espaco(n)  # verifica ANTES de mexer na FAT
        slot = self.slot_diretorio(n)
        cadeia = self.alocar_cadeia(n) if n else []
        entrada = EntradaDiretorio(nome, cadeia[0] if cadeia else 0, tamanho)
        if slot < len(self.diretorio):
            self.diretorio[slot] = entrada
        else:
            self.diretorio.append(entrada)
        self.log(f"entrada de diretório: {nome}, cluster inicial {entrada.cluster_inicial}, {tamanho} B")
        return cadeia

    def excluir(self, nome):
        nome = self.validar_nome(nome)
        e = self.buscar(nome)
        if not e:
            raise ErroSimulacao(f"arquivo {nome} não encontrado")
        cadeia = self.cadeia(e.cluster_inicial)
        e.excluida = True
        self.log(f"1º byte do nome vira 0xE5 → {e.nome_exibicao()}")
        for c in cadeia:
            self.fat[c] = LIVRE
            self.qtd_livres += 1
            if c < self.dica_livre:
                self.dica_livre = c
            self.log(f"FAT[{c}] ← 0 (livre)")
        self.log(f"dica de próximo livre = {self.dica_livre} (menor cluster liberado)")
        return cadeia

    def aumentar(self, nome, bytes_extra):
        nome = self.validar_nome(nome)
        if bytes_extra <= 0:
            raise ErroSimulacao("a quantidade de bytes a acrescentar deve ser maior que zero")
        e = self.buscar(nome)
        if not e:
            raise ErroSimulacao(f"arquivo {nome} não encontrado")
        novo_tam = e.tamanho + bytes_extra
        self.validar_tamanho(novo_tam)
        atual = self.cadeia(e.cluster_inicial)
        faltam = self.clusters_necessarios(novo_tam) - len(atual)
        self.log(f"novo tamanho {novo_tam} B: precisa de {len(atual) + faltam} cluster(s), tem {len(atual)}")
        if faltam > 0:
            self.garantir_espaco(faltam)
            novos = self.alocar_cadeia(faltam, anterior=atual[-1] if atual else None)
            if not atual:
                e.cluster_inicial = novos[0]
        else:
            novos = []
            self.log("cabe na sobra do último cluster: nenhum cluster novo")
        e.tamanho = novo_tam
        return novos

    def marcar_defeituoso(self, cluster):
        if not (PRIMEIRO_CLUSTER <= cluster <= self.ultimo):
            raise ErroSimulacao(f"cluster deve estar entre {PRIMEIRO_CLUSTER} e {self.ultimo}")
        if self.fat[cluster] != LIVRE:
            raise ErroSimulacao("só é possível marcar como defeituoso um cluster livre")
        self.fat[cluster] = DEFEITUOSO
        self.qtd_livres -= 1
        self.log(f"FAT[{cluster}] ← 0x0FFFFFF7 (defeituoso): nunca mais será alocado")

    # ----------------------------------------------------------- estatística
    def arquivos(self):
        return [e for e in self.diretorio if not e.excluida]

    def fragmentos(self, cadeia):
        if not cadeia:
            return 0
        return 1 + sum(1 for a, b in zip(cadeia, cadeia[1:]) if b != a + 1)


# ----------------------------------------------------------------------------
# Exibição
# ----------------------------------------------------------------------------
def fmt_valor(v):
    if v == LIVRE:
        return "0"
    if v == DEFEITUOSO:
        return "BAD"
    if VolumeFAT32.eh_fim(v):
        return "EOC"
    return str(v)


def letras_arquivos(vol):
    letras = "ABCDEFGHIJKLMNOPQSTUVWYZabcdefghijklmnopqrstuvwyz"  # sem R e X
    dono = {}
    legenda = []
    for i, e in enumerate(vol.arquivos()):
        letra = letras[i % len(letras)]
        legenda.append((letra, e.nome))
        for c in vol.cadeia(e.cluster_inicial):
            dono[c] = letra
    for c in vol.cadeia(CLUSTER_RAIZ):
        dono[c] = "R"
    return dono, legenda


def mostrar_mapa(vol):
    dono, legenda = letras_arquivos(vol)
    print(f"\n  Mapa de ocupação ({vol.total} clusters de {vol.tam_cluster} B)")
    por_linha = 16
    for inicio in range(PRIMEIRO_CLUSTER, vol.ultimo + 1, por_linha):
        fim = min(inicio + por_linha - 1, vol.ultimo)
        celulas = []
        for c in range(inicio, fim + 1):
            if vol.fat[c] == DEFEITUOSO:
                s = "X"
            else:
                s = dono.get(c, ".")
            if c == vol.dica_livre:
                s = s + "*"
            celulas.append(f"{s:>3}")
        print(f"  {inicio:>5}-{fim:<5}|" + "".join(celulas))
    print("\n  Legenda: R = diretório raiz   . = livre   X = defeituoso   * = dica (início da próxima busca)")
    for letra, nome in legenda:
        print(f"           {letra} = {nome}")
    print()


def mostrar_fat(vol, inicio=None, fim=None):
    inicio = PRIMEIRO_CLUSTER if inicio is None else inicio
    fim = vol.ultimo if fim is None else fim
    if not (PRIMEIRO_CLUSTER <= inicio <= fim <= vol.ultimo):
        raise ErroSimulacao(f"intervalo inválido: use valores entre {PRIMEIRO_CLUSTER} e {vol.ultimo}")
    dono, _ = letras_arquivos(vol)
    print("\n  Tabela FAT")
    print("  cluster | valor (hex)  | significado     | dono")
    print("  --------+--------------+-----------------+------")
    for c in range(inicio, fim + 1):
        v = vol.fat[c]
        if v == LIVRE:
            sig = "livre"
        elif v == DEFEITUOSO:
            sig = "defeituoso"
        elif vol.eh_fim(v):
            sig = "fim de cadeia"
        else:
            sig = f"próximo = {v}"
        print(f"  {c:>7} | 0x{v:08X}   | {sig:<15} | {dono.get(c, '')}")
    print()


def mostrar_dir(vol, incluir_excluidas=False):
    print("\n  Diretório raiz")
    print(f"  {'nome':<13}{'cluster ini.':>13}{'tamanho (B)':>14}{'clusters':>10}{'fragmentos':>12}")
    for e in vol.diretorio:
        if e.excluida and not incluir_excluidas:
            continue
        if e.excluida:
            print(f"  {e.nome_exibicao():<13}{'-':>13}{e.tamanho:>14}{'-':>10}{'(excluída)':>12}")
            continue
        cad = vol.cadeia(e.cluster_inicial)
        print(f"  {e.nome:<13}{e.cluster_inicial:>13}{e.tamanho:>14}{len(cad):>10}{vol.fragmentos(cad):>12}")
    if not vol.arquivos():
        print("  (nenhum arquivo)")
    print()


def mostrar_cadeia(vol, nome):
    nome = vol.validar_nome(nome)
    e = vol.buscar(nome)
    if not e:
        raise ErroSimulacao(f"arquivo {nome} não encontrado")
    cad = vol.cadeia(e.cluster_inicial)
    if not cad:
        print(f"\n  {nome}: arquivo vazio, cluster inicial = 0 (nenhum cluster)\n")
        return
    print(f"\n  {nome}: entrada de diretório → cluster inicial {e.cluster_inicial}")
    print("  " + " → ".join(str(c) for c in cad) + " → EOC")
    for c in cad:
        print(f"     FAT[{c}] = {fmt_valor(vol.fat[c])}")
    usado = len(cad) * vol.tam_cluster
    print(f"  {len(cad)} cluster(s), {vol.fragmentos(cad)} fragmento(s), "
          f"sobra no último cluster: {usado - e.tamanho} B\n")


def mostrar_info(vol):
    arqs = vol.arquivos()
    ocupados = sum(len(vol.cadeia(e.cluster_inicial)) for e in arqs)
    bytes_uteis = sum(e.tamanho for e in arqs)
    desperdicio = ocupados * vol.tam_cluster - bytes_uteis
    fragmentados = sum(1 for e in arqs if vol.fragmentos(vol.cadeia(e.cluster_inicial)) > 1)
    defeituosos = sum(1 for c in range(PRIMEIRO_CLUSTER, vol.ultimo + 1) if vol.fat[c] == DEFEITUOSO)
    print("\n  Informações do volume (FSInfo + estatísticas)")
    print(f"  clusters totais .............. {vol.total} (números {PRIMEIRO_CLUSTER} a {vol.ultimo})")
    print(f"  tamanho do cluster ........... {vol.tam_cluster} B")
    print(f"  clusters livres (FSInfo) ..... {vol.qtd_livres}")
    print(f"  dica de próximo livre ........ {vol.dica_livre}")
    print(f"  diretório raiz ............... {len(vol.cadeia(CLUSTER_RAIZ))} cluster(s), "
          f"{len(vol.diretorio)}/{vol.capacidade_raiz()} entradas usadas")
    print(f"  arquivos ..................... {len(arqs)} ({fragmentados} fragmentado(s))")
    print(f"  clusters defeituosos ......... {defeituosos}")
    print(f"  bytes úteis / ocupados ....... {bytes_uteis} / {ocupados * vol.tam_cluster}")
    pct = f" ({desperdicio / (ocupados * vol.tam_cluster):.0%})" if ocupados else ""
    print(f"  desperdício (frag. interna) .. {desperdicio} B{pct}\n")


AJUDA = """
  Comandos (nomes no formato 8.3, ex.: RELAT.PDF):
    criar <nome> <bytes>       cria um arquivo e aloca seus clusters
    excluir <nome>             exclui o arquivo e libera a cadeia
    aumentar <nome> <bytes>    acrescenta bytes ao final do arquivo
    cadeia <nome>              mostra a cadeia de clusters do arquivo
    dir [todos]                lista o diretório (todos = mostra entradas 0xE5)
    mapa                       mapa visual de ocupação dos clusters
    fat [ini] [fim]            mostra a tabela FAT (opcional: intervalo)
    info                       FSInfo, desperdício e fragmentação
    defeituoso <cluster>       marca um cluster livre como defeituoso
    passos on|off              liga/desliga a explicação passo a passo
    executar <arquivo>         executa comandos de um arquivo de cenário
    novo                       recomeça com outros parâmetros
    ajuda                      mostra esta lista
    sair                       encerra
"""


# ----------------------------------------------------------------------------
# Interpretador de comandos
# ----------------------------------------------------------------------------
def ler_inteiro(texto, campo):
    try:
        return int(texto)
    except (TypeError, ValueError):
        raise ErroSimulacao(f"{campo} deve ser um número inteiro")


def perguntar(texto, padrao, campo, validos):
    """Repete a pergunta até receber um valor válido (Enter = valor padrão)."""
    while True:
        try:
            resposta = input(texto).strip() or str(padrao)
        except (EOFError, KeyboardInterrupt):
            print("\nEncerrado.")
            sys.exit(0)
        try:
            valor = ler_inteiro(resposta, campo)
            if not validos(valor):
                raise ErroSimulacao(f"valor fora do permitido para {campo}")
            return valor
        except ErroSimulacao as e:
            print(f"  ERRO: {e}")


def pedir_parametros():
    n = perguntar(f"Quantidade de clusters ({MIN_CLUSTERS} a {MAX_CLUSTERS}) [16]: ", 16,
                  "quantidade de clusters", lambda v: MIN_CLUSTERS <= v <= MAX_CLUSTERS)
    t = perguntar(f"Tamanho do cluster em bytes {TAMANHOS_VALIDOS} [4096]: ", 4096,
                  "tamanho do cluster", lambda v: v in TAMANHOS_VALIDOS)
    return VolumeFAT32(n, t)


def executar_comando(vol, linha, profundidade=0):
    """Executa uma linha. Devolve (volume, continuar)."""
    partes = linha.split()
    if not partes or partes[0].startswith("#"):
        return vol, True
    cmd, args = partes[0].lower(), partes[1:]

    def exigir(qtd, uso):
        if len(args) != qtd:
            raise ErroSimulacao(f"uso: {uso}")

    if cmd == "criar":
        exigir(2, "criar <nome> <bytes>")
        cad = vol.criar(args[0], ler_inteiro(args[1], "tamanho"))
        print(f"  OK: {args[0].upper()} criado → " + (" → ".join(map(str, cad)) + " → EOC" if cad else "vazio (sem clusters)"))
    elif cmd == "excluir":
        exigir(1, "excluir <nome>")
        cad = vol.excluir(args[0])
        print(f"  OK: {args[0].upper()} excluído, clusters liberados: {cad}")
    elif cmd == "aumentar":
        exigir(2, "aumentar <nome> <bytes>")
        novos = vol.aumentar(args[0], ler_inteiro(args[1], "bytes"))
        print(f"  OK: {args[0].upper()} aumentado" + (f", clusters novos: {novos}" if novos else ""))
    elif cmd == "cadeia":
        exigir(1, "cadeia <nome>")
        mostrar_cadeia(vol, args[0])
    elif cmd == "dir":
        mostrar_dir(vol, incluir_excluidas=bool(args and args[0].lower() == "todos"))
    elif cmd == "mapa":
        mostrar_mapa(vol)
    elif cmd == "fat":
        if len(args) > 2:
            raise ErroSimulacao("uso: fat [ini] [fim]")
        ini = ler_inteiro(args[0], "início") if args else None
        fim = ler_inteiro(args[1], "fim") if len(args) == 2 else ini
        mostrar_fat(vol, ini, fim)
    elif cmd == "info":
        mostrar_info(vol)
    elif cmd == "defeituoso":
        exigir(1, "defeituoso <cluster>")
        vol.marcar_defeituoso(ler_inteiro(args[0], "cluster"))
        print(f"  OK: cluster {args[0]} marcado como defeituoso")
    elif cmd == "passos":
        exigir(1, "passos on|off")
        if args[0].lower() not in ("on", "off"):
            raise ErroSimulacao("uso: passos on|off")
        vol.passos = args[0].lower() == "on"
        print(f"  passo a passo {'ligado' if vol.passos else 'desligado'}")
    elif cmd == "executar":
        exigir(1, "executar <arquivo>")
        if profundidade > 3:
            raise ErroSimulacao("muitos arquivos de cenário aninhados")
        return executar_arquivo(vol, args[0], profundidade + 1)
    elif cmd == "novo":
        return pedir_parametros(), True
    elif cmd in ("ajuda", "help", "?"):
        print(AJUDA)
    elif cmd in ("sair", "exit", "quit"):
        return vol, False
    else:
        raise ErroSimulacao(f"comando desconhecido: {cmd} (digite 'ajuda')")
    return vol, True


def executar_arquivo(vol, caminho, profundidade=1):
    try:
        with open(caminho, encoding="utf-8") as f:
            linhas = f.readlines()
    except OSError:
        raise ErroSimulacao(f"não foi possível abrir o arquivo {caminho}")
    for linha in linhas:
        linha = linha.strip()
        if not linha:
            continue
        if linha.startswith("#"):
            print(f"\n{linha}")
            continue
        print(f"\nFAT32> {linha}")
        try:
            vol, continuar = executar_comando(vol, linha, profundidade)
            if not continuar:
                return vol, False
        except ErroSimulacao as e:
            print(f"  ERRO: {e}")
    return vol, True


def main():
    p = argparse.ArgumentParser(description="Simulador de alocação de clusters via FAT32 (FreeDOS)")
    p.add_argument("-c", "--clusters", type=int, help="quantidade de clusters do volume")
    p.add_argument("-t", "--tamanho", type=int, help="tamanho do cluster em bytes")
    p.add_argument("-s", "--script", help="arquivo de cenário com comandos")
    a = p.parse_args()

    print("=" * 66)
    print(" Simulador FAT32: alocação encadeada de clusters (FreeDOS 1.4)")
    print("=" * 66)
    try:
        if a.clusters is not None or a.tamanho is not None:
            vol = VolumeFAT32(a.clusters or 16, a.tamanho or 4096)
        else:
            vol = pedir_parametros()
    except ErroSimulacao as e:
        print(f"ERRO: {e}")
        sys.exit(1)

    print(f"\nVolume criado: {vol.total} clusters de {vol.tam_cluster} B "
          f"(cluster {CLUSTER_RAIZ} = diretório raiz). Digite 'ajuda' para ver os comandos.")

    continuar = True
    if a.script:
        try:
            vol, continuar = executar_arquivo(vol, a.script)
        except ErroSimulacao as e:
            print(f"ERRO: {e}")

    while continuar:
        try:
            linha = input("\nFAT32> ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        try:
            vol, continuar = executar_comando(vol, linha)
        except ErroSimulacao as e:
            print(f"  ERRO: {e}")


if __name__ == "__main__":
    main()
