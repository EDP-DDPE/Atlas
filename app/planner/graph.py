"""Cliente mínimo do Microsoft Graph para ler os Planners de orçamento.

Diferente do login do Atlas (delegado, escopo User.Read), a importação roda
em segundo plano, sem usuário: usa o fluxo client credentials (permissões de
APLICATIVO no App Registration). Permissões necessárias, todas com
consentimento de administrador do tenant:

- Tasks.Read.All   : ler planos, buckets, tarefas e detalhes das tarefas.
- Files.Read.All   : baixar os anexos (no Planner o anexo é um link para um
                     arquivo do SharePoint/OneDrive do grupo).
                     Sites.Read.All também serve.
- Group.Read.All   : só se o plano for localizado pelo nome dentro do grupo
                     (PLANNER_*_GROUP_ID). Com o id do plano configurado
                     (PLANNER_*_PLAN_ID) não é necessária.
"""

import base64
import os
import threading
import time
from urllib.parse import unquote

import msal
import requests

GRAPH = "https://graph.microsoft.com/v1.0"
ESCOPO_APP = ["https://graph.microsoft.com/.default"]


class GraphErro(RuntimeError):
    """Falha de chamada ao Graph, com o status HTTP quando houver."""

    def __init__(self, mensagem, status=None):
        super().__init__(mensagem)
        self.status = status


def _cfg(nome, padrao=None):
    return os.getenv(nome) or padrao


class GraphPlanner:
    def __init__(self, client_id=None, client_secret=None, tenant_id=None,
                 timeout=60):
        # Por padrão usa o mesmo App Registration do login; pode ser outro.
        self.client_id = client_id or _cfg("PLANNER_CLIENT_ID", _cfg("CLIENT_ID"))
        self.client_secret = client_secret or _cfg("PLANNER_CLIENT_SECRET",
                                                   _cfg("CLIENT_SECRET"))
        self.tenant_id = tenant_id or _cfg("PLANNER_TENANT_ID", _cfg("TENANT_ID"))
        self.timeout = timeout
        self._app = None
        self._lock = threading.Lock()
        self._sessao = requests.Session()

    # ---------- autenticação ----------

    def _token(self):
        if not (self.client_id and self.client_secret and self.tenant_id):
            raise GraphErro("Credenciais do Graph ausentes (CLIENT_ID, "
                            "CLIENT_SECRET e TENANT_ID).")
        with self._lock:
            if self._app is None:
                self._app = msal.ConfidentialClientApplication(
                    self.client_id,
                    authority=f"https://login.microsoftonline.com/{self.tenant_id}",
                    client_credential=self.client_secret,
                )
            # O MSAL guarda o token em cache e só renova quando vence.
            r = self._app.acquire_token_for_client(scopes=ESCOPO_APP)
        if "access_token" not in r:
            raise GraphErro("Não consegui token do Graph: "
                            f"{r.get('error')}: {r.get('error_description')}")
        return r["access_token"]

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
                if r.status_code in (401, 403):
                    detalhe += (" (verifique se o App Registration tem as "
                                "permissões de aplicativo Tasks.Read.All e "
                                "Files.Read.All com consentimento do admin)")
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

    def planos_do_grupo(self, group_id):
        return self._listar(f"/groups/{group_id}/planner/plans")

    def plano(self, plan_id):
        return self._get(f"/planner/plans/{plan_id}").json()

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
        """Baixa o arquivo de um link SharePoint/OneDrive para `destino`.

        Usa /shares/{id}/driveItem/content, que aceita qualquer URL de
        arquivo do tenant. Devolve o tamanho gravado.
        """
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
