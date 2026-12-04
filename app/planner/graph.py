"""Cliente mínimo do Microsoft Graph para ler os Planners de orçamento.

A importação usa o login do próprio usuário (permissões DELEGADAS, sem
consentimento de administrador). Ela enxerga o que o usuário enxerga no
Planner: todos os planos dos grupos de que ele é membro, com todas as
tarefas, não só as atribuídas a ele.

Permissões delegadas no App Registration:
- Tasks.Read      : planos, buckets, tarefas e detalhes (obrigatória).
- Files.Read.All  : baixar os anexos, que no Planner são links para arquivos
                    do SharePoint do grupo. Sem ela a importação continua e
                    avisa que os anexos não foram baixados.
"""

import base64
import os
import threading
import time
from urllib.parse import unquote

import msal
import requests

GRAPH = "https://graph.microsoft.com/v1.0"


def escopos_planner():
    """Escopos pedidos ao usuário para importar (PLANNER_SCOPES no .env)."""
    return (os.getenv("PLANNER_SCOPES") or "Tasks.Read Files.Read.All").split()


class GraphErro(RuntimeError):
    """Falha de chamada ao Graph, com o status HTTP quando houver."""

    def __init__(self, mensagem, status=None):
        super().__init__(mensagem)
        self.status = status


class TokenUsuario:
    """Token delegado renovado pelo refresh token do login.

    A sincronização roda numa thread e pode passar de uma hora (cada tarefa
    passa pela IA), mais que a validade do access token: por isso o token é
    renovado a cada 40 minutos.
    """

    RENOVAR_APOS = 40 * 60

    def __init__(self, client_id, client_secret, authority, refresh_token, escopos=None):
        self._cfg = (client_id, client_secret, authority)
        self._app = None            # criado na primeira renovação
        self._refresh = refresh_token
        self._escopos = escopos or escopos_planner()
        self._token = None
        self._obtido = 0
        self._lock = threading.Lock()

    def renovar(self):
        """Pede um token novo. Levanta GraphErro(status=401) se o usuário
        ainda não autorizou o acesso ao Planner ou a sessão expirou."""
        if not self._refresh:
            raise GraphErro("Sessão sem refresh token; entre de novo no Atlas.", 401)
        if self._app is None:
            client_id, client_secret, authority = self._cfg
            self._app = msal.ConfidentialClientApplication(
                client_id, authority=authority, client_credential=client_secret)
        r = self._app.acquire_token_by_refresh_token(self._refresh, scopes=self._escopos)
        if "access_token" not in r:
            raise GraphErro(f"{r.get('error')}: {r.get('error_description')}", 401)
        self._token = r["access_token"]
        self._refresh = r.get("refresh_token") or self._refresh
        self._obtido = time.time()
        return self._token

    def __call__(self):
        with self._lock:
            if not self._token or time.time() - self._obtido > self.RENOVAR_APOS:
                self.renovar()
            return self._token


class GraphPlanner:
    def __init__(self, token, timeout=60):
        """token: string ou função sem argumentos que devolve o token."""
        self._token = token if callable(token) else (lambda: token)
        self.timeout = timeout
        self._sessao = requests.Session()

    # ---------- HTTP ----------

    def _get(self, url, stream=False, tentativas=4):
        if not url.startswith("http"):
            url = GRAPH + url
        for tentativa in range(tentativas):
            r = self._sessao.get(
                url, headers={"Authorization": f"Bearer {self._token()}"},
                timeout=self.timeout, stream=stream)
            # 429/503: o Graph limita a taxa e diz quanto esperar.
            if r.status_code in (429, 503, 504) and tentativa < tentativas - 1:
                espera = int(r.headers.get("Retry-After", 2 ** (tentativa + 1)))
                time.sleep(min(espera, 60))
                continue
            if r.status_code >= 400:
                detalhe = ""
                try:
                    detalhe = r.json().get("error", {}).get("message", "")
                except ValueError:
                    detalhe = r.text[:300]
                raise GraphErro(f"Graph {r.status_code} em {url}: {detalhe}",
                                r.status_code)
            return r
        raise GraphErro(f"Graph indisponível em {url}")

    def _listar(self, url):
        """Segue @odata.nextLink até o fim."""
        itens = []
        while url:
            dados = self._get(url).json()
            itens.extend(dados.get("value", []))
            url = dados.get("@odata.nextLink")
        return itens

    # ---------- Planner ----------

    def meus_planos(self):
        """Planos compartilhados com o usuário (grupos de que é membro)."""
        return self._listar("/me/planner/plans")

    def planos_do_grupo(self, group_id):
        return self._listar(f"/groups/{group_id}/planner/plans")

    def buckets(self, plan_id):
        return self._listar(f"/planner/plans/{plan_id}/buckets")

    def tarefas_do_bucket(self, bucket_id):
        return self._listar(f"/planner/buckets/{bucket_id}/tasks")

    def detalhes_tarefa(self, task_id):
        return self._get(f"/planner/tasks/{task_id}/details").json()

    # ---------- anexos ----------

    @staticmethod
    def url_da_referencia(chave):
        """As chaves de `references` são a URL do arquivo codificada
        (%3A, %2E, ...). Devolve a URL normal."""
        return unquote(chave)

    @staticmethod
    def _share_id(url):
        b64 = base64.urlsafe_b64encode(url.encode("utf-8")).decode("ascii")
        return "u!" + b64.rstrip("=")

    def baixar_referencia(self, url, destino, limite_bytes=None):
        """Baixa o arquivo de um link SharePoint/OneDrive para `destino`
        (/shares/{id}/driveItem/content). Devolve o tamanho gravado."""
        r = self._get(f"/shares/{self._share_id(url)}/driveItem/content",
                      stream=True)
        total = 0
        with open(destino, "wb") as f:
            for bloco in r.iter_content(chunk_size=1024 * 1024):
                total += len(bloco)
                if limite_bytes and total > limite_bytes:
                    f.close()
                    os.remove(destino)
                    raise GraphErro(f"Anexo maior que o limite de "
                                    f"{limite_bytes // (1024 * 1024)} MB: {url}")
                f.write(bloco)
        return total
