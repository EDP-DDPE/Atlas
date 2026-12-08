"""Tratamento dos anexos baixados do Planner: deszipar e extrair texto.

Os anexos chegam de fora (cliente -> Planner), então a extração é defensiva:
- nenhum arquivo sai da pasta de destino (zip slip);
- teto de quantidade e de tamanho descompactado (zip bomb);
- zip dentro de zip é aberto até MAX_PROFUNDIDADE níveis.
"""

import os
import zipfile

from werkzeug.utils import secure_filename

MAX_PROFUNDIDADE = 3
MAX_ARQUIVOS_ZIP = 500
MAX_DESCOMPACTADO = 1024 * 1024 * 1024      # 1 GB por tarefa
MAX_TEXTO_POR_ARQUIVO = 40_000              # caracteres enviados à IA
MAX_PAGINAS_PDF = 30

EXTENSOES_TEXTO = {"pdf", "docx", "xlsx", "txt", "csv", "json"}


def extensao(nome):
    nome = str(nome or "")
    return nome.rsplit(".", 1)[1].lower() if "." in nome else ""


def nome_livre(pasta, nome):
    """Nome seguro e ainda não usado dentro de `pasta` (arq.pdf, arq_2.pdf...)."""
    seguro = secure_filename(nome) or "arquivo"
    base, ext = os.path.splitext(seguro)
    candidato, n = seguro, 2
    while os.path.exists(os.path.join(pasta, candidato)):
        candidato = f"{base}_{n}{ext}"
        n += 1
    return candidato


def deszipar(caminho_zip, pasta_destino, profundidade=0, _orcamento=None):
    """Extrai o zip em `pasta_destino` (arquivos soltos, sem subpastas) e
    devolve (arquivos_extraidos, avisos). Zips internos são abertos também e
    não entram na lista; o zip original não é apagado aqui."""
    orcamento = _orcamento if _orcamento is not None else {"bytes": 0, "qtd": 0}
    extraidos, avisos = [], []
    try:
        zf = zipfile.ZipFile(caminho_zip)
    except (zipfile.BadZipFile, OSError) as e:
        return [], [f"{os.path.basename(caminho_zip)}: zip inválido ({e})"]

    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            if info.flag_bits & 0x1:
                avisos.append(f"{info.filename}: protegido por senha, ignorado")
                continue
            orcamento["qtd"] += 1
            orcamento["bytes"] += info.file_size
            if orcamento["qtd"] > MAX_ARQUIVOS_ZIP or orcamento["bytes"] > MAX_DESCOMPACTADO:
                avisos.append(f"{os.path.basename(caminho_zip)}: limite de "
                              "extração atingido, demais arquivos ignorados")
                break

            # Só o nome do arquivo: descarta pastas e "../" do zip (zip slip).
            nome_original = info.filename.replace("\\", "/").rsplit("/", 1)[-1]
            # Zips antigos gravam nomes em cp437; o Python decodifica assim
            # quando a flag UTF-8 não está ligada. Tenta recuperar os acentos.
            if not info.flag_bits & 0x800:
                try:
                    nome_original = nome_original.encode("cp437").decode("utf-8")
                except (UnicodeEncodeError, UnicodeDecodeError):
                    pass
            if not nome_original or nome_original.startswith("."):
                continue
            destino = os.path.join(pasta_destino, nome_livre(pasta_destino, nome_original))

            try:
                with zf.open(info) as origem, open(destino, "wb") as saida:
                    while True:
                        bloco = origem.read(1024 * 1024)
                        if not bloco:
                            break
                        saida.write(bloco)
            except Exception as e:      # CRC inválido, compressão não suportada...
                avisos.append(f"{nome_original}: não extraído ({e})")
                if os.path.exists(destino):
                    os.remove(destino)
                continue

            if extensao(destino) == "zip":
                if profundidade + 1 < MAX_PROFUNDIDADE:
                    sub, sub_avisos = deszipar(destino, pasta_destino,
                                               profundidade + 1, orcamento)
                    extraidos.extend(sub)
                    avisos.extend(sub_avisos)
                    os.remove(destino)
                else:
                    avisos.append(f"{nome_original}: zip aninhado demais, mantido compactado")
                    extraidos.append(destino)
            else:
                extraidos.append(destino)
    return extraidos, avisos


def extrair_texto(caminho):
    """Texto do arquivo para a IA ler. Vazio se o tipo não for suportado ou
    a leitura falhar (um anexo ruim não pode derrubar a importação)."""
    ext = extensao(caminho)
    if ext not in EXTENSOES_TEXTO:
        return ""
    try:
        if ext == "pdf":
            import pdfplumber
            partes = []
            with pdfplumber.open(caminho) as pdf:
                for pagina in pdf.pages[:MAX_PAGINAS_PDF]:
                    partes.append(pagina.extract_text() or "")
            texto = "\n".join(partes)
        elif ext == "docx":
            from docx import Document
            doc = Document(caminho)
            linhas = [p.text for p in doc.paragraphs]
            for tabela in doc.tables:
                for linha in tabela.rows:
                    linhas.append(" | ".join(c.text.strip() for c in linha.cells))
            texto = "\n".join(linhas)
        elif ext == "xlsx":
            from openpyxl import load_workbook
            wb = load_workbook(caminho, read_only=True, data_only=True)
            linhas = []
            for ws in wb.worksheets[:5]:
                linhas.append(f"[planilha {ws.title}]")
                for n, row in enumerate(ws.iter_rows(values_only=True)):
                    if n >= 200:
                        break
                    valores = [str(v) for v in row if v not in (None, "")]
                    if valores:
                        linhas.append(" | ".join(valores))
            wb.close()
            texto = "\n".join(linhas)
        else:
            with open(caminho, "rb") as f:
                bruto = f.read(MAX_TEXTO_POR_ARQUIVO * 2)
            try:
                texto = bruto.decode("utf-8")
            except UnicodeDecodeError:
                texto = bruto.decode("latin-1")
    except Exception:
        return ""
    return texto[:MAX_TEXTO_POR_ARQUIVO]
