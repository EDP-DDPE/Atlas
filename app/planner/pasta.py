"""Fonte das tarefas do Planner por pasta, sem Graph.

Um fluxo do Power Automate (com a conta de quem o criou, pelo conector do
Planner) copia cada tarefa dos buckets de entrada para uma pasta do
SharePoint/OneDrive, que o OneDrive sincroniza no servidor do Atlas:

    <PLANNER_PASTA_ENTRADA>/estimado/<id da tarefa>/tarefa.json + anexos
    <PLANNER_PASTA_ENTRADA>/conexao/<id da tarefa>/tarefa.json + anexos

tarefa.json é o último arquivo que o fluxo cria: pasta sem ele ainda está
sendo copiada e é ignorada. O Atlas só lê essa pasta, nunca a altera.
"""

import json
import os
import re

ARQUIVO_TAREFA = "tarefa.json"


# Em produção a pasta sincronizada fica dentro da raiz do projeto
# (...\Servidor SP\Atlas\Atlas-Planner) e é usada sem configurar nada.
# PLANNER_PASTA_ENTRADA só serve para apontar outra pasta (ex.: a qualidade
# lendo a pasta da produção).
NOME_PASTA_PADRAO = "Atlas-Planner"


def _pasta_padrao():
    raiz = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(raiz, NOME_PASTA_PADRAO)


def pasta_entrada():
    configurada = (os.getenv("PLANNER_PASTA_ENTRADA") or "").strip()
    if configurada:
        return configurada
    padrao = _pasta_padrao()
    return padrao if os.path.isdir(padrao) else ""


def ler_json_tolerante(caminho):
    """O JSON é montado à mão no fluxo: aceita BOM, quebras de linha cruas
    dentro das strings e vírgula sobrando antes de } ou ]."""
    with open(caminho, "rb") as f:
        bruto = f.read()
    for enc in ("utf-8-sig", "latin-1"):
        try:
            texto = bruto.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    try:
        return json.loads(texto, strict=False)
    except ValueError:
        return json.loads(re.sub(r",\s*([}\]])", r"\1", texto), strict=False)


class ErroTarefaPasta(RuntimeError):
    pass


class FontePasta:
    """Mesma interface que o importador usa do Graph: tarefas_do_plano e
    detalhes_tarefa. Os anexos vêm como arquivos locais (_arquivos)."""

    def __init__(self, raiz=None):
        self.raiz = raiz or pasta_entrada()
        self._tarefas = {}

    def tarefas_do_plano(self, plano):
        """Devolve (bucket, id_plano, tarefas, avisos)."""
        pasta = os.path.join(self.raiz, plano["chave"])
        if not os.path.isdir(pasta):
            raise ErroTarefaPasta(f"Pasta não encontrada: {pasta}. Confira o PLANNER_PASTA_ENTRADA "
                                  "e se o OneDrive está sincronizando a pasta do fluxo.")
        tarefas, avisos = [], []
        for nome in sorted(os.listdir(pasta)):
            sub = os.path.join(pasta, nome)
            arq = os.path.join(sub, ARQUIVO_TAREFA)
            if not os.path.isfile(arq):
                continue                    # ainda sendo copiada pelo fluxo
            try:
                t = ler_json_tolerante(arq)
                if not isinstance(t, dict):
                    raise ValueError("o conteúdo não é um objeto JSON")
            except (ValueError, OSError) as e:
                avisos.append(f"{nome}/{ARQUIVO_TAREFA} inválido: {e}")
                continue
            t["id"] = str(t.get("id") or nome).strip()
            t.setdefault("title", nome)
            try:
                t["percentComplete"] = int(float(t.get("percentComplete") or 0))
            except (TypeError, ValueError):
                t["percentComplete"] = 0
            t["_pasta"] = sub
            self._tarefas[t["id"]] = t
            tarefas.append(t)
        return plano["bucket"], f"pasta:{plano['chave']}", tarefas, avisos

    def detalhes_tarefa(self, task_id):
        t = self._tarefas[task_id]
        checklist = t.get("checklist") or []
        if isinstance(checklist, dict):
            checklist = [c.get("title", "") if isinstance(c, dict) else str(c)
                         for c in checklist.values()]
        arquivos = sorted(
            os.path.join(t["_pasta"], n) for n in os.listdir(t["_pasta"])
            if n != ARQUIVO_TAREFA and not n.startswith(("~$", "."))
            and os.path.isfile(os.path.join(t["_pasta"], n)))
        return {
            "_tarefa_json": os.path.join(t["_pasta"], ARQUIVO_TAREFA),
            "description": t.get("description") or "",
            "checklist": {str(i): {"title": str(c)} for i, c in enumerate(checklist)},
            "references": {},
            "_arquivos": arquivos,
        }
